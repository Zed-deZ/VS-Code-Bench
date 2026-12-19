import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from vcbench.core import ProtocolError, answer_mode
from vcbench.video_runtime import online_generation, verified_image
from vcbench.videos import runtime_setup

class VideoRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.identity={"RootFS":{"Layers":["one","two"]},"Config":{"Env":["A=B"]},"Architecture":"amd64","Os":"linux"}
        self.runtime={"image":"sha256:"+"a"*64,"limits":{"cpus":8,"memory":"16g"},"image_identity":self.identity}
        self.inspection={"Id":self.runtime["image"],**self.identity}
    def test_modes_and_client_permissions(self):
        for client in ("api","codex","claude"):
            self.assertTrue(online_generation("video-generation","tool-assisted",client))
            self.assertTrue(online_generation("video-generation","native",client))
            self.assertFalse(online_generation("video-generation","single-turn",client))
            self.assertFalse(online_generation("video-editing","tool-assisted",client))
        self.assertEqual(answer_mode("native"),"tool-assisted")
    def test_null_inspect_fields_are_normalized_but_mutation_rejected(self):
        value={**self.inspection,"Config":{"Env":["A=B"],"Entrypoint":None,"Volumes":None,"OnBuild":None}}
        self.assertEqual(verified_image(self.runtime,value)["image"],self.runtime["image"])
        for bad in [
            {**value,"Id":"sha256:"+"b"*64},
            {**value,"RootFS":{"Layers":["one"]}},
            {**value,"Config":{"Env":["DIFFERENT"]}},
            {**value,"Config":{"Env":["A=B"],"Entrypoint":["sh"]}},
            {**value,"Config":{"Env":["A=B"],"Unknown":None}},
        ]:
            with self.assertRaises(ProtocolError):verified_image(self.runtime,bad)
    def test_all_modes_modules_and_clients_share_the_configured_image(self):
        with TemporaryDirectory() as d:
            root=Path(d);(root/"runtime.json").write_text(json.dumps(self.runtime))
            cfg={"_base":root,"video":{"runtime":"runtime.json"}}
            reply=SimpleNamespace(returncode=0,stdout=json.dumps([self.inspection]))
            with patch("vcbench.video_runtime.subprocess.run",return_value=reply) as inspect:
                for module in ("video-generation","video-editing"):
                    for mode in ("single-turn","tool-assisted"):
                        for client in ("api","codex","claude"):
                            runtime,condition=runtime_setup(cfg,module,mode,client)
                            self.assertEqual(runtime["image"],self.runtime["image"])
                            self.assertEqual(condition["limits"],{"cpus":8,"memory":"16g"})
                            expected="full-online-8s-unlimited-v1" if online_generation(module,mode,client) else "full-offline-8s-unlimited-v1"
                            self.assertEqual(condition["profile"],expected)
                self.assertEqual(inspect.call_count,12)
    def test_writable_shared_mount_is_rejected(self):
        with TemporaryDirectory() as d:
            root=Path(d);(root/"runtime.json").write_text(json.dumps({**self.runtime,"mounts":[{"readonly":False}]}))
            with self.assertRaises(ProtocolError):
                runtime_setup({"_base":root,"video":{"runtime":"runtime.json"}},"video-generation","single-turn","api")
