"""Adapt frozen upstream files to the isolated per-image interface without resampling."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import os

import numpy as np
from PIL import Image
from scipy.io import loadmat
from scipy.sparse import issparse

from datasets.sources import flo, pfm, voc_palette
from harness.protocol import PRIVATE, Task
from scripts.prepare_upstream_subset import TASKS

from harness.edition import CASE_COUNT, DATA_ROOT, FINAL

ROOT = DATA_ROOT
STAGED = ROOT / "agent-data"
VOC_CLASSES = "0 background, 1 aeroplane, 2 bicycle, 3 bird, 4 boat, 5 bottle, 6 bus, 7 car, 8 cat, 9 chair, 10 cow, 11 diningtable, 12 dog, 13 horse, 14 motorbike, 15 person, 16 pottedplant, 17 sheep, 18 sofa, 19 train, 20 tvmonitor"
SPECS = {
    "denoising": ("Remove zero-mean Gaussian noise of standard deviation 25/255 from the provided BSD68 observation.", {"image":"float32 grayscale, normalized clean signal scale 0..1; observation can extend outside it"}, "Return the restored grayscale image as uint8 in 0..255."),
    "super_resolution": ("Upscale the original SelfExSR Urban100 low-resolution RGB observation by a factor of two.", {"image":"uint8 RGB low-resolution image","size":"requested height and width"}, "Return the restored RGB image as uint8 in 0..255."),
    "edge_detection": ("Detect natural region boundaries as marked by human observers in BSDS500.", {"image":"uint8 RGB photograph"}, "Return a thin float boundary-confidence map in [0,1] at native resolution."),
    "stereo": ("Estimate disparity on the left grid of the Middlebury rectified stereo pair.", {"left":"left RGB image","right":"right RGB image","ndisp":"disparity search range from the supplied calibration","calibration":"UTF-8 bytes of the original calibration file"}, "Return horizontal float disparity in pixels, left x minus right x."),
    "optical_flow": ("Estimate dense forward flow from the first frame to the next in the Sintel clean rendering.", {"first":"first RGB frame","second":"second RGB frame"}, "Return float forward flow (dx,dy) in pixels, shape (H,W,2)."),
    "segmentation": ("Assign a PASCAL VOC 2012 semantic class to every pixel. Class IDs: "+VOC_CLASSES+".", {"image":"original RGB photograph"}, "Return a single H by W integer label map with IDs 0..20."),
    "anomaly_detection": ("Localize possible defects in an MVTec AD bottle test image. The 209 original defect-free bottle training images are available as PNGs under /work/public_data/. Use the same score scale across images.", {"image":"native RGB test image of a bottle"}, "Return an H by W float anomaly score map in [0,1], higher means more anomalous. Its maximum is the image-level score."),
}

def task_for(family):
    description, inputs, answer=SPECS[family]
    name="upstream-"+family
    limits={"cpu_cores":2,"gpu_count":0,"cpu_seconds":15,"wall_seconds":20,
            "memory_mib":4096,"max_file_mib":128,"workspace_mib":384,"max_cases":CASE_COUNT}
    return Task(STAGED/"tasks"/name,{"id":name,"family":"semantic_segmentation" if family=="segmentation" else family,
                "dataset":TASKS[family][0],"description":description,"limits":limits,
                "protocol":{"input":inputs,"output":answer}})

def image(path, mode=None):
    with Image.open(path) as im:
        return np.array(im.convert(mode) if mode else im)

def arrays(family, folder, record):
    i,t=folder/"input",folder/"truth"
    if family=="denoising":
        return {"image":np.load(i/"image.npy")},{"y":image(t/"clean.png","L")}
    if family=="super_resolution":
        lo=image(i/"lr.png","RGB")
        return {"image":lo,"size":np.array(lo.shape[:2], dtype=np.int64)*2},{"y":image(t/"hr.png","RGB")}
    if family=="edge_detection":
        a=np.atleast_1d(loadmat(t/"annotators.mat",simplify_cells=True)["groundTruth"])
        masks=[v["Boundaries"].toarray() if issparse(v["Boundaries"]) else v["Boundaries"] for v in a]
        return {"image":image(i/"image.jpg","RGB")},{"y":np.stack(masks).astype(bool)}
    if family=="stereo":
        calib=(i/"calib.txt").read_bytes()
        lines=dict(l.split("=",1) for l in calib.decode().splitlines() if "=" in l)
        y=pfm((t/"disp0GT.pfm").read_bytes())
        return {"left":image(i/"im0.png","RGB"),"right":image(i/"im1.png","RGB"),"ndisp":np.array(int(lines["ndisp"]), dtype=np.int64),"calibration":np.frombuffer(calib,np.uint8)},{"y":y,"valid":np.isfinite(y)&(y>=0),"nonoccluded":image(t/"mask0nocc.png","L")==255}
    if family=="optical_flow":
        return {"first":image(i/"first.png","RGB"),"second":image(i/"second.png","RGB")},{"y":flo((t/"flow.flo").read_bytes()),"valid":image(t/"invalid.png","L")==0}
    if family=="segmentation":
        label=image(t/"classes.png")
        if label.ndim==3:label=voc_palette(label)
        assert np.isin(label,[*range(21),255]).all()
        return {"image":image(i/"image.jpg","RGB")},{"y":label,"valid":label!=255}
    if family=="anomaly_detection":
        x=image(i/"image.png","RGB")
        y=image(t/"defect.png","L")>0 if record["defective"] else np.zeros(x.shape[:2],bool)
        assert bool(y.any())==record["defective"]
        return {"image":x},{"y":y}
    masks=np.stack([image(f)>0 for f in sorted(t.glob("*.png"))])
    raise KeyError(f"Unsupported upstream family: {family}")

def stage(family):
    task=task_for(family)
    metadata=json.loads((ROOT/(family+".json")).read_text())
    rows=metadata["cases"]
    assert len(rows)==len({r["source_id"] for r in rows})==CASE_COUNT
    folder=STAGED/"cases"/task.id
    fingerprint=sha256(json.dumps(metadata,sort_keys=True).encode()).hexdigest()
    if family=="anomaly_detection":
        normal=ROOT/"cases/anomaly-support/bottle-train/input"
        files=sorted(normal.glob("*.png"));assert len(files)==209
        h=sha256(fingerprint.encode())
        for f in files:h.update(f.name.encode());h.update(sha256(f.read_bytes()).digest())
        fingerprint=h.hexdigest()
    if (folder/"manifest.json").is_file():
        assert json.loads((folder/"manifest.json").read_text())["fingerprint"]==fingerprint
        return
    folder.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        packed=Path(tmp)/"cases";packed.mkdir()
        members=[]
        for j,r in enumerate(rows,1):
            source=ROOT/"cases"/family/r["source_id"]
            for role in ("input","truth"):
                for n,h in r[role].items():
                    if sha256((source/role/n).read_bytes()).hexdigest()!=h:raise ValueError(f"Damaged source {family}/{r['case']}/{n}")
            data,truth=arrays(family,source,r)
            assert set(data)==set(task.meta["protocol"]["input"])
            name=f"test-{j:03d}"
            np.savez_compressed(packed/(name+".npz"),**data)
            np.savez_compressed(packed/(name+".truth.npz"),**truth)
            members.append({"case":name,"source_id":r["source_id"]})
        (packed/"manifest.json").write_text(json.dumps({"test_cases":CASE_COUNT,"mode":"upstream_subset","members":members,"fingerprint":fingerprint},indent=2))
        os.rename(packed,folder)
