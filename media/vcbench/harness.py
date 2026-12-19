import base64
import json
import fcntl
import hashlib
import re
import time
from contextlib import contextmanager
import math
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from .clients import parts
from .core import DeliveryUnknown, ProtocolError, Unavailable, save


def durable_json(path, value):
    """Replace a receipt atomically, syncing contents and the containing directory."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2).encode()+b"\n"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        temporary.unlink(missing_ok=True)


def tool_error(message):
    return {"isError": True, "content": [{"type": "text", "text": message}]}


class CallLedger:
    """One CLI invocation's identities; unfinished accepted calls are never replayed."""
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def folder(self, request_id):
        if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
            raise ValueError("Tool calls require a string or integer JSON-RPC id")
        identity = json.dumps(request_id, ensure_ascii=False, separators=(",", ":"))
        return self.directory / hashlib.sha256(identity.encode()).hexdigest()

    @contextmanager
    def locked(self, path):
        created = not path.parent.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        if created:
            fd = os.open(path.parent.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        with path.open("a+") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield

    def event(self, folder, event, **changes):
        status_path = folder / "status.json"
        status = json.loads(status_path.read_bytes()) if status_path.exists() else {}
        now = time.time()
        record = {"event": event, "at": now, **changes}
        with (folder / "events.jsonl").open("ab") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False).encode()+b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        status.update(changes)
        status.update(updated_at=now, last_event=event)
        durable_json(status_path, status)

    def delivery(self, request_id, event, **changes):
        folder = self.folder(request_id)
        with self.locked(folder / ".call.lock"):
            if not (folder / "request.json").exists():
                raise ValueError("Delivery report has no accepted call")
            self.event(folder, event, delivery_state=event, **changes)

    def invoke(self, request_id, params, session):
        folder = self.folder(request_id)
        with self.locked(folder / ".call.lock"):
            request_path, response_path = folder / "request.json", folder / "response.json"
            canonical = json.dumps(params, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                   separators=(",", ":"))
            fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
            if request_path.exists():
                request = json.loads(request_path.read_bytes())
                if request["parameters_sha256"] != fingerprint:
                    self.event(folder, "identity_conflict", rejected_parameters_sha256=fingerprint)
                    return tool_error("JSON-RPC id reused with different tool parameters; no execution")
                if response_path.exists():
                    raw = response_path.read_bytes()
                    status_path = folder / "status.json"
                    status = json.loads(status_path.read_bytes()) if status_path.exists() else {}
                    expected = status.get("response_sha256")
                    if expected and hashlib.sha256(raw).hexdigest() != expected:
                        self.event(folder, "retained_response_integrity_failed", receipt_integrity="failed")
                        return tool_error("Retained tool response hash changed; no execution or automatic repair")
                    # A crash may leave the atomic result before its status update.
                    # Retain the bytes without inventing a classified execution end.
                    changes = {}
                    if status.get("execution_state") not in ("completed", "unknown"):
                        changes["execution_state"] = "unknown"
                        changes["result_status"] = "retained_response_without_completion_status"
                    self.event(folder, "retained_response_read", **changes)
                    return json.loads(raw)
                # Acquiring this lock proves no earlier handler still owns this call.
                # A crash may have occurred before or after any side effect: do not infer failure.
                message = "Accepted tool call has no sealed result; execution is unknown and will not be replayed"
                self.event(folder, "unsealed_call_observed", execution_state="unknown", error=message)
                return tool_error(message)
            durable_json(request_path, {"operation_id": folder.name, "request_id": request_id,
                         "parameters_sha256": fingerprint, "params": params, "accepted_at": time.time()})
            self.event(folder, "accepted", operation_id=folder.name, request_id=request_id,
                       execution_state="accepted", delivery_state="pending")
            # Author state is mutable. Only one invocation may run for this case, even
            # when several connections or a repeated id arrive concurrently.
            with self.locked(self.directory / ".invoke.lock"):
                self.event(folder, "execution_started", execution_state="running", executor_pid=os.getpid())
                execution_state = "completed"
                try:
                    answer, observations = session.invoke(params["name"], params.get("arguments", {}))
                    content = [{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}]
                    for item in observations:
                        if item["type"] == "input_text":
                            content.append({"type": "text", "text": item["text"]})
                        elif item["type"] == "input_image":
                            head, data = item["image_url"].split(";base64,", 1)
                            content.append({"type": "image", "mimeType": head[5:], "data": data})
                    result = {"content": content}
                except (ValueError, KeyError, PermissionError) as exc:
                    result = tool_error(str(exc))
                except Exception as exc:
                    execution_state = "unknown"
                    result = tool_error(f"Tool execution raised {type(exc).__name__}: {exc}; no automatic replay")
                durable_json(response_path, result)
                self.event(folder, "result_sealed", execution_state=execution_state,
                           response_sha256=hashlib.sha256(response_path.read_bytes()).hexdigest())
                return result


