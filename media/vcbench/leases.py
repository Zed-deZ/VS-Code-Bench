"""Stable credential assignment. A refused or ambiguous call never moves to another key."""
import contextlib
import fcntl
import os
import time
from pathlib import Path

from .core import ProtocolError, Unavailable, save, read


def key_names(opts):
    names=opts.get("key_envs")
    if names is None:
        return [opts.get("key_env","VCBENCH_API_KEY")]
    if not isinstance(names,list) or not names or len(set(names))!=len(names) or not all(isinstance(x,str) and x.isidentifier() for x in names):
        raise ValueError("key_envs must contain distinct environment variable names")
    keys=[os.environ.get(n) for n in names]
    if not all(keys) or len(set(keys))!=len(names):
        raise Unavailable("The configured credentials must all be present and distinct")
    return names


def slot_for(directory,n):
    if n==1:
        return 0
    case=next((p.name for p in [directory,*directory.parents] if len(p.name)==64 and p.parent.name in ("cases","native")),None)
    if case is None:
        raise ValueError("Cannot assign a credential without a stable case UID")
    return int(case[:16],16)%n


def check_stop(directory):
    for p in [directory,*directory.parents]:
        if (p/"run.json").is_file():
            if any((p/name).exists() for name in ("OPERATOR_STOP","STOP")):
                raise ProtocolError("Operator stopped this run before dispatch")
            break


# Embedding applications may supply additional shared locks for each dispatch.
extra_lease_dirs = None


def deployed_lock_dirs(opts):
    paths=set(opts.get("shared_lease_dirs",[]))
    if extra_lease_dirs is not None:
        paths.update(extra_lease_dirs(opts))
    return sorted(paths)


@contextlib.contextmanager
def generation_lease(opts,slot,directory):
    check_stop(directory)
    if not opts.get("key_envs"):
        yield
        return
    root=Path(opts["lease_dir"]).expanduser().resolve()
    root.mkdir(parents=True,mode=0o700,exist_ok=True)
    with contextlib.ExitStack() as stack:
        private=stack.enter_context((root/f"credential-{slot+1}.lock").open("a+b"))
        fcntl.flock(private,fcntl.LOCK_EX)
        # Join the owner's deployed lock domain without changing its files or launching a controller.
        for path in deployed_lock_dirs(opts):
            shared=stack.enter_context((Path(path)/f"credential-{slot+1}.lock").open("rb"))
            fcntl.flock(shared,fcntl.LOCK_EX)
        pause=root/"provider-hold.json"
        if pause.exists():
            raise Unavailable(f"Provider hold active; inspect {pause}")
        state=root/f"credential-{slot+1}.json"
        if state.exists():
            old=read(state)
            if old["status"] not in ("received","local_preflight_failure"):
                raise Unavailable(f"Prior dispatch requires reconciliation: {state}")
            wait=old["ended_at"]+float(opts.get("min_interval",0))-time.time()
            if wait>0:
                time.sleep(wait)
        check_stop(directory)
        before={p.name for p in directory.glob("call-*.request.json") if p.is_file()}
        save(state,{"status":"dispatch_boundary","case":str(directory),"issued_at":time.time()})
        try:
            yield
        except Exception as exc:
            # A complete refusal or unknown delivery requires diagnosis, never key rotation.
            issued={p.name for p in directory.glob("call-*.request.json") if p.is_file()}-before
            if not issued:
                save(state,{"status":"local_preflight_failure","error_type":type(exc).__name__,"case":str(directory),"ended_at":time.time()})
                raise
            save(state,{"status":"review_required","error_type":type(exc).__name__,"case":str(directory),"ended_at":time.time()})
            save(pause,{"slot":slot+1,"error_type":type(exc).__name__,"case":str(directory)})
            raise
        else:
            save(state,{"status":"received","ended_at":time.time(),"case":str(directory)})
