import copy
import json
import tempfile
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vcbench.core import ProtocolError
from vcbench.image_contract import (
    _REPAIR_PROMISE, resolve_image_size, single_turn_runtime, single_turn_system,
)
from vcbench.images import answer_image


class ImageSizeTests(unittest.TestCase):
    def test_original_arena_formats_including_malformed_json(self):
        samples = {
            "arena_t2i_hard__022": '{"format":"9:16","style":{"genre":"pop art comic"}}',
            "arena_t2i_hard__147": 'Prompt:-\n{\n{\n "meta":{"aspect_ratio":"9:16","resolution":"8k"},\n "composition":{"aspect_ratio":"9:16 (portrait orientation)"}',
            "arena_t2i_hard__286": 'Tattoo design.\nAspect ratio: 9:16, clean white background.',
        }
        for uid, prompt in samples.items():
            with self.subTest(uid=uid):
                task = {"prompt": prompt}
                original = copy.deepcopy(task)
                self.assertEqual(resolve_image_size(task), (576, 1024))
                self.assertEqual(task, original)

    def test_exact_spec_precedes_defaults_and_ratio_resolution(self):
        self.assertEqual(resolve_image_size({"prompt":"Poster", "output_spec":{"width":720,"height":1280}}, (300,300)), (720,1280))
        self.assertEqual(resolve_image_size({"prompt":"Aspect ratio: 9:16"}, output_spec={"size":[720,1280]}), (720,1280))
        self.assertEqual(resolve_image_size({"prompt":"Canvas size: 640 x 480 pixels"}), (640,480))
        self.assertEqual(resolve_image_size({"prompt":'{"width":512,"height":768}'}), (512,768))
        self.assertEqual(resolve_image_size({"prompt":"Output"}, output_spec={"resolution":"640x480"}), (640,480))

    def test_edit_defaults_preserve_input_and_generation_defaults_square(self):
        self.assertEqual(resolve_image_size({"prompt":"Add a red star"}, (901,563)), (901,563))
        self.assertEqual(resolve_image_size({"prompt":"A dog"}), (1024,1024))
        self.assertEqual(resolve_image_size({"prompt":"Draw a 3x3 grid and a 4:3 ratio equation"}), (1024,1024))
        self.assertEqual(resolve_image_size({"prompt":'{"format":"PNG"}'}), (1024,1024))

    def test_explicit_aspect_overrides_default_input_canvas(self):
        self.assertEqual(resolve_image_size({"prompt":"Aspect ratio: 16:9"}, (600,600)), (1024,576))
        self.assertEqual(resolve_image_size({"prompt":"纵横比：3:2"}), (1023,682))

    def test_conflicting_or_ambiguous_declarations_fail(self):
        bad = [
            ({"prompt":"Aspect ratio: 9:16", "output_spec":{"width":1024,"height":1024}}, None),
            ({"prompt":"aspect_ratio: 9:16 or 16:9"}, None),
            ({"prompt":"aspect_ratio: landscape"}, None),
            ({"prompt":"Aspect ratio: 9:16, or 16:9"}, None),
            ({"prompt":'{"format":"portrait"}'}, None),
            ({"prompt":"aspect_ratio: 1.5:1"}, None),
            ({"prompt":"aspect_ratio: 0:16"}, None),
            ({"prompt":"", "output_spec":{"width":1280}}, None),
            ({"prompt":"", "output_spec":{"width":True,"height":1024}}, None),
            ({"prompt":"", "output_spec":{"size":[8193,1024]}}, None),
            ({"prompt":"", "output_spec":{"resolution":"8k"}}, None),
            ({"prompt":"", "output_spec":{"size":[720,1280]}}, {"size":[576,1024]}),
            ({"prompt":"", "output_spec":{"width":640,"height":480,"size":[800,600]}}, None),
        ]
        for task, spec in bad:
            with self.subTest(task=task, spec=spec), self.assertRaises(ProtocolError):
                resolve_image_size(task, output_spec=spec)


class ImagePromptTests(unittest.TestCase):
    def test_runtime_contract_covers_actual_backends_and_single_turn(self):
        contract = single_turn_runtime(("svg","pil","blender"), (576,1024), True, "input_pixels_allowed")
        self.assertEqual(contract["size"], [576,1024])
        self.assertEqual(contract["pil_allowed_import_roots"], ["PIL","math","random","colorsys","copy","numpy"])
        self.assertIn("variable image", contract["backend_outputs"]["pil"])
        for name in ("ImageDraw", "ImageFont", "ImageFilter", "ImageEnhance", "ImageChops", "ImageOps", "input_image", "np"):
            self.assertIn(name, contract["backend_outputs"]["pil"])
        self.assertIn("{{INPUT_IMAGE_DATA_URI}}", contract["backend_outputs"]["svg"])
        self.assertIn("bpy image variable input_image", contract["backend_outputs"]["blender"])
        self.assertEqual(contract["submission_policy"], {"model_calls":1,"submissions":1,"tools":0,"technical_repairs":0,"feedback":"none"})
        self.assertNotIn("canvas_html", contract["backend_outputs"])
        self.assertEqual(contract["execution_limits"]["wall_seconds"], {"svg":120,"pil":120,"blender":930})
        with self.assertRaises(ProtocolError):
            single_turn_runtime(("unknown",), (1024,1024), False, "input_pixels_allowed")

    def test_single_turn_system_removes_repair_promise_without_mutating_original(self):
        original = "Task first.\n" + _REPAIR_PROMISE + "\n技术修复保持原有编辑计划。\nNo answer references."
        text = single_turn_system(original)
        self.assertIn("一次模型调用", text)
        self.assertIn("没有技术修复", text)
        self.assertNotIn("最多3次", text)
        self.assertNotIn("最多4次", text)
        self.assertNotIn("技术修复保持", text)
        self.assertIn("No answer references.", text)
        self.assertIn("最多3次", original)
        with self.assertRaises(ProtocolError):
            single_turn_system("技术修复最多5次")