class Bridge(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    # Accepted executions survive a relay/client disconnect; closing waits for them.
    daemon_threads = False
    block_on_close = True

    def __init__(self, address, session, ledger_directory=None):
        self.session = session
        self.ledger = CallLedger(ledger_directory or Path(session.directory) / "tool-calls")
        super().__init__(address, Handler)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        req = json.loads(self.rfile.readline())
        session, ledger = self.server.session, self.server.ledger
        method = req.get("method")
        if method == "tools/list":
            result = {"tools": [{"name": t["name"], "description": t["description"],
                                "inputSchema": t["parameters"]} for t in session.tools]}
        elif method == "delivery/report":
            event = req["event"]
            if event not in ("relay_stdout_written", "client_disconnected"):
                raise ValueError("Invalid private delivery report")
            ledger.delivery(req["id"], event)
            result = {"recorded": True}
        elif method == "tools/call":
            result = ledger.invoke(req.get("id"), req["params"], session)
        else:
            result = tool_error("Unsupported bridge method")
        try:
            self.wfile.write(json.dumps(result, ensure_ascii=False).encode()+b"\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            if method == "tools/call":
                ledger.delivery(req["id"], "connection_closed")
        else:
            if method == "tools/call":
                # This proves a socket write, not that the model consumed the reply.
                ledger.delivery(req["id"], "response_written")


def cli_ready(opts, client):
    binary = shutil.which(opts.get("binary",client))
    if not binary or not opts.get("model"):
        raise Unavailable(f"Set [{client}].model and install its executable or set binary")
    return binary


def execute(client, opts, directory, content, session=None):
    from .cli_bridge import transport
    number = len(list(directory.glob("harness-*"))) + 1
    with transport(opts,client,directory/f"wire-{number:04d}") as (effective,env):
        return _execute(client,effective,directory,content,session,env)


def execution_limits(client, opts, session):
    profile = getattr(getattr(session, "author", None), "profile", {})
    unlimited = profile.get("profile_id") == "author-unlimited-v1"
    timeout = opts.get("timeout", None if unlimited else 1200)
    mcp_default = (2147483.647 if client == "claude" else 31536000) if unlimited else None
    mcp_timeout = opts.get("mcp_tool_timeout", mcp_default)
    output_limit = opts.get("tool_output_token_limit", 2147483647 if unlimited else None)
    for name, value in (("timeout", timeout), ("mcp_tool_timeout", mcp_timeout)):
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                  or not math.isfinite(value) or value <= 0):
            raise ValueError(name+" must be a positive finite number of seconds")
    if client == "claude" and mcp_timeout is not None and not 1 <= mcp_timeout <= 2147483.647:
        raise ValueError("Claude MCP timeout must be 1..2147483.647 seconds (millisecond timer range)")
    if output_limit is not None and (isinstance(output_limit, bool) or not isinstance(output_limit, int) or output_limit <= 0):
        raise ValueError("tool_output_token_limit must be a positive integer")
    return {"harness_timeout_seconds": timeout, "harness_timeout_explicit": "timeout" in opts,
            "author_profile": profile.get("profile_id"), "unlimited_author": unlimited,
            "mcp_tool_timeout_seconds": mcp_timeout, "mcp_timeout_explicit": "mcp_tool_timeout" in opts,
            "tool_output_token_limit": output_limit,
            "mcp_wait_is_unlimited": False,
            "claude_idle_timeout_ms": 0 if unlimited and client == "claude" else None}


def claude_transport_version(binary):
    """Record capability without rejecting older stdio clients with no idle cap."""
    record = {"version": None, "verification": "unverified",
              "stdio_idle_policy": "unverified", "supports_idle_control": False,
              "policy_reference": "https://code.claude.com/docs/en/env-vars"}
    try:
        probe = subprocess.run([binary, "--version"], capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        record["probe_error"] = type(exc).__name__
        return record
    text = probe.stdout.decode(errors="replace") if isinstance(probe.stdout, bytes) else probe.stdout
    match = re.search(r"\b(\d+)\.(\d+)\.(\d+)\b", text or "")
    if probe.returncode or not match:
        record["probe_error"] = "unrecognized local --version"
        return record
    current = tuple(map(int, match.groups()))
    modern = current >= (2, 1, 203)
    record.update(version=match.group(0), verification="local --version",
                  supports_idle_control=modern,
                  stdio_idle_policy="disabled_by_configuration" if modern else "not_applicable_before_2.1.203")
    return record


def _execute(client, opts, directory, content, session, extra_env):
    limits = execution_limits(client, opts, session)
    binary = cli_ready(opts,client)
    folder = directory/f"harness-{len(list(directory.glob('harness-*')))+1:04d}"
    folder.mkdir()
    durable_json(folder/"input.json", content)
    if client == "claude" and limits["unlimited_author"]:
        version = claude_transport_version(binary)
        durable_json(folder/"client-version.json", version)
        limits["claude_wait_policy_verification"] = version["stdio_idle_policy"]
        if not version["supports_idle_control"]:
            limits["claude_idle_timeout_ms"] = None
    durable_json(folder/"limits.json", limits)
    # Respect the operator's filesystem scope. A separate short directory can be
    # selected for Unix sockets without moving durable evidence out of the run.
    private_base = opts.get("private_tmp") or os.environ.get("VCBENCH_CLI_TMPDIR") or tempfile.gettempdir()
    private_base = Path(private_base).resolve()
    private_base.mkdir(parents=True, exist_ok=True)
    if len(os.fsencode(str(private_base / ("vcb-cli-" + "x"*8) / "case.sock"))) >= 108:
        raise Unavailable("CLI temporary path is too long for a Unix socket; set VCBENCH_CLI_TMPDIR to a shorter directory")
    with tempfile.TemporaryDirectory(prefix="vcb-cli-", dir=private_base) as raw:
        private = Path(raw)
        work = private/"work"
        work.mkdir()
        sock = str(private/"case.sock")
        private_names = set(os.environ.get("VCBENCH_PRIVATE_ENV_NAMES","").split())
        env = {k:v for k,v in os.environ.items() if k not in private_names}
        if opts.get("chat_api"):
            for name in opts["chat_api"].get("key_envs",[opts["chat_api"].get("key_env","VCBENCH_API_KEY")]):
                env.pop(name,None)
        env.update(extra_env)
        relay = str(Path(__file__).with_name("mcp_relay.py"))
        mcp = {"command":sys.executable,"args":["-I",relay,sock]}
        bridge = Bridge(sock,session,folder/"tool-calls") if session else None
        if bridge:
            threading.Thread(target=bridge.serve_forever,daemon=True).start()
        try:
            if client == "claude":
                env["CLAUDE_AUTO_BACKGROUND_TASKS"] = "0"
                if opts.get("effort"):
                    env["CLAUDE_CODE_EFFORT_LEVEL"] = str(opts["effort"])
                if session and limits["mcp_tool_timeout_seconds"] is not None:
                    milliseconds = round(limits["mcp_tool_timeout_seconds"]*1000)
                    mcp["timeout"] = milliseconds
                    env["MCP_TOOL_TIMEOUT"] = str(milliseconds)
                if limits["claude_idle_timeout_ms"] is not None:
                    env["CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT"] = str(limits["claude_idle_timeout_ms"])
                if limits["tool_output_token_limit"] is not None:
                    env["MAX_MCP_OUTPUT_TOKENS"] = str(limits["tool_output_token_limit"])
                cfg = {"mcpServers":{"vcbench":mcp} if session else {}}
                cmd = [binary,"-p","--model",opts["model"],"--setting-sources","","--strict-mcp-config","--mcp-config",json.dumps(cfg),"--tools","","--no-session-persistence","--disable-slash-commands","--input-format","stream-json","--output-format","stream-json","--verbose"]
                if session:
                    cmd += ["--allowedTools","mcp__vcbench__*"]
                if opts.get("effort"):
                    cmd += ["--effort",opts["effort"]]
                stdin = json.dumps({"type":"user","message":{"role":"user","content":parts(content)}})+"\n"
            else:
                home = private/"codex"
                home.mkdir(mode=0o700)
                original = Path(os.environ.get("CODEX_HOME",Path.home()/".codex"))
                if (original/"auth.json").is_file():
                    shutil.copyfile(original/"auth.json",home/"auth.json")
                    (home/"auth.json").chmod(0o600)
                env["CODEX_HOME"] = str(home)
                config = ['approval_policy = "never"','web_search = "disabled"','project_doc_max_bytes = 0','[features]']
                for name in ("shell_tool","unified_exec","multi_agent","apps","plugins","hooks","memories","image_generation","browser_use","computer_use","in_app_browser","view_image","skill_search","goals","code_mode"):
                    config.append(name + " = false")
                if limits["tool_output_token_limit"] is not None:
                    # Preserve native feedback; do not impose the CLI's short
                    # per-tool truncation budget on the unlimited author.
                    config.insert(0,"tool_output_token_limit = "+str(limits["tool_output_token_limit"]))
                if opts.get("base_url"):
                    from urllib.parse import urlsplit
                    u = urlsplit(opts["base_url"])
                    if u.username or u.password or u.query or u.fragment or (u.scheme!="https" and not (u.scheme=="http" and u.hostname in ("localhost","127.0.0.1","::1"))):
                        raise ValueError("Invalid Codex provider URL")
                    config.insert(0,'model_provider = "vcbench"')
                    config += ["[model_providers.vcbench]",'name = "Visual Coding Bench"','wire_api = "responses"','base_url = '+json.dumps(opts["base_url"]),"request_max_retries = 0","stream_max_retries = 0"]
                    if opts.get("requires_openai_auth",False):
                        config.append("requires_openai_auth = true")
                    elif opts.get("key_env"):
                        config.append("env_key = "+json.dumps(opts["key_env"]))
                if session:
                    config += ["[mcp_servers.vcbench]","required = true","default_tools_approval_mode = \"approve\"","command = "+json.dumps(mcp["command"]),"args = "+json.dumps(mcp["args"])]
                if session and limits["mcp_tool_timeout_seconds"] is not None:
                    config += ["startup_timeout_sec = 60",
                               "tool_timeout_sec = "+str(limits["mcp_tool_timeout_seconds"])]
                (home/"config.toml").write_text("\n".join(config))
                cmd = [binary,"exec","--ignore-rules","--ephemeral","--skip-git-repo-check","--json","-s","read-only","-m",opts["model"],"-o",str(private/"answer")]
                if opts.get("effort"):
                    cmd += ["-c","model_reasoning_effort="+json.dumps(opts["effort"])]
                prompt = []
                for n,item in enumerate(content):
                    if item["type"]=="text":
                        prompt.append(item["text"])
                    else:
                        url = item["image_url"]["url"]
                        path = private/f"input-{n}.png"
                        path.write_bytes(base64.b64decode(url.split(",",1)[1]))
                        cmd += ["-i",str(path)]
                cmd.append("-")
                stdin = "\n".join(prompt)
            with (folder/"events.jsonl").open("wb") as out,(folder/"stderr.log").open("wb") as err:
                try:
                    rc = subprocess.run(cmd,input=stdin.encode(),cwd=work,env=env,stdout=out,stderr=err,timeout=limits["harness_timeout_seconds"]).returncode
                except subprocess.TimeoutExpired as exc:
                    raise DeliveryUnknown("Harness invocation timed out") from exc
            if rc:
                failure=directory/f"wire-{int(folder.name.split('-')[1]):04d}"/"upstream-chat"/"bridge-error.json"
                if failure.exists():
                    record=json.loads(failure.read_bytes())
                    if record.get("type")=="Unavailable":
                        raise Unavailable(record["reason"])
                    sent=list(failure.parent.glob("call-*.request.json"))
                    if record.get("type")=="ProtocolError" or (not sent and record.get("type")!="DeliveryUnknown"):
                        raise ProtocolError(record["reason"])
                raise DeliveryUnknown(f"{client} exited {rc}; inspect retained harness log")
            events = [json.loads(line) for line in (folder/"events.jsonl").read_bytes().splitlines() if line]
            if client=="claude":
                for e in events:
                    for b in e.get("message",{}).get("content",[]) if isinstance(e.get("message",{}).get("content"),list) else []:
                        if isinstance(b,dict) and b.get("type")=="tool_use" and not (session and b["name"].startswith("mcp__vcbench__")):
                            raise ProtocolError("Unregistered CLI tool")
                last = next((e for e in reversed(events) if e.get("type")=="result"),{})
                if last.get("is_error") or not last.get("result"):
                    raise ProtocolError("Missing successful Claude result")
                return last["result"]
            for e in events:
                item = e.get("item",{})
                kind = item.get("type")
                if kind in ("command_execution","file_change","web_search","collab_tool_call") or (kind=="mcp_tool_call" and (not session or item.get("server")!="vcbench")):
                    raise ProtocolError("Unregistered Codex tool")
            if not any(e.get("type")=="turn.completed" for e in events):
                raise DeliveryUnknown("No completed Codex turn")
            return (private/"answer").read_text()
        finally:
            if bridge:
                bridge.shutdown()
                bridge.server_close()
