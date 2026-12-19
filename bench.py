"""Inspect VS-Code Bench and materialize only the 710 author-facing media inputs."""
import argparse
import csv
import hashlib
import json
import math
import shutil
import statistics
import tarfile
import urllib.request
import zipfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
TRACKS = {"image": 523, "video": 500, "cv": 350}
MEDIA = {"image": ("image-package.tar.gz", "image/"), "video": ("editing-large.zip", "large/")}
BASE = "https://www.modelscope.cn/datasets/jhZHou06/visual-coding-bench/resolve/master/resources/"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_table(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load(data, track):
    with (data / f"tasks-{track}.jsonl").open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def require(value, message):
    if not value:
        raise ValueError(message)


def verify(data):
    for line in (data / "SHA256SUMS").read_text().splitlines():
        sha, name = line.split("  ", 1)
        require(Path(name).name == name and digest(data / name) == sha, name)
    cat = HERE / "media/vcbench/data/catalog.jsonl"
    with cat.open(encoding="utf-8") as f:
        catalog = {a["module"] + ":" + a["id"]: a for a in map(json.loads, f)}
    total, media, cv, counts = set(), [], {}, Counter()
    for track, n in TRACKS.items():
        rows = load(data, track)
        require(len(rows) == n, track)
        for row in rows:
            uid = row["uid"]
            require(uid not in total and row["track"] == track, uid)
            total.add(uid)
            counts[row["task"], row["source"]] += 1
            require(hashlib.sha256(row["prompt"].encode()).hexdigest() == row["prompt_sha256"], uid)
            if track == "cv":
                cv[uid] = row["inputs"][0]["sha256"]
            else:
                c = catalog[uid]
                require((c["source"], c["prompt_sha256"], c["inputs"]) ==
                        (row["source"], row["catalog_prompt_sha256"], row["inputs"]), uid)
                media.append(uid)
    require(counts == {(r["task"], r["source"]): int(r["n"]) for r in
                       read_table(data / "selection-counts.csv")}, "source counts")
    require(media == json.loads((data / "selection-media.json").read_bytes()), "media selection")
    roster = read_table(data / "selection-cv.csv")
    require(cv == {r["uid"]: r["input_sha256"] for r in roster}, "CV selection")
    require(sum(int(r["shared_349"]) for r in roster) == 349, "CV intersection")
    require(len(json.loads((data / "selection-normal-bank.json").read_bytes())) == 209, "bank")
    print(f"{len(total)} unique tasks. {len(media)} media, {len(cv)} CV, 349 in paper comparison.")


def assets(data, track, cache, out):
    name, prefix = MEDIA[track]
    record = json.loads((data / "selection-resources.json").read_bytes())[name]
    require(record["url"] == BASE + name, "unexpected resource location")
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / name
    if not path.exists():
        tmp = path.with_suffix(".partial")
        with urllib.request.urlopen(record["url"], timeout=120) as stream, tmp.open("wb") as fp:
            shutil.copyfileobj(stream, fp, 1024 * 1024)
        require(digest(tmp) == record["sha256"], f"Checksum failed for {tmp}")
        tmp.replace(path)
    require(digest(path) == record["sha256"], str(path))
    wanted = {prefix + f["path"]: f["sha256"] for a in load(data, track) for f in a["inputs"]}
    require(len(wanted) == (248 if track == "image" else 462), "wrong number of inputs")

    def copy_input(member, stream):
        rel = PurePosixPath(member[len(prefix):])
        require(not rel.is_absolute() and ".." not in rel.parts and "\\" not in member, member)
        dest = (out / track / rel).resolve()
        require(dest.is_relative_to(out.resolve()), member)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            tmp = dest.with_name(dest.name + ".partial")
            with tmp.open("wb") as fp:
                shutil.copyfileobj(stream, fp)
            require(digest(tmp) == wanted[member], member)
            tmp.replace(dest)
        require(digest(dest) == wanted[member], member)
        wanted.pop(member)

    if track == "image":
        with tarfile.open(path, "r|gz") as archive:
            for item in archive:
                if item.name in wanted and item.isfile():
                    with archive.extractfile(item) as fp:
                        copy_input(item.name, fp)
    else:
        with zipfile.ZipFile(path) as archive:
            for member in list(wanted):
                with archive.open(member) as fp:
                    copy_input(member, fp)
    require(not wanted, f"Missing files: {list(wanted)[:3]}")
    print(track, "all author input files verified under", out / track)


def summarize(data, file):
    """Macro-average published or externally computed source-level scores."""
    counts = {(r["task"], r["source"]): int(r["n"]) for r in
              read_table(data / "selection-counts.csv") if "-" in r["task"]}
    groups = defaultdict(dict)
    for r in read_table(file):
        key = r["task"], r["source"]
        value = float(r["score"])
        require(math.isfinite(value) and 0 <= value <= 100, str(key))
        require(key in counts or key[1] == "macro", str(key))
        group = groups[r["model"], key[0]]
        require(key[1] not in group, "duplicate source")
        group[key[1]] = value
    for (model, direction), scores in groups.items():
        expected = scores.pop("macro", None)
        require(set(scores) == {s for d, s in counts if d == direction} and scores, direction)
        avg = statistics.mean(scores.values())
        if expected is not None:
            require(abs(expected - avg) <= 0.01001, f"{model} {direction}: {expected} vs {avg}")
        print(f"{model}\t{direction}\t{avg:.2f}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["check", "inputs", "macro"])
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--cache", type=Path, default=Path("workspace/cache"))
    p.add_argument("--out", type=Path, default=Path("workspace/inputs"))
    p.add_argument("--track", choices=list(MEDIA))
    p.add_argument("--scores", type=Path)
    args = p.parse_args()
    verify(args.data)
    if args.command == "inputs":
        for t in [args.track] if args.track else MEDIA:
            assets(args.data, t, args.cache, args.out)
    if args.command == "macro":
        summarize(args.data, args.scores or args.data / "results-media.csv")
