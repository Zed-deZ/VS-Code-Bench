import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from vcbench.core import tomllib
from vcbench.harness import _execute, execution_limits
from vcbench.videos import runtime_setup


class ToolAssistedClientTests(unittest.TestCase):
    def test_generation_clients_resolve_the_same_runtime(self):
        cfg = {"video": {"runtime": "runtime.json"}}
        shared = ({"image": "configured"}, {"profile": "full-online-8s-unlimited-v1"})
        with patch("vcbench.videos.resolve_runtime", return_value=shared) as resolver:
            for client in ("api", "codex", "claude"):
                self.assertEqual(runtime_setup(cfg, "video-generation", "tool-assisted", client), shared)
            self.assertEqual(resolver.call_count, 3)

    def test_unlimited_author_does_not_gain_cli_wall_clock_cap(self):
        session = SimpleNamespace(online_assets=True, author=SimpleNamespace(profile={"profile_id":"author-unlimited-v1"}))
        limits = execution_limits("codex", {}, session)
        self.assertIsNone(limits["harness_timeout_seconds"])
        self.assertFalse(limits["harness_timeout_explicit"])
        self.assertEqual(limits["mcp_tool_timeout_seconds"], 31536000)
        self.assertEqual(limits["tool_output_token_limit"], 2147483647)
        self.assertEqual(execution_limits("codex", {"timeout": 45}, session)["harness_timeout_seconds"], 45)
        self.assertIsNone(execution_limits("claude", {}, session)["harness_timeout_seconds"])
        for client, other in (("codex", None),
                              ("codex", SimpleNamespace(online_assets=False))):
            self.assertEqual(execution_limits(client, {}, other)["harness_timeout_seconds"], 1200)
        for invalid in (0, -1, True, "45", float("nan"), float("inf")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                execution_limits("codex", {"timeout": invalid}, session)

    def test_real_invocation_configuration_and_limits_record(self):
        session = SimpleNamespace(online_assets=True, tools=[], author=SimpleNamespace(profile={"profile_id":"author-unlimited-v1"}))
        observed = {}
        def invoke(cmd, **kwargs):
            observed.update(tomllib.loads((Path(kwargs["env"]["CODEX_HOME"])/"config.toml").read_text()))
            self.assertIsNone(kwargs["timeout"])
            Path(cmd[cmd.index("-o")+1]).write_text("fixture final")
            kwargs["stdout"].write(b'{"type":"turn.completed"}\n')
            return SimpleNamespace(returncode=0)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            with patch("vcbench.harness.cli_ready", return_value="/fixture/codex"), patch("vcbench.harness.subprocess.run", side_effect=invoke):
                text = _execute("codex", {"model": "fixture", "effort": "high"}, root,
                                [{"type": "text", "text": "fixture"}], session, {})
            self.assertEqual(text, "fixture final")
            self.assertEqual(observed["mcp_servers"]["vcbench"]["tool_timeout_sec"], 31536000)
            self.assertEqual(observed["mcp_servers"]["vcbench"]["startup_timeout_sec"], 60)
            self.assertEqual(observed["tool_output_token_limit"], 2147483647)
            self.assertFalse(observed["features"]["shell_tool"])
            self.assertEqual(observed["web_search"], "disabled")
            self.assertEqual(json.loads((root/"harness-0001/limits.json").read_text()),
                             execution_limits("codex", {}, session))
