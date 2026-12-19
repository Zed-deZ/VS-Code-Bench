"""Read source datasets and preserve their source-level split boundaries."""
from collections import defaultdict
from io import BytesIO
import json
import re
import tarfile
import zipfile

import cv2
import numpy as np
from PIL import Image
from scipy.io import loadmat

from datasets.split import ordered
from datasets.variants import gray, resize

def decode(blob, mode="RGB"):
    with Image.open(BytesIO(blob)) as image:
        return np.asarray(image.convert(mode) if mode else image).copy()

def picture(path, mode="RGB"):
    return decode(path.read_bytes(),mode)

def capped(image, max_dim, mode=cv2.INTER_AREA):
    h,w = image.shape[:2]
    factor = min(1, max_dim/max(h,w))
    return resize(image,(max(8,round(h*factor)),max(8,round(w*factor))),mode), factor

def assign(items, count=10, key=str):
    for index, item in enumerate(ordered(items,key=key)[:count]):
        yield item, "dev" if index < 2 else "test"

def bsd68(root):
    with zipfile.ZipFile(root/"archives"/"bsd68.zip") as z:
        names = [n for n in z.namelist() if re.search(r"/testsets/BSD68/test\d+\.png$", n)]
        for name,split in assign(names):
            yield name,split,{"image": decode(z.read(name),"L")}

def urban100(root):
    with tarfile.open(root/"archives"/"urban100.tar.gz") as t:
        members = {m.name: m for m in t.getmembers() if m.isfile() and re.search(r"/img_\d+\.png$", m.name)}
        for name,split in assign(members):
            yield name,split,{"image": capped(decode(t.extractfile(members[name]).read()),448)[0]}

def pfm(blob):
    stream = BytesIO(blob)
    kind = stream.readline().strip()
    width,height = map(int,stream.readline().split())
    scale = float(stream.readline())
    channels = 1 if kind == b"Pf" else 3
    data = np.frombuffer(stream.read(), dtype="<f4" if scale<0 else ">f4")
    shape = (height,width) if channels == 1 else (height,width,channels)
    return np.flipud(data.reshape(shape)).astype(np.float32)

def middlebury(root):
    folder = root/"archives"
    with zipfile.ZipFile(folder/"middel-data.zip") as images, zipfile.ZipFile(folder/"middel-gt.zip") as labels:
        names = [n for n in labels.namelist() if "/trainingQ/" in n and n.endswith("/disp0GT.pfm")]
        if len(names) < 8:
            raise ValueError(f"Middlebury archive contains only {len(names)} trainingQ disparity maps")
        for name,split in assign(names):
            pre = name.rsplit("/",1)[0]
            left,right = [decode(images.read(f"{pre}/im{i}.png")) for i in (0,1)]
            y = pfm(labels.read(name))
            calib = images.read(f"{pre}/calib.txt").decode()
            ndisp = int(re.search(r"^ndisp\s*=\s*(\d+)",calib,re.M)[1])
            valid = np.isfinite(y) & (y >= 0)
            yield name,split,{"left":left,"right":right,"y":y,"ndisp":ndisp,"valid":valid}

def bsds_samples(file_names, read):
    for split, official, limit in (("dev","train",2),("test","test",8)):
        names = [n for n in file_names if re.search(rf"/images/{official}/\d+\.jpg$",n)]
        for image_path in ordered(names)[:limit]:
            annotation = image_path.replace("/images/","/groundTruth/")[:-4]+".mat"
            image, _ = capped(decode(read(image_path)),224)
            region_data = loadmat(BytesIO(read(annotation)),simplify_cells=True)["groundTruth"]
            masks = []
            for record in np.atleast_1d(region_data):
                labels = np.asarray(record["Segmentation"],dtype=np.uint16)
                small = resize(labels,image.shape[:2],cv2.INTER_NEAREST)
                boundaries = np.zeros(small.shape,bool)
                boundaries[:, :-1] |= small[:,:-1] != small[:,1:]
                boundaries[:-1, :] |= small[:-1,:] != small[1:,:]
                masks.append(boundaries)
            yield image_path, split, {"image":image,"y":np.stack(masks)}

def bsds500(root):
    folder = root/"archives"
    mirror = next((folder/name for name in ("bsds-subset.zip","bsds-bids.zip") if (folder/name).is_file()),None)
    if mirror is not None:
        with zipfile.ZipFile(mirror) as archive:
            yield from bsds_samples(archive.namelist(),archive.read)
    else:
        with tarfile.open(folder/"bsds500.tgz") as archive:
            members = {m.name:m for m in archive.getmembers() if m.isfile()}
            yield from bsds_samples(members,lambda name: archive.extractfile(members[name]).read())

