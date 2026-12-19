import concurrent.futures
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from vcbench.core import Unavailable
from vcbench.harness import Bridge, CallLedger, _execute, execution_limits
from vcbench import mcp_relay


class FakeSession:
    tools = []
    def __init__(self):
        self.author = SimpleNamespace(profile={"profile_id": "author-unlimited-v1"})
        self.online_assets = False
        self.calls = []
    def invoke(self, name, arguments):
        self.calls.append((name, arguments))
        return {"accepted": arguments}, []


def crash_after_side_effect(directory):
    class CrashingSession:
        def invoke(self, name, arguments):
            Path(directory, "side-effect").write_text("once")
            os._exit(17)
    CallLedger(directory).invoke("crash", {"name": "submit", "arguments": {}}, CrashingSession())


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ledger = CallLedger(self.root / "tool-calls")
        self.session = FakeSession()
        self.params = {"name": "submit", "arguments": {"source": "trusted test fixture"}}

    def test_same_id_returns_sealed_response_distinct_id_executes(self):
        first = self.ledger.invoke(1, self.params, self.session)
        self.assertEqual(first, self.ledger.invoke(1, self.params, self.session))
        self.assertEqual(len(self.session.calls), 1)
        self.ledger.invoke(2, self.params, self.session)
        self.assertEqual(len(self.session.calls), 2)
        folder = self.ledger.folder(1)
        status = json.loads((folder / "status.json").read_bytes())
        self.assertEqual(status["execution_state"], "completed")
        self.assertEqual(status["response_sha256"], hashlib.sha256((folder/"response.json").read_bytes()).hexdigest())

    def test_result_before_completion_status_is_retained_without_reexecution(self):
        expected=self.ledger.invoke("status-gap", self.params, self.session)
        folder=self.ledger.folder("status-gap")
        (folder/"status.json").write_text('{"execution_state":"running"}')
        self.assertEqual(self.ledger.invoke("status-gap",self.params,self.session),expected)
        self.assertEqual(len(self.session.calls),1)
        status=json.loads((folder/"status.json").read_bytes())
        self.assertEqual(status["execution_state"],"unknown")
        self.assertEqual(status["result_status"],"retained_response_without_completion_status")

    def test_changed_retained_response_is_not_replayed_or_silently_trusted(self):
        self.ledger.invoke("tamper", self.params, self.session)
        (self.ledger.folder("tamper")/"response.json").write_text('{"content":[]}')
        response = self.ledger.invoke("tamper", self.params, self.session)
        self.assertTrue(response["isError"])
        self.assertIn("hash changed", response["content"][0]["text"])
        self.assertEqual(len(self.session.calls),1)

    def test_identity_collision_rejected_and_integer_string_ids_distinct(self):
        original = self.ledger.invoke(1, self.params, self.session)
        conflict = self.ledger.invoke(1, {"name": "finish"}, self.session)
        self.assertTrue(conflict["isError"])
        self.assertEqual(original, self.ledger.invoke(1, self.params, self.session))
        self.ledger.invoke("1", self.params, self.session)
        self.assertEqual(len(self.session.calls), 2)

    def test_duplicate_concurrent_id_executes_once_and_case_remains_serial(self):
        entered, release = threading.Event(), threading.Event()
        active = 0
        maximum = 0
        guard = threading.Lock()
        original = self.session.invoke
        def invoke(name, arguments):
            nonlocal active, maximum
            with guard:
                active += 1
                maximum = max(maximum, active)
            entered.set()
            if not release.wait(30):
                raise RuntimeError("test did not release fixture")
            result = original(name, arguments)
            with guard:
                active -= 1
            return result
        self.session.invoke = invoke
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(self.ledger.invoke, 1, self.params, self.session)
            self.assertTrue(entered.wait(30))
            same = pool.submit(self.ledger.invoke, 1, self.params, self.session)
            other = pool.submit(self.ledger.invoke, 2, self.params, self.session)
            try:
                status_path = self.ledger.folder(2)/"status.json"
                deadline = time.monotonic()+300
                while not status_path.exists() and time.monotonic()<deadline:
                    time.sleep(.01)
                # An independent reader can inspect the accepted queue entry while invoke is blocked.
                self.assertEqual(json.loads(status_path.read_bytes())["execution_state"], "accepted")
                self.assertEqual(json.loads((self.ledger.folder(1)/"status.json").read_bytes())["execution_state"], "running")
            finally:
                release.set()
            self.assertEqual(first.result(30), same.result(30))
            other.result(30)
        self.assertEqual(len(self.session.calls), 2)
        self.assertEqual(maximum, 1)

    def test_process_crash_after_side_effect_is_unknown_not_replayed(self):
        proc = multiprocessing.get_context("fork").Process(target=crash_after_side_effect, args=(str(self.ledger.directory),))
        proc.start()
        try:
            proc.join(30)
            self.assertEqual(proc.exitcode, 17)
        finally:
            if proc.is_alive():
                proc.terminate()
                proc.join(10)
        result = CallLedger(self.ledger.directory).invoke("crash", {"name": "submit", "arguments": {}}, self.session)
        self.assertTrue(result["isError"])
        self.assertEqual(self.session.calls, [])
        self.assertEqual((self.ledger.directory/"side-effect").read_text(), "once")
        status = json.loads((self.ledger.folder("crash")/"status.json").read_bytes())
        self.assertEqual(status["execution_state"], "unknown")

    def test_socket_disconnect_does_not_cancel_accepted_result(self):
        entered, release = threading.Event(), threading.Event()
        original = self.session.invoke
        def invoke(name, arguments):
            entered.set()
            if not release.wait(30):
                raise RuntimeError("test did not release fixture")
            return original(name, arguments)
        self.session.invoke = invoke
        address = str(self.root/"bridge.sock")
        server = Bridge(address, self.session, self.ledger.directory)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(address)
                client.sendall(json.dumps({"id": "lost", "method": "tools/call", "params": self.params}).encode()+b"\n")
                self.assertTrue(entered.wait(30))
                client.shutdown(socket.SHUT_RDWR)
            release.set()
            deadline = time.monotonic()+30
            folder = self.ledger.folder("lost")
            while time.monotonic()<deadline:
                if (folder/"status.json").exists():
                    status = json.loads((folder/"status.json").read_bytes())
                    if status.get("delivery_state")=="connection_closed":
                        break
                time.sleep(.01)
            self.assertEqual(status["execution_state"], "completed")
            self.assertEqual(status["delivery_state"], "connection_closed")
            self.assertTrue((folder/"response.json").exists())
            retained = mcp_relay.exchange(address, {"id": "lost", "method": "tools/call", "params": self.params})
            self.assertEqual(retained, json.loads((folder/"response.json").read_bytes()))
            self.assertEqual(len(self.session.calls), 1)
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_relay_stdout_failure_records_delivery_without_reexecution(self):
        class ClosedOutput:
            def write(self, text):
                raise BrokenPipeError()
            def flush(self):
                pass
        req = {"id": 7, "method": "tools/call", "params": self.params}
        with patch.object(mcp_relay.sys, "argv", ["relay", "/fixture/socket"]), \
             patch.object(mcp_relay.sys, "stdin", [json.dumps(req)+"\n"]), \
             patch.object(mcp_relay.sys, "stdout", ClosedOutput()), \
             patch.object(mcp_relay, "exchange", return_value={"content": []}) as exchange:
            mcp_relay.main()
        self.assertEqual(exchange.call_count, 2)
        self.assertEqual(exchange.call_args_list[0].args[1], req)
        self.assertEqual(exchange.call_args_list[1].args[1]["event"], "client_disconnected")


