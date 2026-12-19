"""Freeze ten identifiable upstream cases per family, outside the pilot data tree."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import tempfile
import zipfile

import numpy as np
from PIL import Image

from datasets.download import SINTEL, fetch
from datasets.remote_zip import RemoteZip
from datasets.sources import parquet_rows, pfm
from datasets.split import ordered
from harness.protocol import PRIVATE


SR = "https://raw.githubusercontent.com/jbhuang0604/SelfExSR/8f6dd8c1d20cb7e8792a7177b4f6fd677633f598/data/Urban100/image_SRF_2/"
KAIR = "https://raw.githubusercontent.com/cszn/KAIR/3717b5881cb3fa3c6e05ac715731c7263c99cf0a/main_test_dncnn.py"
TASKS = {
    "denoising": ("BSD68", "denoising-gaussian", "BSD68 test images; KAIR Gaussian sigma 25"),
    "super_resolution": ("Urban100", "super_resolution-bicubic", "SelfExSR published x2 pairs"),
    "edge_detection": ("BSDS500", "edge_detection-natural", "official test"),
    "stereo": ("Middlebury", "stereo-rectified", "Eval3 trainingQ with public disparity"),
    "optical_flow": ("MPI Sintel", "optical_flow-clean", "labeled training clean pass, one pair per sequence"),
    "segmentation": ("PASCAL VOC 2012", "segmentation-box", "official segmentation validation"),
    "anomaly_detection": ("MVTec AD", "anomaly_detection-reference-bank", "bottle test with normal training split"),
}


class BufferedArchive(RemoteZip):
    """Read adjacent ZIP headers and compressed entries with a single HTTP range."""
    def __init__(self, url):
        super().__init__(url)
        self.start, self.buffer = 0, b""

    def read(self, size=-1):
        pos = self.tell()
        size = min(self.size - pos, size) if size >= 0 else self.size - pos
        if size <= 0:
            return b""
        if not (self.start <= pos and pos + size <= self.start + len(self.buffer)):
            self.buffer = super().read(max(size, 2 * 1024 ** 2))
            self.start = pos
        self.seek(pos + size)
        return self.buffer[pos-self.start:pos-self.start+size]


def png_size(blob):
    with Image.open(BytesIO(blob)) as image:
        image.load()
        return image.size


class Subset:
    count = 10

    def __init__(self, private):
        self.private = private
        self.root = private / "upstream-10-v1"
        self.archives = private / "archives"
        self.downloads = self.root / "downloads"
        self.downloads.mkdir(parents=True, exist_ok=True)

    def readout(self, name, url):
        path = self.downloads / name
        fetch(path, url)
        return path.read_bytes()

    def dev(self, family):
        exclusions = Path(__file__).resolve().parents[1] / "configs/upstream-dev-exclusions.json"
        return set(json.loads(exclusions.read_text())[family])

    def commit(self, family, source_id, inputs, truth, **metadata):
        dest = self.root / "cases" / family / source_id
        record = {"source_id": source_id, **metadata}
        for role, files in (("input", inputs), ("truth", truth)):
            folder = dest / role
            folder.mkdir(parents=True, exist_ok=True)
            hashes = {}
            for name, blob in files:
                target = folder / name
                if target.parent != folder:
                    raise ValueError(f"Unexpected member name {name}")
                digest = sha256(blob).hexdigest()
                if target.exists():
                    if sha256(target.read_bytes()).hexdigest() != digest:
                        raise ValueError(f"Previously frozen data changed: {target}")
                else:
                    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
                        tmp.write(blob)
                    os.replace(tmp.name, target)
                hashes[name] = digest
            record[role] = hashes
        return record

    def denoising(self):
        script = self.readout("main_test_dncnn.py", KAIR)
        assert b"np.random.seed(seed=0)" in script and b"img_L += np.random.normal(0, args.noise_level_img/255., img_L.shape)" in script
        with zipfile.ZipFile(self.archives / "bsd68.zip") as z:
            candidates = [n for n in z.namelist() if "/testsets/BSD68/test" in n and n.endswith(".png")]
            assert len(candidates) == 68
            for name in ordered(set(candidates) - self.dev("denoising"))[:self.count]:
                clean = z.read(name)
                with Image.open(BytesIO(clean)) as im:
                    assert im.mode == "L"
                    noisy = np.asarray(im).astype(np.float32)[:, :, None] / 255.0
                noisy += np.random.RandomState(0).normal(0, 25 / 255.0, noisy.shape)
                f = BytesIO()
                np.save(f, noisy[:, :, 0], allow_pickle=False)
                yield self.commit("denoising", Path(name).stem, [("image.npy", f.getvalue())],
                                  [("clean.png", clean)], member=name, input_recipe=KAIR,
                                  recipe_sha256=sha256(script).hexdigest(), sigma=25)

    def super_resolution(self):
        excluded = {Path(n).stem for n in self.dev("super_resolution")}
        ids = ordered({f"img_{i:03d}" for i in range(1, 101)} - excluded)[:self.count]
        def get(case):
            base = case + "_SRF_2_"
            lo, hi = [self.readout("urban-" + base + t + ".png", SR + base + t + ".png") for t in ("LR", "HR")]
            assert tuple(2*v for v in png_size(lo)) == png_size(hi)
            return self.commit("super_resolution", case, [("lr.png", lo)], [("hr.png", hi)], url=SR + base + "LR.png")
        with ThreadPoolExecutor(max_workers=4) as pool:
            yield from pool.map(get, ids)

    def edge_detection(self):
        from scipy.io import loadmat
        with zipfile.ZipFile(self.archives / "bsds-bids.zip") as z:
            names = [n for n in z.namelist() if "/images/test/" in n and n.endswith(".jpg")]
            assert len(names) == 200
            for name in ordered(names)[:self.count]:
                gt = name.replace("/images/", "/groundTruth/")[:-4] + ".mat"
                image, mat = z.read(name), z.read(gt)
                w, h = png_size(image)
                truths = np.atleast_1d(loadmat(BytesIO(mat), simplify_cells=True)["groundTruth"])
                assert all(a["Boundaries"].shape == (h, w) for a in truths)
                yield self.commit("edge_detection", Path(name).stem, [("image.jpg", image)],
                                  [("annotators.mat", mat)], member=name, annotators=len(truths))

    def stereo(self):
        with zipfile.ZipFile(self.archives / "middel-data.zip") as images, zipfile.ZipFile(self.archives / "middel-gt.zip") as labels:
            names = {n for n in labels.namelist() if "/trainingQ/" in n and n.endswith("/disp0GT.pfm")}
            related = {"MotorcycleE":"Motorcycle", "PianoL":"Piano", "PlaytableP":"Playtable"}
            selected = {}
            for name in ordered(names - self.dev("stereo")):
                scene = PurePosixPath(name).parent.name
                selected.setdefault(related.get(scene,scene),name)
            for name in list(selected.values())[:10]:
                base = PurePosixPath(name).parent
                inputs = [(n, images.read(str(base/n))) for n in ("im0.png", "im1.png", "calib.txt")]
                disparity = labels.read(name)
                assert png_size(inputs[0][1]) == png_size(inputs[1][1]) == pfm(disparity).shape[::-1]
                masks = [(PurePosixPath(n).name, labels.read(n)) for n in labels.namelist()
                         if n.startswith(str(base)+"/") and "mask" in PurePosixPath(n).name.lower() and n.endswith(".png")]
                yield self.commit("stereo", base.name, inputs, [("disp0GT.pfm", disparity), *masks], member=name)

    def optical_flow(self):
        from datasets.sources import flo
        with zipfile.ZipFile(BufferedArchive(SINTEL+"MPI-Sintel-training_images.zip")) as images, zipfile.ZipFile(BufferedArchive(SINTEL+"MPI-Sintel-training_extras.zip")) as labels:
            first = {PurePosixPath(n).parent.name: n for n in images.namelist() if "training/clean/" in n and n.endswith("/frame_0001.png")}
            for sequence in ordered(first.keys() - self.dev("optical_flow"))[:10]:
                a = first[sequence]
                def read(z, n):
                    local = self.private / "raw/sintel" / n[n.index("training/"):]
                    if local.exists():
                        from zlib import crc32
                        blob = local.read_bytes()
                        if crc32(blob) == z.getinfo(n).CRC:
                            return blob
                    return z.read(n)
                lo = read(images,a)
                hi = read(images,a.replace("0001.png","0002.png"))
                flow = read(labels,a.replace("/clean/","/flow/")[:-4]+".flo")
                invalid = read(labels,a.replace("/clean/","/invalid/"))
                assert png_size(lo) == png_size(hi) == png_size(invalid) == flo(flow).shape[:2][::-1]
                yield self.commit("optical_flow",sequence,[("first.png",lo),("second.png",hi)],
                                  [("flow.flo",flow),("invalid.png",invalid)],member=a)

    def segmentation(self):
        rows = list(parquet_rows(self.archives / "voc-val.parquet"))
        assert len(rows) == 1449
        for row in ordered(rows,key=lambda r:r["image"]["path"])[:self.count]:
            name = row["image"]["path"]
            image, mask = row["image"]["bytes"], row["annotation"]["bytes"]
            assert png_size(image) == png_size(mask)
            yield self.commit("segmentation",Path(name).stem,[("image.jpg",image)],[("classes.png",mask)],
                              image_id=name, subset="VOC2012 val", classes=21, void=255)

    def anomaly_detection(self):
        training = list(parquet_rows(self.archives / "mvtec-train.parquet"))
        assert len(training)==209 and all(r["object"]=="bottle" and r["defect"]=="good" for r in training)
        self.commit("anomaly-support","bottle-train",[(r["image_path"]["path"],r["image_path"]["bytes"]) for r in training],[])
        dev = self.dev("anomaly_detection")
        groups = defaultdict(list)
        for i,r in enumerate(parquet_rows(self.archives / "mvtec-test.parquet")):
            if str(i) not in dev:
                groups[r["defect"]].append(r)
        groups = {k:ordered(v,key=lambda r:r["image_path"]["path"]) for k,v in groups.items()}
        defects = [groups[k][i] for i in range(5) for k in sorted(groups) if k!="good" and len(groups[k])>i][:5]
        for r in groups["good"][:5]+defects:
            name = r["image_path"]["path"]
            image = r["image_path"]["bytes"]
            mask = (r["mask_path"] or {}).get("bytes")
            assert bool(mask) == bool(r["label"])
            if mask: assert png_size(mask)==png_size(image)
            yield self.commit("anomaly_detection",r["defect"]+"-"+Path(name).stem,[("image.png",image)],
                              [("defect.png",mask)] if mask else [],member="bottle/test/"+r["defect"]+"/"+name,
                              defective=bool(mask), support="anomaly-support/bottle-train/input")

    def freeze(self, family):
        rows=list(getattr(self, family)())
        assert len(rows) == len({r["source_id"] for r in rows}) == 10, family
        for i,row in enumerate(rows,1):
            row["case"]=f"{family}-{i:02d}"
        out=self.root/(family+".json")
        data=json.dumps({"family":family,"dataset":TASKS[family][0],"split":TASKS[family][2],"cases":rows},indent=2)
        if out.exists() and out.read_text()!=data:
            raise ValueError(f"Refusing to replace frozen roster {out}")
        if not out.exists():
            with tempfile.NamedTemporaryFile(mode="w",dir=out.parent,delete=False) as tmp:
                tmp.write(data)
            os.replace(tmp.name,out)
        print(f"{family}: {len(rows)} original cases",flush=True)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private",type=Path,default=PRIVATE)
    parser.add_argument("families",nargs="*")
    args=parser.parse_args(argv)
    families=args.families or list(TASKS)
    if any(f not in TASKS for f in families):parser.error("Unknown family")
    os.umask(0o077)
    subset=Subset(args.private)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(subset.freeze,families))


if __name__ == "__main__":
    main()
