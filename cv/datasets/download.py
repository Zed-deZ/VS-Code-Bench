"""Download public source files into the operator's private directory."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile
import zipfile

from datasets.remote_zip import RemoteZip
from datasets.split import ordered
from harness.protocol import PRIVATE

HF = "https://huggingface.co/datasets/"
MIDDLE = "https://vision.middlebury.edu/stereo/submit3/zip/"
SINTEL = "https://files.is.tue.mpg.de/sintel/"
FSC = HF + "isentropic/FSC147/resolve/3e420cb6537e803dd6d4516623ce82a79c0317b8/"
HP = HF + "JimmyFu/hpatches_sequences/resolve/b4ff0c05373fedd32ccd8a259c26a5a07b8b78bb/data/"
MVTEC = HF + "TheoM55/mvtec_all_objects_split/resolve/main/data/bottle."

ARCHIVES = {
    "bsd68": {"bsd68.zip": "https://codeload.github.com/cszn/FFDNet/zip/refs/heads/master"},
    "urban100": {"urban100.tar.gz": HF + "eugenesiow/Urban100/resolve/fb0d8a4c6b2471d32bd133de40bb8bb10dde69b9/data/Urban100_HR.tar.gz"},
    "hpatches": {
        "hp0.parquet": HP + "eval-00000-of-00002.parquet",
        "hp1.parquet": HP + "eval-00001-of-00002.parquet",
    },
    "middlebury": {"middel-data.zip": MIDDLE + "MiddEval3-data-Q.zip", "middel-gt.zip": MIDDLE + "MiddEval3-GT0-Q.zip"},
    "bsds500": {"bsds500.tgz": "https://www2.eecs.berkeley.edu/Research/Projects/CS/vision/grouping/BSR/BSR_bsds500.tgz"},
    "voc": {"voc2012.tar": "https://thor.robots.ox.ac.uk/pascal/VOC/voc2012/VOCtrainval_11-May-2012.tar"},
    "mvtec": {"mvtec-train.parquet": MVTEC + "train-00000-of-00001.parquet", "mvtec-test.parquet": MVTEC + "test-00000-of-00001.parquet"},
}
VOC = HF + "TNILab/pascal_voc_seg_train_val/resolve/77b472839a7e0e971fcb1bbd9b2e29249c0574a1/data/"
ARCHIVES["voc-mirror"] = {"voc-dev.parquet": VOC + "train-00000-of-00001.parquet",
                          "voc-val.parquet": VOC + "validation-00000-of-00001.parquet"}
SOURCES = (*ARCHIVES, "sintel", "davis", "fsc147", "bsds-mirror")

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else _digest(stream)

def _digest(stream):
    state = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        state.update(chunk)
    return state.hexdigest()

def fetch(path, url):
    if path.is_file():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False) as tmp:
        staging = Path(tmp.name)
    try:
        subprocess.run([
            "curl", "-fLsS", "--retry", "2", "--retry-max-time", "90",
            "--connect-timeout", "12", "--max-time", "480", "-o", str(staging), url,
        ], check=True)
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)

def remote_members(archive, url, groups, selection):
    for member in archive.namelist():
        parsed = re.search(selection, member)
        if parsed:
            groups.setdefault(parsed["group"], []).append((url, member, parsed["path"]))

def zip_subset(root, name):
    groups = {}
    if name == "sintel":
        images = SINTEL + "MPI-Sintel-training_images.zip"
        extras = SINTEL + "MPI-Sintel-training_extras.zip"
        with zipfile.ZipFile(RemoteZip(images)) as z:
            remote_members(z, images, groups, r"(?:^|/)(?P<path>training/(?:clean|final)/(?P<group>[^/]+)/frame_000[12]\.png)$")
        with zipfile.ZipFile(RemoteZip(extras)) as z:
            remote_members(z, extras, groups, r"(?:^|/)(?P<path>training/(?:flow|invalid|occlusions)/(?P<group>[^/]+)/frame_0001\.(?:flo|png))$")
        sequence_ids = ordered([key for key, entries in groups.items() if len(entries) >= 6])[:10]
    else:
        url = "https://graphics.ethz.ch/Downloads/Data/Davis/DAVIS-data.zip"
        with zipfile.ZipFile(RemoteZip(url)) as z:
            remote_members(z, url, groups, r"(?:^|/)(?P<path>(?:JPEGImages|Annotations)/480p/(?P<group>[^/]+)/0000[0-7]\.(?:jpg|png))$")
        sequence_ids = ordered([key for key, entries in groups.items() if len(entries) == 16])[:10]
    if len(sequence_ids) < 8:
        raise ValueError(f"Only {len(sequence_ids)} complete sequences discovered for {name}")
    destination = root / "raw" / name
    def copy_group(group):
        archives = {}
        try:
            for url, member, relative in groups[group]:
                dest = destination / relative
                if dest.is_file():
                    continue
                if url not in archives:
                    archives[url] = zipfile.ZipFile(RemoteZip(url))
                dest.parent.mkdir(parents=True, exist_ok=True)
                payload = archives[url].read(member)
                with NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
                    tmp.write(payload)
                Path(tmp.name).replace(dest)
        finally:
            for archive in archives.values():
                archive.close()
    with ThreadPoolExecutor(max_workers=6) as pool:
        for group, _ in zip(sequence_ids, pool.map(copy_group, sequence_ids)):
            print(f"{name}: extracted {group}", flush=True)
    return sorted({url for group in sequence_ids for url, _, _ in groups[group]})

def fsc(root):
    target = root / "raw" / "fsc147"
    for filename in ("annotation_FSC147_384.json", "Train_Test_Val_FSC_147.json"):
        fetch(target / filename, FSC + filename)
    splits = json.loads((target / "Train_Test_Val_FSC_147.json").read_text())
    files = ordered(splits["val"])[:3] + ordered(splits["test"])[:9]
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda name: fetch(target / "images_384_VarV2" / name,
                                         FSC + "images_384_VarV2/" + name), files))
    return [FSC]

def download(root, source):
    if source in ARCHIVES:
        for name, url in ARCHIVES[source].items():
            path = root / "archives" / name
            fetch(path, url)
            print(f"{digest(path)}  {name}", flush=True)
        return list(ARCHIVES[source].values())
    if source == "bsds-mirror":
        url = "https://codeload.github.com/BIDS/BSDS500/zip/refs/heads/master"
        fetch(root/"archives"/"bsds-bids.zip", url)
        return [url]
    return fsc(root) if source == "fsc147" else zip_subset(root, source)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="+", choices=SOURCES)
    parser.add_argument("--private", type=Path, default=PRIVATE)
    args = parser.parse_args()
    os.umask(0o077)
    args.private.mkdir(mode=0o700, parents=True, exist_ok=True)
    failed = False
    for source in args.sources:
        report = args.private / f"download-{source}.json"
        try:
            urls = download(args.private, source)
            record = {"source": source, "status": "ok", "urls": urls}
        except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
            failed = True
            record = {"source": source, "status": "failed", "error": str(exc)}
        report.write_text(json.dumps(record, indent=2) + "\n")
        print(json.dumps(record), flush=True)
    return int(failed)

if __name__ == "__main__":
    raise SystemExit(main())
