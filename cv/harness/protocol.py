import os
from dataclasses import dataclass
from pathlib import Path
import json
import re
import sys

from datasets.catalog import STANDARD_VARIANTS, definitions

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = Path(os.environ.get("CVBENCH_HOME", ROOT.with_name(".cv_coding_bench_private"))).resolve()
RESULTS = ROOT / "results"

@dataclass(frozen=True)
class Task:
    directory: Path
    meta: dict

    @property
    def id(self):
        return self.meta["id"]

    @property
    def family(self):
        return self.meta["family"]

    @property
    def public(self):
        return self.directory / "public_data"

    def prompt(self):
        return (self.directory / "prompt.md").read_text(encoding="utf-8")

def task_ids():
    return sorted(task["id"] for task in definitions())

def load_task(task_id):
    if not re.fullmatch(r"[a-z_]+-[a-z0-9-]+", task_id):
        raise ValueError(f"Invalid task ID: {task_id}")
    family, variant = task_id.split("-", 1)
    if STANDARD_VARIANTS.get(family) != variant:
        raise ValueError(f"Task outside the standard-input experiment: {task_id}")
    directory = ROOT / "tasks" / family / task_id
    meta = json.loads((directory / "task.json").read_text(encoding="utf-8"))
    if meta["id"] != task_id or meta["family"] != family or meta["schema"] != 1:
        raise ValueError(f"Inconsistent task definition: {task_id}")
    return Task(directory, meta)

def array_cli(solve):
    import numpy as np
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python solution.py INPUT.npz OUTPUT.npy")
    with np.load(sys.argv[1], allow_pickle=False) as data:
        result = solve({key: data[key] for key in data.files})
    np.save(sys.argv[2], result, allow_pickle=False)