class WaitingPolicyTests(unittest.TestCase):
    def test_editing_and_generation_author_policy_is_not_online_asset_policy(self):
        session = FakeSession()
        for online in (False, True):
            session.online_assets = online
            for client in ("codex", "claude"):
                limits = execution_limits(client, {}, session)
                self.assertIsNone(limits["harness_timeout_seconds"])
                self.assertTrue(limits["unlimited_author"])
                self.assertGreater(limits["mcp_tool_timeout_seconds"], 1200)
                self.assertFalse(limits["mcp_wait_is_unlimited"])
                explicit = execution_limits(client, {"timeout": 7, "mcp_tool_timeout": 3, "tool_output_token_limit": 42}, session)
                self.assertEqual(explicit["harness_timeout_seconds"], 7)
                self.assertEqual(explicit["mcp_tool_timeout_seconds"], 3)
                self.assertEqual(explicit["tool_output_token_limit"], 42)
        self.assertEqual(execution_limits("codex", {}, None)["harness_timeout_seconds"], 1200)
        self.assertEqual(execution_limits("codex", {}, SimpleNamespace(online_assets=True))["harness_timeout_seconds"], 1200)
        for value in (0, -1, True, float("inf"), float("nan"), "7"):
            with self.assertRaises(ValueError):
                execution_limits("codex", {"mcp_tool_timeout": value}, session)

    def test_claude_configuration_has_checked_transport_policy(self):
        observed = {}
        def run(cmd, **kwargs):
            if cmd[-1] == "--version":
                return SimpleNamespace(returncode=0, stdout=b"2.1.203 (Claude Code)")
            observed.update(env=kwargs["env"], mcp=json.loads(cmd[cmd.index("--mcp-config")+1]))
            self.assertIsNone(kwargs["timeout"])
            kwargs["stdout"].write(b'{"type":"result","result":"fixture complete"}\n')
            return SimpleNamespace(returncode=0)
        with tempfile.TemporaryDirectory() as raw, \
             patch("vcbench.harness.cli_ready", return_value="/fixture/claude"), \
             patch("vcbench.harness.subprocess.run", side_effect=run):
            result = _execute("claude", {"model": "fixture"}, Path(raw), [{"type": "text", "text": "fixture"}], FakeSession(), {})
            self.assertEqual(result, "fixture complete")
            self.assertEqual(observed["mcp"]["mcpServers"]["vcbench"]["timeout"], 2147483647)
            self.assertEqual(observed["env"]["CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT"], "0")
            self.assertEqual(observed["env"]["MCP_TOOL_TIMEOUT"], "2147483647")
            self.assertEqual(json.loads((Path(raw)/"harness-0001/client-version.json").read_bytes())["version"], "2.1.203")

    def test_older_and_unknown_claude_keep_explicit_execution_limit(self):
        for version, policy in ((b"2.1.100", "not_applicable_before_2.1.203"),
                                (b"unrecognized version", "unverified")):
            observed = {}
            def run(cmd, **kwargs):
                if cmd[-1] == "--version":
                    return SimpleNamespace(returncode=0, stdout=version)
                observed.update(env=kwargs["env"])
                self.assertEqual(kwargs["timeout"], 7)
                kwargs["stdout"].write(b'{"type":"result","result":"fixture complete"}\n')
                return SimpleNamespace(returncode=0)
            with tempfile.TemporaryDirectory() as raw, \
                 patch("vcbench.harness.cli_ready", return_value="/fixture/claude"), \
                 patch("vcbench.harness.subprocess.run", side_effect=run):
                result = _execute("claude", {"model":"fixture", "timeout":7, "effort":"high"},
                                  Path(raw), [], FakeSession(), {})
                self.assertEqual(result,"fixture complete")
                limits = json.loads((Path(raw)/"harness-0001/limits.json").read_bytes())
                self.assertEqual(limits["claude_wait_policy_verification"], policy)
                self.assertIsNone(limits["claude_idle_timeout_ms"])
                self.assertFalse(limits["mcp_wait_is_unlimited"])
                self.assertEqual(observed["env"]["CLAUDE_AUTO_BACKGROUND_TASKS"], "0")
                self.assertEqual(observed["env"]["CLAUDE_CODE_EFFORT_LEVEL"], "high")

    def test_long_private_temp_path_rejected_before_model_call(self):
        with tempfile.TemporaryDirectory() as raw, \
             patch("vcbench.harness.cli_ready", return_value="/fixture/codex"), \
             patch("vcbench.harness.subprocess.run") as run:
            path = Path(raw)/("x"*100)
            with self.assertRaises(Unavailable):
                _execute("codex", {"model":"fixture","private_tmp":str(path)}, Path(raw), [],
                         FakeSession(), {})
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
