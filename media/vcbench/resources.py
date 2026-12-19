"""Bind author-visible data to the original distribution; validate inputs before dispatch."""
import hashlib
import json
import os
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from .core import DATA, Unavailable, ProtocolError, inside, digest, jsonl, mounted, read

ARCHIVE = "https://huggingface.co/datasets/asd1wq/video-edit/resolve/7366544d51fe9931560cf35c400f4d7039d379d7/video-edit.zip"
ARCHIVE_SHA = "4477be2fc81ac37e7a12056a8c1cb83a9e76c2b1121f2471a806dc469619824d"


def fetch(dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / "video-edit.zip"
    if target.exists():
        if digest(target) != ARCHIVE_SHA:
            raise ProtocolError("Existing archive hash mismatch")
        return target
    with tempfile.NamedTemporaryFile(dir=dest, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with urllib.request.urlopen(ARCHIVE, timeout=150) as src, path.open("wb") as out:
            shutil.copyfileobj(src, out)
        if path.stat().st_size != 21518668611 or digest(path) != ARCHIVE_SHA:
            raise ProtocolError("Downloaded archive length or SHA-256 mismatch")
        os.replace(path, target)
    finally:
        path.unlink(missing_ok=True)
    return target


def check_input(path, item):
    if not path.is_file():
        raise Unavailable(f"Missing public input {item['path']}")
    if digest(path) != item["sha256"]:
        raise ProtocolError(f"Changed public input {item['path']}")
    return dict(role=item["role"], path=str(path), sha256=item["sha256"])


def image_package(cfg):
    return mounted(cfg, "image") / "_project_hub/vscode-bench"


def image_row(cfg, row):
    path = image_package(cfg) / "manifests/cap60_20261008" / (row["source"] + ".jsonl")
    return next(t for t in jsonl(path) if t["case_id"] == row["id"])


def bind(cfg, row, cache):
    if row["source"] == "sample-pixels":
        return dict(instruction=row["prompt"], assets=[])
    module = row["module"]
    root = mounted(cfg, module)
    assets = []
    if module == "image":
        t = image_row(cfg, row)
        instruction = t["prompt"]
        bound = json.dumps([instruction, t.get("turns", [])], ensure_ascii=False)
        assets = [check_input(inside(root, a["path"]), a) for a in row["inputs"]]
    elif module == "video-generation":
        t = next(t for t in jsonl(root / "data/splits" / row["splits"][0] / "tasks.jsonl") if t["task_id"] == row["id"])
        instruction = bound = t["prompt"]
    else:
        split = next((s for s in row["splits"] if (root / s / "manifest.jsonl").is_file()), None)
        if split:
            prefix = root / split
            t = read(inside(prefix, f"samples/{row['id']}/task.json"))
            assets = [check_input(inside(prefix, a["path"]), a) for a in row["inputs"]]
        else:
            split = next((s for s in row["splits"] if (root / (s + ".zip")).is_file()), None)
            if split is None:
                raise Unavailable(f"No editing split containing {row['id']}")
            with zipfile.ZipFile(root / (split + ".zip")) as z:
                t = json.loads(z.read(f"{split}/samples/{row['id']}/task.json"))
                for a in row["inputs"]:
                    target = inside(cache, a["path"])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not target.exists():
                        with z.open(split + "/" + a["path"]) as src, target.open("wb") as out:
                            shutil.copyfileobj(src, out)
                    assets.append(check_input(target, a))
        instruction = bound = t["instruction"]
    if hashlib.sha256(bound.encode()).hexdigest() != row["prompt_sha256"]:
        raise ProtocolError(f"Changed public instruction for {row['uid']}")
    return dict(instruction=instruction, assets=assets, **({"operations":t.get("operation_keys",[])} if module=="video-editing" else {}))


def versions(cfg, modules):
    result = {}
    for module in sorted(modules):
        root = mounted(cfg, module)
        for name,expected in read(DATA/"upstream.lock.json")[module].items():
            file = inside(root,name)
            if not file.is_file() or digest(file)!=expected:
                raise Unavailable(f"Original {module} package revision mismatch: {name}")
        if module == "image":
            hub = image_package(cfg)
            files = list((hub / "private_code").glob("*.py")) + list((hub / "configs").rglob("*.md")) + [hub / "configs/project.json"]
        elif module == "video-generation":
            files = list((root / "generation").glob("*.py")) + list((root / "prompt").rglob("*.md")) + list((root / "config").rglob("*.json"))
        else:
            files = list((root / "prompt").rglob("*.md")) + list((root / "prompt").glob("*.json"))
        if not files:
            raise Unavailable(f"Incomplete {module} package")
        result[module] = {str(p.relative_to(root)): digest(p) for p in sorted(files)}
    return result
