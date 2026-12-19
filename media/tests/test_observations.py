import copy
import unittest
from vcbench.observations import compact_observations

class ObservationTests(unittest.TestCase):
    def test_exact_duplicate_preserves_all_timestamps_and_inputs(self):
        image={"type":"image_url","image_url":{"url":"data:image/jpeg;base64,YWJj","detail":"high"}}
        content=[{"type":"text","text":"asset A time 0.0"},image,
                 {"type":"text","text":"asset A time 2.0"},image,
                 {"type":"text","text":"asset B time 3.0"},image]
        before=copy.deepcopy(content)
        result=compact_observations(content)
        self.assertEqual(content,before)
        self.assertEqual(sum(x["type"]=="image_url" for x in result),1)
        for stamp in ("asset A time 0.0","asset A time 2.0","asset B time 3.0"):
            self.assertIn({"type":"text","text":stamp},result)
        self.assertEqual(sum("pixels identical to image I0001" in x.get("text","") for x in result),2)

    def test_distinct_image_or_detail_is_never_merged(self):
        content=[{"type":"image_url","image_url":{"url":"x","detail":"high"}},
                 {"type":"image_url","image_url":{"url":"x","detail":"low"}},
                 {"type":"image_url","image_url":{"url":"y","detail":"high"}}]
        self.assertEqual(sum(x["type"]=="image_url" for x in compact_observations(content)),3)
