import unittest
from vcbench.editing_policy import output_policy
from vcbench.core import ProtocolError

class EditingPolicyTests(unittest.TestCase):
    def test_whole_video_speed_has_dynamic_timing(self):
        p = output_policy({"instruction":"Apply a Pixel Art stylization to the entire video and decrease the motion speed. Maintain all other elements unchanged.",
                           "operation_keys":["motion.speed","scene.style"]})
        self.assertTrue(p["dynamic_output"])

    def test_local_speed_does_not_relax_timing(self):
        for text in ("Alter the motion of the center marmoset so it slowly grooms its own arm.",
                     "Increase the intensity and speed of the man's hand gestures.",
                     "Apply a style to the entire video. Increase the speed of the stirring motion."):
            self.assertFalse(output_policy({"instruction":text,"operation_keys":["motion.speed"]})["dynamic_output"])

    def test_explicit_playback_and_assembly(self):
        self.assertTrue(output_policy({"instruction":"Change playback.","operation_keys":["playback.speed"]})["dynamic_output"])
        self.assertTrue(output_policy({"instruction":"# Video Ordering Task\\nUse clips."})["dynamic_output"])

    def test_output_alias_without_materials(self):
        p=output_policy({"instruction":"Save the result to /workspace/output/output.mp4."})
        self.assertTrue(p["workspace_aliases"])
        self.assertEqual(p["output_path"],"/workspace/output/output.mp4")

    def test_explicit_custom_path_and_ambiguity(self):
        self.assertEqual(output_policy({"instruction":"Save /workspace/output/final.mp4"})["output_path"],"/workspace/output/final.mp4")
        with self.assertRaises(ProtocolError):
            output_policy({"instruction":"Save /workspace/output/a.mp4 or /workspace/output/b.mp4"})

    def test_ordinary_edit_keeps_original_default(self):
        p=output_policy({"instruction":"Make the car blue."})
        self.assertEqual(p["output_path"],"/work/video.mp4")
        self.assertFalse(p["dynamic_output"])
