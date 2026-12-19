import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from vcbench.core import digest, save, ProtocolError
from vcbench.videos import Session
from vcbench.video_runtime import resolve_runtime, effective_fonts

class FontConditionTests(unittest.TestCase):
    def test_applicable_font_bytes_are_frozen_in_condition(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            image="sha256:"+"a"*64
            runtime={"image":image,"limits":{"cpus":1},"mounts":[]}
            save(root/"runtime.json",runtime)
            (root/"data").mkdir()
            (root/"data/video-interfaces.md").write_text("fixture interfaces")
            path=root/"data/video-fonts.json"
            save(path,{"image":image,"fonts":[{"path":"/font/A","family":"A"}]})
            inspected=[{"Id":image,"RootFS":{},"Config":{},"Architecture":"amd64","Os":"linux"}]
            with patch("vcbench.video_runtime.__file__",str(root/"module.py")), patch(
                    "vcbench.video_runtime.subprocess.run",return_value=SimpleNamespace(returncode=0,stdout=json.dumps(inspected))):
                cfg={"_base":root,"video":{"runtime":"runtime.json"}}
                _,before=resolve_runtime(cfg,"fixture")
                self.assertEqual(before["font_inventory_sha256"],digest(path))
                save(path,{"image":image,"fonts":[{"path":"/font/B","family":"B"}]})
                _,after=resolve_runtime(cfg,"fixture")
                self.assertNotEqual(before,after)
                save(root/"run.json",{"video_conditions":{"video-editing":before}})
                (root/"case").mkdir()
                with patch("vcbench.videos.runtime_setup",return_value=(runtime,after)):
                    with self.assertRaisesRegex(ProtocolError,"changed after selection"):
                        Session({"_base":root,"packages":{"video-generation":str(root)}},
                                {"module":"video-editing"}, {}, root/"case", "api",
                                "single-turn",run_root=root)
                save(path,{"image":"sha256:"+"b"*64,"fonts":[]})
                _,unrelated=resolve_runtime(cfg,"fixture")
                self.assertIsNone(unrelated["font_inventory_sha256"])
                self.assertEqual(effective_fonts(runtime),(None,None))

    def test_inline_runtime_font_inventory_is_already_part_of_runtime_hash(self):
        fonts=[{"path":"/font/A","family":"A"}]
        self.assertEqual(effective_fonts({"fonts":fonts}),(fonts,None))