def hpatches_record(image1, image2, image3, matrix, kind):
    def shrink(image):
        h,w = image.shape[:2]
        small, _ = capped(image,720)
        sx,sy = small.shape[1]/w, small.shape[0]/h
        return small,np.array([[sx,0,(sx-1)/2],[0,sy,(sy-1)/2],[0,0,1]],float)
    source, s = shrink(image1)
    bridge, _ = shrink(image2)
    target, t = shrink(image3)
    return {"source":source,"bridge":bridge,"target":target,"h":t @ matrix @ np.linalg.inv(s),"kind":kind}

def hpatches(root):
    raw = root/"raw"/"hpatches"
    records = defaultdict(list)
    if raw.is_dir():
        for sequence in raw.iterdir():
            if sequence.is_dir() and re.match(r"^[iv]_", sequence.name):
                kind = sequence.name[0]
                records[kind].append((sequence.name,sequence))
    else:
        import pyarrow.parquet as pq
        folder = root/"archives"
        compact = folder/"hpatches-subset.parquet"
        shards = [compact] if compact.is_file() else [folder/name for name in ("hp0.parquet","hp1.parquet")]
        for archive in shards:
            for batch in pq.ParquetFile(archive).iter_batches(batch_size=8, columns=["__key__","1.ppm","2.ppm","4.ppm","h_1_4"]):
                for row in batch.to_pylist():
                    name = row["__key__"].rsplit("/",1)[-1]
                    if name.startswith(("i_","v_")):
                        records[name[0]].append((name,row))
    for kind, options in sorted(records.items()):
        for (name,item),split in assign(options,10,key=lambda record:record[0]):
            if isinstance(item,dict):
                a,b,c = [decode(item[f"{i}.ppm"]["bytes"]) for i in (1,2,4)]
                matrix = np.asarray(item["h_1_4"],dtype=float)
            else:
                a,b,c = [picture(item/f"{i}.ppm") for i in (1,2,4)]
                matrix = np.loadtxt(item/"H_1_4")
            yield name,split,hpatches_record(a,b,c,matrix,kind)

def flo(path):
    buf = path if isinstance(path, bytes) else path.read_bytes()
    if buf[:4] != b"PIEH":
        raise ValueError(f"Invalid .flo format: {path.name}")
    w,h = np.frombuffer(buf, dtype="<i4", offset=4, count=2)
    return np.frombuffer(buf, dtype="<f4", offset=12).reshape(h,w,2)

def sintel(root):
    base = root/"raw"/"sintel"/"training"
    names = [p.parent.name for p in (base/"flow").glob("*/frame_0001.flo")]
    for name,split in assign(names):
        target = flo(base/"flow"/name/"frame_0001.flo")
        invalid = picture(base/"invalid"/name/"frame_0001.png","L") > 0
        occ_path = base/"occlusions"/name/"frame_0001.png"
        occluded = picture(occ_path,"L") > 0 if occ_path.is_file() else np.zeros(invalid.shape,bool)
        pairs = {key: [picture(base/key/name/f"frame_000{i}.png") for i in (1,2)] for key in ("clean","final")}
        h,w = invalid.shape
        shape = (round(512*h/w),512)
        scale = np.array([shape[1]/w,shape[0]/h],np.float32)
        pairs = {k:tuple(resize(v,shape) for v in arrays) for k,arrays in pairs.items()}
        y = resize(target,shape,cv2.INTER_NEAREST)*scale
        valid = resize((~invalid).astype(np.uint8),shape,cv2.INTER_NEAREST).astype(bool)
        yield name,split,{**pairs,"y":y,"valid":valid,"occluded":resize(occluded.astype(np.uint8),shape,cv2.INTER_NEAREST).astype(bool)}

def voc_palette(rgb):
    rgb = rgb[..., :3]
    labels = np.full(rgb.shape[:2],255,np.uint8)
    for label in range(21):
        index = label
        color = np.zeros(3,np.uint8)
        for shift in range(7,-1,-1):
            color |= np.array([(index >> channel & 1) << shift for channel in range(3)],np.uint8)
            index >>= 3
        labels[(rgb==color).all(axis=-1)] = label
    return labels

def voc_case(image, label):
    image, _ = capped(image,360)
    label = resize(label,image.shape[:2],cv2.INTER_NEAREST)
    yclass = np.bincount(label.ravel(),minlength=256)[1:21].argmax()+1
    mask = label == yclass
    if mask.sum() < 60 or ((label == 0).sum() < 60):
        return None
    return {"image":image,"y":mask,"valid":label != 255}

