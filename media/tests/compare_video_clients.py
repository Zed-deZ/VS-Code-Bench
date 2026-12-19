"""Compare actual task prompts/tools/environments without invoking models or CLIs."""
import argparse, hashlib, json, subprocess, sys, tempfile
from pathlib import Path
from vcbench.core import catalog, config, digest, save
from vcbench.resources import bind
from vcbench.videos import Session

def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def child(args):
    cfg=config(args.config)
    for name in ("api","codex","claude"):
        cfg[name]={"model":"environment-fixture","effort":"high"}
    row=catalog(module=args.module,limit=1)[0]
    parent=Path(cfg["output"])/"client-condition-fixtures";parent.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(dir=parent))
    bound=bind(cfg,row,folder/"inputs")
    session=Session(cfg,row,bound,folder,args.client,args.mode)
    save(args.out,{"module":args.module,"mode":args.mode,"client":args.client,
                  "uid":row["uid"],"prompt_sha256":fingerprint(session.prompt),
                  "tools_sha256":fingerprint(session.tools),
                  "assets":[a["sha256"] for a in bound["assets"]],
                  "environment_sha256":fingerprint(session.render_environment),
                  "condition":json.loads((folder/"execution/condition.json").read_text())})

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config")
    ap.add_argument("--child",action="store_true")
    ap.add_argument("--module");ap.add_argument("--client");ap.add_argument("--mode");ap.add_argument("--out",type=Path)
    args=ap.parse_args()
    if args.child:return child(args)
    cfg=config(args.config)
    parent=Path(cfg["output"])/"client-comparison";parent.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(dir=parent))
    records=[]
    for module in ("video-generation","video-editing"):
        for mode,clients in (("single-turn",("api",)),("tool-assisted",("api","codex","claude"))):
            for client in clients:
                out=folder/(module+"-"+mode+"-"+client+".json")
                subprocess.run([sys.executable,__file__,args.config,"--child","--module",module,"--mode",mode,
                                "--client",client,"--out",str(out)],check=True)
                records.append(json.loads(out.read_text()))
    assert len({r["condition"]["image"] for r in records})==1
    assert all(r["condition"]["limits"]["cpus"]==8 and r["condition"]["limits"]["memory"]=="16g" for r in records)
    for module in ("video-generation","video-editing"):
        rows=[r for r in records if r["module"]==module and r["mode"]=="tool-assisted"]
        for name in ("prompt_sha256","tools_sha256","assets","environment_sha256","condition"):
            assert all(r[name]==rows[0][name] for r in rows), (module,name)
    result={"model_calls":0,"cli_calls":0,"same_video_image":True,
            "tool_assisted_client_conditions_equal":True,"records":records}
    save(folder/"verification.json",result)
    print(folder/"verification.json")

if __name__=="__main__":
    main()
