import hashlib
from pathlib import Path
import tempfile
import unittest

from vcbench.core import ProtocolError
from vcbench.video_contract import generation_contract, single_turn_prompt


class SingleTurnRulesTests(unittest.TestCase):
    def test_generation_uses_exact_resolved_contract(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            file = root / "prompt/modules/07-execution-contract-v3.md"
            file.parent.mkdir(parents=True)
            file.write_text("# CONTRACT\nInvoke a tool\n## Submit\nAll actual submission rules.\n\nEvery submit is recorded, including validation failures. Wait until execution and feedback finish before revising.\n## Finish\nFinish tool instructions.\n## Coordinator enforcement and retained output\nEnforce actual limits.\n")
            frozen = {"source_hashes": {"modules/" + file.name: hashlib.sha256(file.read_bytes()).hexdigest()}}
            rules = generation_contract(root, frozen)
            self.assertIn("All actual submission rules.", rules)
            self.assertIn("Enforce actual limits.", rules)
            self.assertNotIn("Finish tool instructions.", rules)
            self.assertNotIn("Wait until execution and feedback finish before revising.", rules)
            file.write_text("Changed")
            with self.assertRaises(ProtocolError):
                generation_contract(root, frozen)

    def test_model_neutral_prompt_preserves_inputs_and_explains_manifests(self):
        packet = {"model":"first","output_path":"/declared/out.mp4","public_asset_manifest":[{"asset_id":"input-00"}]}
        for module in ("video-generation","video-editing"):
            text = single_turn_prompt(packet,"original submission requirements",module)
            self.assertEqual(text, single_turn_prompt(dict(packet,model="second"),"original submission requirements",module))
            self.assertEqual(packet["model"],"first")
            for term in ('{"assets":[]}', '{"runs":[]}', "input-00", "/declared/out.mp4", "original submission requirements"):
                self.assertIn(term,text)
