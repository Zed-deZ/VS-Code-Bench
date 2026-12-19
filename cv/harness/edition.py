"""Select the frozen native-input study. The paper edition is the default."""
import os
from pathlib import Path

EDITION = os.environ.get("CVBENCH_EDITION", "final350")
if EDITION not in {"native70", "final350"}:
    raise ValueError(f"Unknown native benchmark edition: {EDITION}")
FINAL = EDITION == "final350"
CASE_COUNT = 50 if FINAL else 10
PRIVATE_PARENT = Path(os.environ.get("CVBENCH_HOME", Path(__file__).resolve().parents[1].with_name(".cv_coding_bench_private"))).resolve()
DATA_ROOT = PRIVATE_PARENT / ("native50-v1" if FINAL else "upstream-10-v1")