def voc(root):
    base = root/"raw"/"voc"/"VOCdevkit"/"VOC2012"
    if base.is_dir():
        for split,official,limit in (("dev","train",2),("test","val",8)):
            names = (base/"ImageSets"/"Segmentation"/f"{official}.txt").read_text().split()
            count = 0
            for name in ordered(names):
                path = base/"SegmentationClass"/f"{name}.png"
                if not path.is_file():
                    continue
                case = voc_case(picture(base/"JPEGImages"/f"{name}.jpg"),picture(path,None))
                if case is not None:
                    yield name,split,case
                    count += 1
                if count == limit:
                    break
        return
    archive_dir = root/"archives"
    if all((archive_dir/name).is_file() for name in ("voc-dev.parquet","voc-val.parquet")):
        for split, shard, limit in (("dev","voc-dev.parquet",2),("test","voc-val.parquet",8)):
            count = 0
            for index,row in enumerate(parquet_rows(archive_dir/shard)):
                mask = row.get("annotation") or row.get("mask") or row.get("segmentation_mask")
                if mask is None:
                    raise ValueError(f"VOC segmentation mask missing. Available columns: {list(row)}")
                label = decode(mask["bytes"],None)
                if label.ndim == 3:
                    label = voc_palette(label)
                case = voc_case(decode(row["image"]["bytes"]),label)
                if case is not None:
                    yield row["image"].get("path") or f"{split}-{index}",split,case
                    count += 1
                if count == limit:
                    break
        return
    with tarfile.open(archive_dir/"voc2012.tar") as archive:
        pre = "VOCdevkit/VOC2012"
        for split,official,limit in (("dev","train",2),("test","val",8)):
            names = archive.extractfile(f"{pre}/ImageSets/Segmentation/{official}.txt").read().decode().split()
            count = 0
            for name in ordered(names):
                image = decode(archive.extractfile(f"{pre}/JPEGImages/{name}.jpg").read())
                label = decode(archive.extractfile(f"{pre}/SegmentationClass/{name}.png").read(),None)
                case = voc_case(image,label)
                if case is not None:
                    yield name,split,case
                    count += 1
                if count == limit:
                    break

def parquet_rows(path):
    import pyarrow.parquet as pq
    for batch in pq.ParquetFile(path).iter_batches(batch_size=8):
        yield from batch.to_pylist()

def mvtec(root):
    folder = root/"archives"
    references = []
    for row in parquet_rows(folder/"mvtec-train.parquet"):
        references.append(resize(decode(row["image_path"]["bytes"]),(192,192)))
        if len(references) == 4:
            break
    references = np.stack(references)
    groups = defaultdict(list)
    for index,row in enumerate(parquet_rows(folder/"mvtec-test.parquet")):
        original = row["mask_path"]
        label = decode(original["bytes"],"L") if original is not None and original.get("bytes") else np.zeros((192,192),np.uint8)
        label = resize(label,(192,192),cv2.INTER_NEAREST) > 0
        if row["label"] and not label.any():
            continue
        sample = {"image":resize(decode(row["image_path"]["bytes"]),(192,192)),
                  "references":references,"y":label}
        groups[row["defect"]].append((str(index),sample))
    positive_groups = [ordered(items,key=lambda x:x[0]) for key,items in sorted(groups.items()) if key!="good"]
    positive = [group[i] for i in range(6) for group in positive_groups if i<len(group)][:6]
    for items in (ordered(groups["good"],key=lambda x:x[0])[:6],positive):
        if len(items) < 6:
            raise ValueError("MVTec needs six normal and six defective examples")
        for index,(name,sample) in enumerate(items):
            yield name,"dev" if index<2 else "test",sample

def fsc147(root):
    base = root/"raw"/"fsc147"
    annotations = json.loads((base/"annotation_FSC147_384.json").read_text())
    splits = json.loads((base/"Train_Test_Val_FSC_147.json").read_text())
    for split,key,limit in (("dev","val",3),("test","test",9)):
        for name in ordered(splits[key])[:limit]:
            image = picture(base/"images_384_VarV2"/name)
            h,w = image.shape[:2]
            annotation = annotations[name]
            corners = np.asarray(annotation["box_examples_coordinates"])
            low = np.floor(corners.min(axis=1)).astype(int)
            high = np.ceil(corners.max(axis=1)).astype(int) + 1
            low = np.clip(low,[0,0],[w-1,h-1])
            high = np.minimum(np.maximum(high,low+1),[w,h])
            boxes = np.c_[low,high]
            yield name,split,{"image":image,"boxes":boxes,"points":np.asarray(annotation["points"])}

def davis(root):
    base = root/"raw"/"davis"
    names = [p.parent.name for p in (base/"JPEGImages"/"480p").glob("*/00000.jpg")]
    for name,split in assign(names):
        frames,labels = [],[]
        for index in range(8):
            img = picture(base/"JPEGImages"/"480p"/name/f"{index:05}.jpg")
            mask = picture(base/"Annotations"/"480p"/name/f"{index:05}.png",None)
            frame,_ = capped(img,400)
            mask = resize(mask,frame.shape[:2],cv2.INTER_NEAREST) > 0
            frames.append(frame)
            labels.append(mask)
        if all(mask.any() for mask in labels):
            yield name,split,{"frames":np.stack(frames),"y":np.stack(labels)}

LOADERS = {
    "bsd68":bsd68,"urban100":urban100,"middlebury":middlebury,"hpatches":hpatches,
    "bsds500":bsds500,"sintel":sintel,"voc":voc,"mvtec":mvtec,"fsc147":fsc147,"davis":davis,
}
