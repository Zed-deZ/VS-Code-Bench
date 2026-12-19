"""Durable single-turn video answer collection, separate from author-code execution.

An answer is never regenerated on resume. Rendering consumes its exact persisted
text and never constructs an API client. Each case runs in a fresh process because
the original author bindings keep process-local runtime state.
"""
import contextlib
from collections import Counter, deque
import fcntl
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import time

from .leases import slot_for
from .clients import Api
from .core import DeliveryUnknown, ProtocolError, Unavailable, digest, fingerprint, read, save
from .resources import bind, versions
from .videos import Session, single_turn_content

PROTOCOL = "single-turn-video-staged-v1"


def durable(path, value):
    save(path, value)
    with path.open("rb") as stream:
        os.fsync(stream.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def birth(pid):
    try:
        return (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def folder_for(root, row):
    return root / "cases" / fingerprint(row["uid"])


def claim(folder, phase, uid):
    path = folder / (phase + "-started.json")
    try:
        with path.open("x") as out:
            json.dump(dict(uid=uid, phase=phase, controller_pid=os.getpid(),
                           controller_birth=birth(os.getpid()), started_at=time.time()), out)
            out.flush()
            os.fsync(out.fileno())
    except FileExistsError:
        return False
    return True


def error_result(row, exc, phase, api=None):
    status = ("delivery_unknown" if isinstance(exc, DeliveryUnknown) else
              "blocked_dependency" if isinstance(exc, (Unavailable, FileNotFoundError, ModuleNotFoundError)) else "failed")
    return dict(uid=row["uid"], track="single-turn", client="api", status=status,
                phase=phase, reason=f"{type(exc).__name__}: {exc}",
                author_dispatches=api.calls if api else 0,
                model_tool_calls=api.tools_used if api else 0)


def collect(cfg, row, root):
    folder = folder_for(root, row)
    api = None
    try:
        bound = bind(cfg, row, folder / "inputs")
        durable(folder / "public-inputs.json", bound)
        session = Session(cfg, row, bound, folder, "api", "single-turn", run_root=root)
        messages = [{"role": "user", "content": single_turn_content(session, row)}]
        durable(folder / "model-input.json", messages)
        api = Api(cfg["api"], folder, strict=True)
        reply = api.ask(messages)
        if api.calls != 1 or api.tools_used:
            raise ProtocolError("One dispatch and zero tools required")
        durable(folder / "assistant.json", reply)
        submission = folder / "submission.txt"
        with submission.open("xb") as out:
            out.write(reply["content"].encode("utf-8"))
            out.flush()
            os.fsync(out.fileno())
        evidence = {name: digest(folder / name) for name in
                    ("model-input.json", "public-inputs.json", "assistant.json", "submission.txt",
                     "call-0001.request.json", "call-0001.receipt.json")}
        durable(folder / "answer.json", dict(uid=row["uid"], status="answered", protocol=PROTOCOL,
                  completed_at=time.time(), author_dispatches=api.calls, model_tool_calls=api.tools_used,
                  files=evidence, endpoint_kind=cfg["api"].get("endpoint_kind", "unverified")))
    except Exception as exc:
        durable(folder / "result.json", error_result(row, exc, "answer", api))
        if api and api.calls and not (folder/"call-0001.receipt.json").exists() and cfg["api"].get("stop_on_api_error",False):
            # Keep this marker and all attempted answers. Rendering never waits on it.
            try:
                with (root/"API_HOLD.json").open("x") as out:
                    json.dump(dict(uid=row["uid"],reason=f"{type(exc).__name__}: {exc}",utc=time.time()),out)
                    out.flush()
                    os.fsync(out.fileno())
            except FileExistsError:
                pass


def verified_answer(folder, row):
    answer = read(folder / "answer.json")
    if (answer.get("uid") != row["uid"] or answer.get("protocol") != PROTOCOL or
            answer.get("author_dispatches") != 1 or answer.get("model_tool_calls") != 0):
        raise ProtocolError("Invalid persisted single-turn evidence")
    required = {"model-input.json", "public-inputs.json", "assistant.json", "submission.txt",
                "call-0001.request.json", "call-0001.receipt.json"}
    if set(answer["files"]) != required:
        raise ProtocolError("Incomplete answer evidence")
    for name, expected in answer["files"].items():
        if digest(folder / name) != expected:
            raise ProtocolError("Answer evidence changed: " + name)
    if len(list(folder.glob("call-*.request.json"))) != 1:
        raise ProtocolError("Persisted answer contains multiple dispatches")
    receipt = read(folder / "call-0001.receipt.json")
    if receipt.get("tools"):
        raise ProtocolError("Persisted answer contains a model tool call")
    text = (folder / "submission.txt").read_bytes().decode("utf-8")
    if read(folder / "assistant.json")["content"] != text:
        raise ProtocolError("Submission differs from original assistant reply")
    bound = read(folder / "public-inputs.json")
    for asset in bound["assets"]:
        if digest(Path(asset["path"])) != asset["sha256"]:
            raise ProtocolError("Public input changed after answering")
    return answer, bound, text


@contextlib.contextmanager
def render_permit(cfg,folder):
    pool=cfg.get("video",{}).get("render_pool")
    if not pool:
        yield
        return
    count=int(pool["slots"])
    if count<1:
        raise ValueError("render_pool slots must be positive")
    directory=Path(pool["directory"])
    directory.mkdir(parents=True,exist_ok=True)
    while True:
        acquired=None
        for index in range(count):
            stream=(directory/f"{index:04d}.lock").open("a+")
            try:
                fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                stream.close()
                continue
            acquired=stream
            break
        if acquired is not None:
            try:
                durable(folder/"render-permit.json",dict(slot=index,pid=os.getpid(),birth=birth(os.getpid()),acquired_at=time.time()))
                yield
            finally:
                acquired.close()
            return
        time.sleep(0.2)


def render_case(cfg, row, root):
    folder=folder_for(root,row)
    with render_permit(cfg,folder):
        _render_case(cfg,row,root)


def _render_case(cfg, row, root):
    folder = folder_for(root, row)
    try:
        answer, bound, text = verified_answer(folder, row)
        stage = folder / "render"
        stage.mkdir()
        # No Api constructor and no model credential access in this phase.
        session = Session(cfg, row, bound, stage, "api", "single-turn", run_root=root)
        session.invoke("submit", {"submission_json": text})
        path = session.result(require_finish=False).resolve(strict=True)
        if not path.is_relative_to(folder.resolve()):
            raise ProtocolError("Output outside case directory")
        result = dict(uid=row["uid"], track="single-turn", client="api", status="completed",
                      phase="render", artifact=str(path.relative_to(root)), sha256=digest(path),
                      strict_request_verified=True, author_dispatches=1, model_tool_calls=0,
                      dispatch_evidence=answer["endpoint_kind"],
                      strict_certified=answer["endpoint_kind"] == "provider",
                      answer_sha256=digest(folder / "answer.json"))
        sidecar = path.parent / "solution.json"
        if row["module"] == "video-editing" and sidecar.is_file():
            if not sidecar.resolve().is_relative_to(folder.resolve()):
                raise ProtocolError("Sidecar outside case directory")
            result["attachments"] = {"solution.json": dict(artifact=str(sidecar.relative_to(root)), sha256=digest(sidecar))}
    except Exception as exc:
        result = error_result(row, exc, "render")
        result.update(author_dispatches=1, model_tool_calls=0)
    durable(folder / "result.json", result)


def records(root, selected):
    out = []
    for row in selected:
        folder = folder_for(root, row)
        if (folder / "result.json").exists():
            out.append(read(folder / "result.json"))
            continue
        status = "pending"
        for phase in ("render", "answer"):
            path = folder / (phase + "-started.json")
            if path.exists():
                owner = read(path)
                alive = owner.get("controller_birth") and birth(owner["controller_pid"]) == owner["controller_birth"]
                status = ("rendering" if phase == "render" else "answering") if alive else phase + "_interrupted_unknown"
                break
        if not (folder / "render-started.json").exists() and (folder / "answer.json").exists():
            status = "render_pending"
        out.append(dict(uid=row["uid"], status=status,
                        author_dispatches=1 if (folder / "call-0001.request.json").exists() else 0))
    return out


def snapshot(root, selected):
    result = records(root, selected)
    # Separate stage locks allow answer collection and rendering to run independently.
    # This manifest is a snapshot; per-case records remain authoritative.
    with (root / ".snapshot.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        durable(root / "stage-status.json", dict(observed_at=time.time(), outcomes=dict(Counter(r["status"] for r in result)),
                answered=sum((folder_for(root,r)/"answer.json").exists() for r in selected)))
        temp = root / "predictions.tmp"
        temp.write_text("".join(json.dumps(r) + "\n" for r in result))
        temp.replace(root / "predictions.jsonl")
    return result


def queue(cfg, selected, root, phase, workers):
    if workers < 1:
        raise ValueError("workers must be positive")
    with (root / ("." + phase + ".lock")).open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ProtocolError("This stage already has a controller") from exc
        waiting, active = deque(selected), []
        while waiting or active:
            still_running = []
            for proc,slot in active:
                if proc.is_alive():
                    still_running.append((proc,slot))
                else:
                    proc.join()
            active = still_running
            stopped = any((root / n).exists() for n in ("STOP", "OPERATOR_STOP"))
            hold = phase == "answer" and ((root/"API_HOLD.json").exists() or (cfg.get("api", {}).get("lease_dir") and (Path(cfg["api"]["lease_dir"]) / "provider-hold.json").exists()))
            if stopped or hold:
                waiting.clear()  # Claims for pending cases are not created.
            while waiting and len(active) < workers:
                if any((root/n).exists() for n in ("STOP","OPERATOR_STOP")) or phase=="answer" and ((root/"API_HOLD.json").exists() or cfg.get("api",{}).get("lease_dir") and (Path(cfg["api"]["lease_dir"])/"provider-hold.json").exists()):
                    waiting.clear()
                    break
                slot=None
                count=len(cfg.get("api",{}).get("key_envs",[])) if phase=="answer" else 0
                if count:
                    busy={slot for proc,slot in active}
                    index=next((i for i,row in enumerate(waiting) if slot_for(folder_for(root,row),count) not in busy),None)
                    if index is None:
                        break
                    waiting.rotate(-index)
                    row=waiting.popleft()
                    waiting.rotate(index)
                    slot=slot_for(folder_for(root,row),count)
                else:
                    row=waiting.popleft()
                folder = folder_for(root, row)
                folder.mkdir(parents=True, exist_ok=True)
                if (folder / "result.json").exists():
                    continue
                if phase == "answer" and (folder / "answer.json").exists():
                    continue
                if phase == "render" and not (folder / "answer.json").exists():
                    continue
                if not claim(folder, phase, row["uid"]):
                    continue  # Includes unknown/interrupted attempts. Never replay.
                proc = multiprocessing.get_context("fork").Process(
                    target=collect if phase == "answer" else render_case, args=(cfg, row, root))
                proc.start()
                active.append((proc,slot))
            snapshot(root, selected)
            if active:
                time.sleep(0.2)
        return snapshot(root, selected)
