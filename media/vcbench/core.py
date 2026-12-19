import hashlib
import json
import os
import re
import tempfile
try:
    import tomllib
except ImportError:  # Python 3.10
    import tomli as tomllib
from pathlib import Path

from . import VERSION

DATA = Path(__file__).parent / "data"
MODULES = ("image", "video-generation", "video-editing")


class Unavailable(RuntimeError):
    """Missing deployment prerequisite."""


class ProtocolError(ValueError):
    """A candidate, client or frozen input violated the selected contract."""


class DeliveryUnknown(RuntimeError):
    """Dispatch occurred; there is no complete reply."""


def digest(path):
    with Path(path).open("rb") as stream:
        hasher = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
        return hasher.hexdigest()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
    os.replace(stream.name, path)


def read(path):
    return json.loads(Path(path).read_bytes())


def jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def safe_name(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}", value):
        raise ValueError("Invalid run ID")
    return value


def inside(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(root):
        raise ValueError(f"Outside mounted package: {relative}")
    return path


def config(path):
    path = Path(path).resolve()
    cfg = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not path.is_file() and path.name != "model.toml":
        raise FileNotFoundError(path)
    for client in ("api", "codex", "claude", "judge"):
        opts = cfg.get(client, {})
        if opts.get("model_env"):
            opts["model"] = os.environ.get(opts["model_env"], "")
    cfg["_base"] = path.parent
    cfg["output"] = str((path.parent / cfg.get("output", "runs")).resolve())
    return cfg


def mounted(cfg, module):
    value = cfg.get("packages", {}).get(module)
    if not value:
        raise Unavailable(f"Set [packages].{module} to the installed benchmark resources")
    path = (cfg["_base"] / value).resolve()
    if not path.is_dir():
        raise Unavailable(f"Package missing: {path}")
    return path


def catalog(suite="full", module=None, split=None, uid=None, limit=None):
    if suite not in ("reference", "full", "sample"):
        raise ValueError("Unknown suite")
    if split and not module:
        raise ValueError("--split requires --module")
    if limit is not None and limit < 1:
        raise ValueError("--limit must be positive")
    rows = jsonl(DATA / ("sample.jsonl" if suite == "sample" else "catalog.jsonl"))
    if len({(r["module"], r["id"]) for r in rows}) != len(rows):
        raise ValueError("Duplicate UID")
    selected = []
    for r in rows:
        if module and module != r["module"] or split and split not in r["splits"]:
            continue
        if suite == "reference" and r["module"] != "image" and "small" not in r["splits"]:
            continue
        identifier = r["module"] + ":" + r["id"]
        if uid and uid not in (identifier, r["id"]):
            continue
        selected.append(dict(r, uid=identifier))
    if not selected:
        raise ValueError("No matching task")
    return selected[:limit]


def answer_mode(value):
    """Normalize the current mode name; accept the legacy spelling on input only."""
    return "tool-assisted" if value == "native" else value


def tool_assisted(value):
    return answer_mode(value) == "tool-assisted"
