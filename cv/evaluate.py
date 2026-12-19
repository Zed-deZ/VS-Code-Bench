"""Prepare author inputs, verify them, and evaluate offline CV predictions."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import numpy as np

from datasets.download import ARCHIVES, fetch
from evaluators.upstream import score
from harness.edition import DATA_ROOT, PRIVATE_PARENT, FINAL
from harness.upstream import SPECS, STAGED, task_for
from scripts.prepare_native50 import FinalSubset

HERE = Path(__file__).resolve().parent
NORMAL = DATA_ROOT / "cases/anomaly-support/bottle-train/input"


def prepare(family):
    assets = {
        "denoising": ARCHIVES["bsd68"],
        "stereo": ARCHIVES["middlebury"],
        "segmentation": {"voc-val.parquet": ARCHIVES["voc-mirror"]["voc-val.parquet"]},
        "edge_detection": {"bsds-bids.zip": "https://codeload.github.com/BIDS/BSDS500/zip/refs/heads/master"},
        "anomaly_detection": ARCHIVES["mvtec"],
    }
    for name, url in assets.get(family, {}).items():
        fetch(PRIVATE_PARENT / "archives" / name, url)
    if family == "stereo":
        subprocess.run([sys.executable, "-m", "scripts.fetch_native50_stereo"], cwd=HERE, check=True)
    if family == "optical_flow":
        dest = DATA_ROOT / "downloads/sintel-raw"
        dest.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(HERE / "configs/final350-sintel-zip-members.json", dest / "source-crc.json")
        subprocess.run([sys.executable, "-m", "scripts.fetch_native50_flow", str(dest)], cwd=HERE, check=True)
    FinalSubset().freeze(family)


def verify(family, data):
    arrays = json.loads((data / "selection-cv-arrays.json").read_bytes())
    folder = STAGED / "cases" / task_for(family).id
    for n in range(1, 51):
        stem = f"test-{n:03d}"
        with zipfile.ZipFile(folder / (stem + ".npz")) as z:
            found = {k: sha256(z.read(k)).hexdigest() for k in z.namelist()}
        if found != arrays[f"{family}:{stem}"]:
            raise ValueError(f"Input differs from paper split: {family}:{stem}")
        if not (folder / (stem + ".truth.npz")).is_file():
            raise FileNotFoundError(f"Missing scoring target for {family}:{stem}")
    if family == "anomaly_detection":
        support = json.loads((data / "selection-normal-bank.json").read_bytes())
        observed = {"public_data/" + p.name: sha256(p.read_bytes()).hexdigest()
                    for p in NORMAL.glob("*.png")}
        if len(observed) != 209 or observed != support:
            raise ValueError("Wrong normal reference bank")
    return folder


def export(family, data, folder, out):
    """Export only permitted observations and prompts. Targets stay in the operator tree."""
    with (data / "tasks-cv.jsonl").open(encoding="utf8") as stream:
        for row in map(json.loads, stream):
            if row["task"] != family:
                continue
            name = row["uid"].split(":")[1]
            if name not in {f"test-{i:03d}" for i in range(1, 51)}:
                raise ValueError(name)
            case = out / family / name
            case.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(folder / (name + ".npz"), case / "input.npz")
            (case / "prompt.txt").write_text(row["prompt"], encoding="utf8", newline="\n")
    if family == "anomaly_detection":
        support = out / family / "public_data"
        support.mkdir(parents=True, exist_ok=True)
        for f in NORMAL.glob("*.png"):
            shutil.copyfile(f, support / f.name)


def evaluate(family, data, folder, predictions, subset, partial):
    with (data / "selection-cv.csv").open(encoding="utf8", newline="") as stream:
        roster = [r["uid"].split(":")[1] for r in csv.DictReader(stream)
                  if r["uid"].split(":")[0] == family and
                  (subset == "full" or r["shared_349"] == "1")]
    expected = 49 if subset == "paper" and family == "stereo" else 50
    valid_names = {f"test-{i:03d}" for i in range(1, 51)}
    if len(set(roster)) != expected or len(roster) != expected or not set(roster) <= valid_names:
        raise ValueError("Invalid roster")
    pairs, missing = [], []
    for name in roster:
        f = predictions / family / (name + ".npy")
        if not f.is_file():
            missing.append(name)
            continue
        pred = np.load(f, allow_pickle=False)
        with np.load(folder / (name + ".truth.npz"), allow_pickle=False) as truth:
            pairs.append((pred, dict(truth)))
    if missing and not partial:
        raise ValueError(f"{family}: {len(missing)} missing predictions, first {missing[0]}. "
                         "Use --allow-partial for a coverage-labelled diagnostic.")
    if not pairs:
        raise ValueError(f"No predictions for {family}")
    try:
        metrics = score(task_for(family).family, pairs)
    except ModuleNotFoundError as e:
        if family == "edge_detection":
            raise RuntimeError("Install BSDS with python -m scripts.prepare_upstream_assets") from e
        raise
    return dict(task=family, subset=subset, assigned=len(roster), scored=len(pairs),
                missing=missing, metrics=metrics)


def main():
    if not FINAL or not __debug__:
        raise RuntimeError("Use the final350 edition without python -O")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["prepare", "verify", "export", "score"])
    p.add_argument("--task", choices=sorted(SPECS))
    p.add_argument("--data", type=Path, default=HERE.parent / "data")
    p.add_argument("--out", type=Path, default=HERE.parent / "workspace/cv")
    p.add_argument("--predictions", type=Path, default=HERE.parent / "predictions")
    p.add_argument("--subset", choices=["full", "paper"], default="full")
    p.add_argument("--allow-partial", action="store_true")
    args = p.parse_args()
    for family in [args.task] if args.task else SPECS:
        if args.command == "prepare":
            prepare(family)
        folder = verify(family, args.data)
        if args.command == "export":
            export(family, args.data, folder, args.out)
        if args.command == "score":
            result = evaluate(family, args.data, folder, args.predictions, args.subset, args.allow_partial)
            print(json.dumps(result, allow_nan=False), flush=True)
        else:
            print(f"{family}: 50 verified", flush=True)


if __name__ == "__main__":
    main()
