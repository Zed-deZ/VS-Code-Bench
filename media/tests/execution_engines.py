"""Operator integration test. Deterministic fixtures exercise execution, never model quality."""
import argparse
import json
import sys
import tempfile
from pathlib import Path

from vcbench.core import config, catalog, save, digest
from vcbench.resources import bind
from vcbench.videos import Session
from vcbench.images import answer_image
from vcbench.scoring import evaluate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("module",choices=["image","video-generation","video-editing"])
    parser.add_argument("config")
    args = parser.parse_args()
    cfg=config(args.config)
    rows = catalog(module=args.module)
    row=next(r for r in rows if r["source"]=="paintbench") if args.module=="image" else rows[0]
    root=Path(cfg["output"])/"renderer-fixtures"
    root.mkdir(parents=True,exist_ok=True)
    d=Path(tempfile.mkdtemp(dir=root))
    b=bind(cfg,row,d/"inputs")
    if args.module=="image":
        response="ROUTE=pil\nimage = input_image.copy()"
        path=answer_image(cfg,row,b,d,"tool-assisted",lambda _:response)
        p={"uid":row["uid"],"artifact":str(path),"sha256":digest(path)}
        report=evaluate(cfg,[row],[p],d,d/"score")
        print(report["by_source"])
    else:
        session=Session(cfg,row,b,d,"api")
        a=session.author
        if args.module=="video-generation":
            output="/work/video.mp4"
            cmd=["ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:s=1280x720:r=24","-frames:v","192","-an","-c:v","libx264","-threads","2","-pix_fmt","yuv420p",output]
            assets=[]
        else:
            output=a.output_path
            asset=a.original_inputs[0]
            # A technical identity fixture, not a solution to the original edit.
            cmd=["ffmpeg","-v","error","-i",asset["runtime_path"],"-map","0:v:0","-map","0:a?","-c:v","libx264","-threads","2","-pix_fmt","yuv420p","-c:a","copy",output]
            assets=[dict(asset_id=asset["asset_id"],runtime_path=asset["runtime_path"],origin="original public input",sha256=asset["sha256"],intended_use="technical identity fixture")]
        code="import subprocess\nsubprocess.run("+repr(cmd)+",check=True)"
        payload={"action":"submit","output_path":output,"files":{"main.py":code,"assets.json":json.dumps({"assets":assets}),"previews.json":'{"runs":[]}'},
                 "command":["python","main.py"],"entrypoint":"main.py","assets_manifest":"assets.json","preview_log":"previews.json","dependencies":[],
                 "method_report":{"method_id":None,"backends":["ffmpeg"],"used_mask":False,"used_canvas":False,"used_three":False,"used_network_assets":False,"auxiliary_models":[],"summary":"technical fixture"}}
        answer,_=session.invoke("submit",{"submission_json":json.dumps(payload)})
        sub=a.state["formal_submissions"][-1]
        print(sub.get("status"),sub.get("error"))
        if sub["status"]!="rendered":
            raise ValueError(sub.get("error") or answer)
        try:
            session.invoke("finish",{"last_submission_id":"old","summary":"test"})
        except ValueError:
            pass
        else:
            raise AssertionError("Accepted older submission")
        session.invoke("finish",{"last_submission_id":sub["id"],"summary":"technical check"})
        path=session.result()
    print(row["uid"],path,digest(path))
    save(d/"verification.json",{"fixture":True,"uid":row["uid"],"artifact":str(path),"sha256":digest(path)})


if __name__=="__main__":
    main()
