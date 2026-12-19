import copy
import json
import unittest
from vcbench.video_contract import single_turn_packet, single_turn_prompt

class SingleTurnPacketTests(unittest.TestCase):
    def test_source_packet_preserved_and_singleturn_is_unambiguous(self):
        source={"model":"model", "prompt":"original task", "preparation_budget":{"model_requests":None},
                "preview_spec":{"max_calls":None}, "stop_rule":"wait for feedback before revising",
                "public_input_manifest":[{"asset_id":"a","sha256":"abc","runtime_path":"/assets/a"}],
                "public_asset_manifest":[{"asset_id":"a","sha256":"abc","runtime_path":"/assets/a"}],
                "environment_manifest":json.dumps({"documentation":[{"id":"unreadable"}],"installed_packages":{"numpy":"2.2.6"}}),
                "formal_execution_budget":{"required_execution_host":"A100","seconds_per_submission_including_rebuild_and_feedback":None},
                "output_spec":{"frame_count":192}}
        original=copy.deepcopy(source)
        result=single_turn_packet(source)
        self.assertEqual(source,original)
        self.assertNotIn("preparation_budget",result)
        self.assertNotIn("public_input_manifest",result)
        self.assertEqual(result["public_asset_manifest"],source["public_asset_manifest"])
        self.assertEqual(result["output_spec"],source["output_spec"])
        self.assertEqual(result["answer_protocol"]["model_generations"],1)
        rendered=single_turn_prompt(source,"required source schema","video-generation")
        for hidden in ("A100","unreadable","wait for feedback before revising"):
            self.assertNotIn(hidden,rendered)
        self.assertIn("2.2.6",rendered)
        self.assertIn("required source schema",rendered)

    def test_distinct_manifests_are_not_dropped(self):
        packet={"public_input_manifest":[{"asset_id":"a"}],"public_asset_manifest":[]}
        self.assertIn("public_input_manifest",single_turn_packet(packet))

    def test_original_network_wording_retained_with_explicit_runtime_policy(self):
        source={"original_instruction":"Download a model.", "network_policy":"offline"}
        text=single_turn_prompt(source,"schema","video-editing")
        self.assertIn("Download a model.",text)
        self.assertIn("does not grant missing capabilities",text)
