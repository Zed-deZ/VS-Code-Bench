"""Stage original selected Sintel members with their ZIP CRC and exact archive index."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import io
import json
import re
import struct
import time
from pathlib import PurePosixPath,Path
from urllib.request import Request,urlopen
import zipfile
import zlib
from datasets.split import ordered
from datasets.download import SINTEL

class Archive:
    def __init__(self,name):
        self.url=SINTEL+name
        # Use the original end-of-central-directory entry, even when a proxy caches ranges.
        req=Request(self.url+"?cvbench=length",headers={"Range":"bytes=0-0"})
        with urlopen(req,timeout=70) as r:
            length=int(r.headers["Content-Range"].split("/")[-1])
        tail=self.read(length-65557,length-1)
        idx=tail.rfind(b"PK\x05\x06")
        end=struct.unpack_from("<4s4H2IH",tail,idx)
        count,size,offset=end[4],end[5],end[6]
        data=self.read(offset,offset+size-1)
        self.members={};i=0
        while i<len(data):
            h=struct.unpack_from("<4s6H3I5H2I",data,i)
            assert h[0]==b"PK\x01\x02"
            name=data[i+46:i+46+h[10]].decode()
            self.members[name]=dict(offset=h[16],size=h[8],crc=h[7],plain_size=h[9],method=h[4])
            i+=46+sum(h[10:13])
        assert len(self.members)==count

    def read(self,start,end):
        span=512*1024
        if end-start+1>span:
            return b"".join(self.read(i,min(end,i+span-1)) for i in range(start,end+1,span))
        for attempt in range(6):
            try:
                url=self.url+f"?cvbench={start}-{end}&attempt={attempt}"
                req=Request(url,headers={"Range":f"bytes={start}-{end}","User-Agent":"cvbench-research/1.0"})
                with urlopen(req,timeout=75) as res:
                    cr=res.headers.get("Content-Range","")
                    assert cr.startswith(f"bytes {start}-{end}/"),cr
                    b=res.read()
                    assert len(b)==end-start+1
                    return b
            except Exception:
                if attempt==5:raise
                time.sleep(attempt+1)

    def extract(self,name,root):
        m=self.members[name];dest=root/name;dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.is_file() and zlib.crc32(dest.read_bytes())==m["crc"]:return
        start=m["offset"];size=m["size"]
        b=self.read(start,start+size+1023)
        assert b[:4]==b"PK\x03\x04"
        n,e=struct.unpack_from("<HH",b,26);off=30+n+e
        assert b[30:30+n].decode()==name
        body=b[off:off+size] if off<=1024 else self.read(start+off,start+off+size-1)
        raw=zlib.decompress(body,-15) if m['method']==8 else body
        assert zlib.crc32(raw)==m['crc'] and len(raw)==m['plain_size'],name
        temp=dest.with_suffix(".part");temp.write_bytes(raw);temp.replace(dest)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest",type=Path)
    args=parser.parse_args();args.dest.mkdir(parents=True,exist_ok=True)
    index=args.dest/"source-crc.json"
    if index.exists():
        members=json.loads(index.read_text())
        sources={}
        for key,filename in (("clean","MPI-Sintel-training_images.zip"),("labels","MPI-Sintel-training_extras.zip")):
            obj=Archive.__new__(Archive)
            obj.url=SINTEL+filename
            obj.members=members
            sources[key]=obj
        jobs=[(sources["clean" if "/clean/" in n else "labels"],n) for n in members]
    else:
        with ThreadPoolExecutor(2) as pool:
            imgs,extras=pool.map(Archive,["MPI-Sintel-training_images.zip","MPI-Sintel-training_extras.zip"])
        groups=defaultdict(list)
        for n in sorted(imgs.members):
            if "training/clean/" in n and n.endswith(".png"):groups[PurePosixPath(n).parent.name].append(n)
        ex=json.loads((Path(__file__).resolve().parents[1]/"configs/upstream-dev-exclusions.json").read_text())["optical_flow"]
        scenes=ordered(set(groups)-set(ex));selection=[(s,(len(groups[s])-2)*step//3) for step in range(3) for s in scenes][:50]
        jobs=[]
        for seq,i in selection:
            left,right=groups[seq][i:i+2]
            jobs.extend([(imgs,left),(imgs,right),(extras,left.replace("/clean/","/flow/")[:-4]+".flo"),(extras,left.replace("/clean/","/invalid/"))])
        assert len({n for a,n in jobs})==200
        (args.dest/"source-crc.json").write_text(json.dumps({n:a.members[n] for a,n in jobs},indent=2))
    def run(job):
        a,n=job
        try:
            a.extract(n,args.dest)
            return None
        except Exception as exc:
            print("incomplete",n,str(exc),flush=True)
            return n
    with ThreadPoolExecutor(22) as pool:
        errors=[]
        for i,failed in enumerate(pool.map(run,jobs),1):
            if failed:errors.append(failed)
            if i%20==0:print(i,"/ 200 upstream members",flush=True)
    if errors:raise SystemExit(f"{len(errors)} missing members")
if __name__=="__main__":main()
