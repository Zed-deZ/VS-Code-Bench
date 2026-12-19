"""Freeze the final 50-case splits and prepare identical per-image inputs for all methods."""
import argparse
from collections import defaultdict
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import zipfile
import numpy as np
from datasets.sources import flo, parquet_rows
from datasets.split import ordered
from datasets.download import SINTEL
from harness.edition import CASE_COUNT, DATA_ROOT, FINAL, PRIVATE_PARENT
from harness.upstream import stage
from scripts.prepare_upstream_subset import Subset, TASKS, BufferedArchive, png_size

class FinalSubset(Subset):
    count=50

    def __init__(self):
        if not FINAL:
            raise RuntimeError("Set CVBENCH_EDITION=final350")
        self.private=PRIVATE_PARENT
        self.root=DATA_ROOT
        self.archives=self.private/"archives"
        self.downloads=self.root/"downloads"
        self.downloads.mkdir(parents=True,exist_ok=True)
        self.earlier=self.private/"upstream-10-v1"
        models=self.root/"models"
        if (self.earlier/"models").is_dir() and not os.path.lexists(models):
            try:
                models.symlink_to(Path("..")/self.earlier.name/"models",target_is_directory=True)
            except FileExistsError:
                pass

    def readout(self,name,url):
        cached=self.earlier/"downloads"/name
        return cached.read_bytes() if cached.is_file() else super().readout(name,url)

    def anomaly_detection(self):
        groups=defaultdict(list)
        exclusions=self.dev("anomaly_detection")
        for idx,row in enumerate(parquet_rows(self.archives/"mvtec-test.parquet")):
            if str(idx) not in exclusions:
                groups[row["defect"]].append(row)
        ordered_groups={k:ordered(v,key=lambda r:r["image_path"]["path"]) for k,v in groups.items()}
        normal=ordered_groups.pop("good")
        assert len(normal)==18
        defects=[v[i] for i in range(max(map(len,ordered_groups.values()))) for _,v in sorted(ordered_groups.items()) if i<len(v)]
        rows=normal[:5]+defects[:5]+normal[5:]+defects[5:32]
        train=list(parquet_rows(self.archives/"mvtec-train.parquet"))
        assert len(train)==209 and all(r["object"]=="bottle" and r["defect"]=="good" for r in train)
        self.commit("anomaly-support","bottle-train",[(r["image_path"]["path"],r["image_path"]["bytes"]) for r in train],[])
        for r in rows:
            name=r["image_path"]["path"];mask=(r["mask_path"] or {}).get("bytes")
            assert bool(mask)==bool(r["label"])
            yield self.commit("anomaly_detection",r["defect"]+"-"+Path(name).stem,[("image.png",r["image_path"]["bytes"])],[("defect.png",mask)] if mask else [],member="bottle/test/"+r["defect"]+"/"+name,defective=bool(mask),support="anomaly-support/bottle-train/input")

    def flow_pair(self,name,left,right,read_image,read_label):
        frame=PurePosixPath(left).stem
        flow=left.replace("/clean/","/flow/")[:-4]+".flo"
        invalid=left.replace("/clean/","/invalid/")
        a,b=read_image(left),read_image(right)
        f,v=read_label(flow),read_label(invalid)
        assert png_size(a)==png_size(b)==png_size(v)==flo(f).shape[:2][::-1]
        sid=name if frame=="frame_0001" else name+"__"+frame
        return self.commit("optical_flow",sid,[("first.png",a),("second.png",b)],[("flow.flo",f),("invalid.png",v)],
                           member=left,sequence=name,frame=frame,next_frame=PurePosixPath(right).stem)

    def optical_flow(self):
        import zlib
        index=Path(__file__).resolve().parents[1]/"configs/final350-sintel-zip-members.json"
        members=json.loads(index.read_text())
        cache=self.downloads/"sintel-raw"
        if all((cache/k).is_file() for k in members):
            names=list(members)
            assert len(names)==4*self.count
            def checked(name):
                entry=members[name]
                raw=(cache/name).read_bytes()
                if len(raw)!=entry["plain_size"] or zlib.crc32(raw)!=entry["crc"]:
                    raise ValueError(f"Sintel archive member failed verification: {name}")
                return raw
            for i in range(0,len(names),4):
                left,right,flow,invalid=names[i:i+4]
                assert left.replace("/clean/","/flow/")[:-4]+".flo"==flow
                assert left.replace("/clean/","/invalid/")==invalid
                first,last=PurePosixPath(left),PurePosixPath(right)
                assert first.parent==last.parent and int(last.stem[6:])==int(first.stem[6:])+1
                yield self.flow_pair(first.parent.name,left,right,checked,checked)
            return
        images_url=SINTEL+"MPI-Sintel-training_images.zip"
        labels_url=SINTEL+"MPI-Sintel-training_extras.zip"
        def archive(url):
            cached=self.downloads/Path(url).name
            return zipfile.ZipFile(cached if cached.is_file() else BufferedArchive(url))
        with archive(images_url) as imgs, archive(labels_url) as labels:
            seqs=defaultdict(list)
            for n in sorted(imgs.namelist()):
                if "training/clean/" in n and n.endswith(".png"):seqs[PurePosixPath(n).parent.name].append(n)
            seqnames=ordered(set(seqs)-self.dev("optical_flow"))
            prior=json.loads((self.earlier/"optical_flow.json").read_text())["cases"]
            first=[r["source_id"] for r in prior]
            seqnames=first+[s for s in seqnames if s not in first]
            selection=[(s,i) for step in range(3) for s in seqnames for i in [(len(seqs[s])-2)*step//3]][:50]
            assert len(selection)==50
            used=set()
            def read(z,n):
                import zlib
                relative=n[n.index("training/"):]
                for base in (self.downloads/"sintel-raw",self.private/"raw/sintel"):
                    local=base/relative
                    if local.is_file():
                        body=local.read_bytes()
                        if zlib.crc32(body)==z.getinfo(n).CRC:return body
                return z.read(n)
            for name,i in selection:
                left,right=seqs[name][i:i+2];assert left not in used and right not in used;used.update([left,right])
                yield self.flow_pair(name,left,right,lambda n:read(imgs,n),lambda n:read(labels,n))

    def stereo(self):
        from scripts.native50_stereo import additional
        yield from super().stereo()
        yield from additional(self)

    def freeze(self,family):
        out=self.root/(family+".json")
        if out.exists():
            if len(json.loads(out.read_text())["cases"])!=CASE_COUNT:raise ValueError(out)
        else:
            rows=list(getattr(self,family)())
            assert len(rows)==len({r["source_id"] for r in rows})==CASE_COUNT,family
            for i,row in enumerate(rows,1):row["case"]=f"{family}-{i:02d}"
            split={"stereo":"Middlebury labeled trainingQ plus official 2003, 2005, 2006 and additional 2014 scenes","optical_flow":"Sintel clean training, disjoint frame pairs balanced across eligible sequences","anomaly_detection":"MVTec AD bottle test, 18 normal and 32 defective, 209 normal training references"}.get(family,TASKS[family][2])
            content=dict(family=family,dataset=TASKS[family][0],split=split,cases=rows)
            temp=out.with_suffix(".partial");temp.write_text(json.dumps(content,indent=2));temp.replace(out)
        stage(family)
        print("FROZEN",family,CASE_COUNT,flush=True)

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("families",nargs="+",choices=list(TASKS))
    args=p.parse_args()
    data=FinalSubset()
    for family in args.families:data.freeze(family)
if __name__=="__main__":main()