class ImageAdapterTests(unittest.TestCase):
    """Trusted stub backend: never imports/evaluates submitted source or starts tools."""
    def setUp(self):
        old_path = sys.path.copy()
        self.addCleanup(lambda: sys.path.__setitem__(slice(None), old_path))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.hub = self.root / "hub"
        (self.hub / "configs").mkdir(parents=True)
        self.system = "Task first.\n" + _REPAIR_PROMISE + "\nOriginal input pixels are allowed."
        (self.hub / "system.txt").write_text(self.system)
        (self.hub / "configs/project.json").write_text(json.dumps({"generation":{
            "system_prompt_file":"system.txt", "allowed_code_backends":["svg","pil","blender"],
            "pil_background_policy":"input_pixels_allowed"}}))
        self.row = {"source":"fixture", "id":"fixture"}
        self.task = {"prompt":"Aspect ratio: 9:16", "turns":[], "input_images":[]}
        self.bound = {"instruction":self.task["prompt"],"assets":[]}
        self.calls, self.renders, self.native_calls = [], [], []
        self.fail_render = False
        owner = self
        class Renderer:
            def check_runtime(self):
                pass
            def render(self, code, route, directory, input_images, size):
                owner.renders.append({"route":route,"size":size,"inputs":input_images})
                if owner.fail_render:
                    raise ProtocolError("trusted fixture render failure")
                target = directory / "fixture.png"
                Image.new("RGB", size).save(target)
                return target
        def parse(answer, backends):
            first, code = answer.split("\n",1)
            return first.removeprefix("ROUTE="), code
        def run_case(task, directory, author, renderer, system, contract):
            owner.native_calls.append({"system":system,"contract":contract,"directory":str(directory)})
            directory.mkdir(parents=True)
            target = directory / "fixture.png"
            Image.new("RGB", contract["size"]).save(target)
            return {"status":"succeeded", "final_image":str(target)}
        modules = {"render_bridge":types.SimpleNamespace(AstraRenderer=Renderer),
                   "runtime":types.SimpleNamespace(parse_answer=parse, run_case=run_case, TechnicalError=Exception)}
        self.addCleanup(patch.stopall)
        patch.dict("sys.modules",modules).start()
        patch("vcbench.images.image_package",return_value=self.hub).start()
        patch("vcbench.images.image_row",side_effect=lambda *_:self.task).start()

    def complete(self, content):
        self.calls.append(content)
        return "ROUTE=pil\n# trusted fixture, never executed"

    def run_adapter(self, track="single-turn"):
        dest = self.root / "case"
        dest.mkdir()
        return answer_image({},self.row,self.bound,dest,track,self.complete)

    def test_packet_has_complete_contract_and_unmodified_original_instruction(self):
        original = copy.deepcopy(self.task)
        target = self.run_adapter()
        self.assertEqual(len(self.calls),1)
        packet = json.loads(self.calls[0][0]["text"])
        self.assertEqual(packet["task"]["instruction"], original["prompt"])
        self.assertEqual(packet["runtime"]["size"], [576,1024])
        self.assertEqual(packet["runtime"]["submission_policy"]["technical_repairs"],0)
        self.assertIn("variable image", packet["runtime"]["backend_outputs"]["pil"])
        self.assertNotIn("最多3次",packet["system"])
        self.assertEqual(self.task,original)
        with Image.open(target) as image:
            self.assertEqual(image.size,(576,1024))

    def test_edit_input_dimensions_and_authorized_image_are_preserved(self):
        path = self.root / "input.png"
        Image.new("RGB",(40,30)).save(path)
        self.task["prompt"] = "Add a star"
        self.bound = {"instruction":"Add a star","assets":[{"path":str(path)}]}
        self.run_adapter()
        packet = json.loads(self.calls[0][0]["text"])
        self.assertEqual(packet["task"]["images"],["input-1"])
        self.assertEqual(packet["runtime"]["size"],[40,30])
        self.assertEqual(packet["runtime"]["source_pixel_policy"],"authorized_input_pixels_allowed")
        self.assertEqual(self.calls[0][1]["type"],"image_url")
        self.assertEqual(self.renders[0]["inputs"],[str(path)])

    def test_invalid_size_is_rejected_before_model_dispatch(self):
        self.task["output_spec"] = {"width":1024,"height":1024}
        with self.assertRaises(ProtocolError):
            self.run_adapter()
        self.assertEqual(self.calls,[])
        self.assertEqual(self.renders,[])

    def test_single_turn_failure_does_not_create_a_repair_attempt(self):
        self.fail_render = True
        with self.assertRaises(ProtocolError):
            self.run_adapter()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(self.renders),1)

    def test_tool_assisted_passes_original_repair_system_to_existing_loop(self):
        self.run_adapter("tool-assisted")
        self.assertEqual(len(self.native_calls),1)
        self.assertEqual(self.native_calls[0]["system"],self.system)
        self.assertIn("最多3次",self.native_calls[0]["system"])
        self.assertEqual(self.native_calls[0]["contract"], {"size":[576,1024],"pil_background_policy":"input_pixels_allowed"})
        self.assertEqual(self.calls,[])


if __name__ == "__main__":
    unittest.main()
