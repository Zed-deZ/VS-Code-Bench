import json, subprocess, unittest
from types import SimpleNamespace
from unittest.mock import patch
from vcbench.dependencies import video_dependencies

class DependencyChecks(unittest.TestCase):
    def setUp(self):
        self.runtime={"image":"sha256:"+64*"a","commands":{"python":"/python"}}
    def test_missing_package_is_not_reported_ready(self):
        evidence={"status":"missing","missing":[{"package":"opencv-python","actual":None}]}
        with patch("vcbench.dependencies.subprocess.run",return_value=SimpleNamespace(returncode=0,stdout=json.dumps(evidence))) as p:
            self.assertEqual(video_dependencies(self.runtime),evidence)
            command=p.call_args.args[0]
            self.assertEqual(command[command.index("--network")+1],"none")
            self.assertIn("--read-only",command)
            self.assertIn("OPENBLAS_NUM_THREADS=1",command)
    def test_broken_binary_dependency_reports_failure(self):
        with patch("vcbench.dependencies.subprocess.run",return_value=SimpleNamespace(returncode=1,stderr="libGL missing")):
            self.assertEqual(video_dependencies(self.runtime)["status"],"unavailable")
    def test_timeout_is_observation_failure(self):
        with patch("vcbench.dependencies.subprocess.run",side_effect=subprocess.TimeoutExpired("docker",60)):
            self.assertEqual(video_dependencies(self.runtime)["status"],"unavailable")
