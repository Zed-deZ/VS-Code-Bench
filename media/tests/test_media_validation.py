import math
import unittest
import subprocess
from unittest.mock import patch
from vcbench.media_validation import validation_timeout, bind_validation_source, run_media_decode, MediaValidationTimeout

class MediaValidationTests(unittest.TestCase):
    def test_long_media_gets_duration_aware_validation(self):
        self.assertGreater(validation_timeout(90, math.inf), 30)
        self.assertGreater(validation_timeout(90), validation_timeout(8))
        self.assertEqual(validation_timeout(90, 15), 15)
        with self.assertRaises(TimeoutError):
            validation_timeout(90, 0)
        for invalid in (-1,float("nan"),float("inf")):
            with self.assertRaises(ValueError):
                validation_timeout(invalid)

    def test_adapter_maps_all_av_streams_and_fails_closed(self):
        source="subprocess.run(['-i', str(video), '-f', 'null', '-'], timeout=max(1, min(30, execution_left)))"
        adapted=bind_validation_source(source)
        self.assertIn("'0:v'",adapted)
        self.assertIn("'0:a?'",adapted)
        self.assertIn("validation_timeout(metadata['duration'], execution_left)",adapted)
        with self.assertRaises(ValueError):
            bind_validation_source("different source layout")

    def test_media_timeout_is_identifiable_as_bench_inspection(self):
        with patch("vcbench.media_validation.subprocess.run",side_effect=subprocess.TimeoutExpired("fixture",120)):
            with self.assertRaises(MediaValidationTimeout):
                run_media_decode(["fixture"],timeout=120)
