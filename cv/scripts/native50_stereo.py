"""Convert released stereo pairs to pixel disparities on one common grid per scene."""
import hashlib
from io import BytesIO
from pathlib import PurePosixPath
import zipfile
import cv2
import numpy as np
from PIL import Image
from datasets.sources import pfm
from scripts.fetch_native50_stereo import ADDITIONAL, BASE

def raw_image(data):
    with Image.open(BytesIO(data)) as im:return np.array(im)

def png(array):
    out=BytesIO()
    Image.fromarray(array).save(out,format="PNG")
    return out.getvalue()

def disparity_file(a):
    height,width=a.shape
    return f"Pf\n{width} {height}\n-1.0\n".encode()+np.flipud(a).astype("<f4").tobytes()

def lr_mask(left,right):
    height,width=left.shape
    yy,xx=np.indices(left.shape)
    valid=np.isfinite(left)&(left>=0)
    target=np.rint(xx-np.where(valid,left,0)).astype(np.int64)
    inside=valid&(target>=0)&(target<width)
    other=right[yy,np.clip(target,0,width-1)]
    mask=inside&np.isfinite(other)&(other>=0)&(np.abs(np.where(inside,left,0)-np.where(np.isfinite(other),other,0))<=1.)
    return mask

def commit(data,scene,inputs,left,right,calib,**source):
    assert left.shape==right.shape==raw_image(inputs[0]).shape[:2]==raw_image(inputs[1]).shape[:2]
    nonocc=lr_mask(left,right)
    assert nonocc.any() and np.isfinite(left).any()
    return data.commit("stereo",scene,[("im0.png",inputs[0]),("im1.png",inputs[1]),("calib.txt",calib.encode())],
                       [("disp0GT.pfm",disparity_file(left)),("mask0nocc.png",png(nonocc.astype("uint8")*255))],
                       nonoccluded_recipe="left-right consistency, nearest right coordinate, tolerance 1 pixel on evaluation grid",**source)

def old_pairs(data,directory,year):
    is_cones=year==2003
    source=directory/str(year)/("Cones.zip" if is_cones else "all.zip")
    divisor=4 if is_cones else 3
    src_url=(BASE+"scenes2003/newdata/cones/cones-png-2.zip" if is_cones else f"{BASE}scenes{year}/ThirdSize/zip-2views/ALL-2views.zip")
    lf,rt,ld,rd=("im2.png","im6.png","disp2.png","disp6.png") if is_cones else ("view1.png","view5.png","disp1.png","disp5.png")
    with zipfile.ZipFile(source) as archive:
        scenes=sorted({str(PurePosixPath(p).parent) for p in archive.namelist() if p.endswith("/"+ld)})
        for scene in scenes:
            if year==2005 and scene=="Art":continue
            parts=[archive.read(scene+"/"+n) for n in (lf,rt,ld,rd)]
            fields=[]
            for blob in parts[2:]:
                code=raw_image(blob);assert code.ndim==2 and code.dtype==np.uint8
                fields.append(np.where(code!=0,code.astype(np.float32)/divisor,np.inf))
            h,w=fields[0].shape
            calib=f"width={w}\nheight={h}\nndisp={int(np.ceil(256/divisor))}\nsource=Middlebury {year} released rectified views\n"
            if not is_cones:calib+="baseline=160\nfocal_px_approx=1246.67\n"
            yield commit(data,f"M{year}-{scene}",parts[:2],*fields,calib,member=scene+"/"+lf,
                         source_url=src_url,grid="published Q" if is_cones else "published ThirdSize",encoding_divisor=divisor,
                         raw_sha256={n:hashlib.sha256(b).hexdigest() for n,b in zip((lf,rt,ld,rd),parts)})

def quarter_calibration(raw,h,w):
    values=dict(line.split("=",1) for line in raw.splitlines() if "=" in line)
    assert int(values["width"])==w and int(values["height"])==h
    for k in ("cam0","cam1"):
        matrix=np.array([[float(n) for n in row.split()] for row in values[k].strip("[]").split(";")])
        assert matrix.shape==(3,3);matrix[:2,:]/=4
        values[k]="["+"; ".join(" ".join(f"{x:.8g}" for x in row) for row in matrix)+"]"
    for k in ("doffs","vmin","vmax","dyavg","dymax"):
        if k in values:values[k]=str(float(values[k])/4)
    values.update(width=str((w+3)//4),height=str((h+3)//4),ndisp=str(int(np.ceil(int(values["ndisp"])/4))))
    return "".join(f"{k}={v}\n" for k,v in values.items())

def additional(data):
    directory=data.downloads/"middlebury"
    for year in (2003,2005,2006):yield from old_pairs(data,directory,year)
    for scene in ADDITIONAL:
        src=directory/"2014"/scene
        names=("im0.png","im1.png","disp0.pfm","disp1.pfm","calib.txt")
        blobs={n:(src/n).read_bytes() for n in names}
        images=[raw_image(blobs[n]) for n in names[:2]]
        fields=[pfm(blobs[n]) for n in names[2:4]]
        h,w=fields[0].shape
        assert images[0].shape[:2]==images[1].shape[:2]==fields[1].shape==(h,w)
        inputs=[png(cv2.pyrDown(cv2.pyrDown(im))) for im in images]
        left,right=[f[::4,::4]/4 for f in fields]
        yield commit(data,"M2014-"+scene,inputs,left,right,quarter_calibration(blobs["calib.txt"].decode(),h,w),
                     member=scene+"-perfect/im0.png",source_url=f"{BASE}scenes2014/datasets/{scene}-perfect/",
                     grid="quarter; two centered pyrDown image reductions, disparities sampled at coordinates 4x,4y and divided by four",
                     raw_sha256={n:hashlib.sha256(b).hexdigest() for n,b in blobs.items()})
