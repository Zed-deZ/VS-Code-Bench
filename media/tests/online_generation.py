"""End-to-end native API/Codex protocol fixture: real Commons, registered asset, Docker and finish.
The HTTP model is a local fixture and this is not a scored benchmark submission.
"""
import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from vcbench.core import catalog, config, digest, read, save


def submission(asset):
    # Read the container cgroup from the executed project, not from the host.
    code = """import json, subprocess
from pathlib import Path
cg=Path('/sys/fs/cgroup')
def read_limit(*names):
    return next(((cg/n).read_text().strip() for n in names if (cg/n).is_file()),None)
limits={'cpu_max':read_limit('cpu.max'),'cpu_quota':read_limit('cpu/cpu.cfs_quota_us','cpu,cpuacct/cpu.cfs_quota_us'),'cpu_period':read_limit('cpu/cpu.cfs_period_us','cpu,cpuacct/cpu.cfs_period_us'),'memory':read_limit('memory.max','memory/memory.limit_in_bytes')}
Path('cgroup.json').write_text(json.dumps(limits))
"""
    cmd = ["ffmpeg","-v","error","-loop","1","-framerate","24","-i",asset["runtime_path"],
           "-vf","scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2",
           "-frames:v","192","-an","-c:v","libx264","-pix_fmt","yuv420p","-threads","2","/work/video.mp4"]
    code += "subprocess.run("+repr(cmd)+",check=True)\n"
    return {"action":"submit","output_path":"/work/video.mp4","entrypoint":"main.py",
            "files":{"main.py":code,"assets.json":json.dumps({"assets":[asset]}),"previews.json":'{"runs":[]}'},
            "command":["python","main.py"],"dependencies":[],"assets_manifest":"assets.json","preview_log":"previews.json",
            "method_report":{"method_id":None,"backends":["ffmpeg"],"used_network_assets":True,"auxiliary_models":[],"summary":"Registered Commons image render fixture"}}


class ScriptedModel(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert {x["function"]["name"].removeprefix("mcp__vcbench__") for x in payload["tools"]} >= {"search_assets","download_asset","submit","finish"}
        history=[]
        for message in payload["messages"]:
            if message["role"]!="tool":
                continue
            content=message["content"]
            texts=[content] if isinstance(content,str) else [b.get("text","") for b in content]
            history.append(next(json.loads(t) for t in texts if t.lstrip().startswith("{")))
        if not history:
            name,args="search_assets",{"query":"red apple fruit","media_type":"image"}
        elif len(history)==1:
            candidates=[r for r in history[-1]["results"] if r["license"] and r["license_url"] and r["mime"] in ("image/jpeg","image/png")]
            source=min(candidates,key=lambda r:r["original_bytes"])
            name,args="download_asset",{"asset_id":source["asset_id"],"name":"licensed_photo","purpose":"Test the registered original asset inside the offline renderer"}
        elif len(history)==2:
            asset=history[-1]
            assert asset["license"] and asset["original_bytes_retained"]
            name,args="submit",{"submission_json":json.dumps(submission(asset))}
        elif len(history)==3:
            assert history[-1]["status"]=="rendered",history[-1].get("error")
            name,args="finish",{"last_submission_id":history[-1]["id"],"summary":"Technical fixture completed"}
        elif len(history)==4 and self.server.client=="codex":
            name,args="final",{}
        else:
            raise AssertionError("Unexpected additional dispatch")
        self.server.actions.append(name)
        if name=="final":
            message,reason={"role":"assistant","content":"Technical fixture finished."},"stop"
        else:
            wire_name=next(x["function"]["name"] for x in payload["tools"]
                           if x["function"]["name"].removeprefix("mcp__vcbench__")==name)
            call={"type":"function","id":"test-"+name,"function":{"name":wire_name,"arguments":json.dumps(args)}}
            message,reason={"role":"assistant","content":"","tool_calls":[call]},"tool_calls"
        raw=json.dumps({"id":"fixture-"+name,"model":"fixture","choices":[{"message":message,"finish_reason":reason}],
                        "usage":{"prompt_tokens":10,"completion_tokens":10}}).encode()
        self.send_response(200)
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("config",type=Path)
    parser.add_argument("--client",choices=["api","codex"],default="api")
    parser.add_argument("--codex-binary",default="codex")
    parser.add_argument("--offline-assets",action="store_true",help="Use synthetic Commons responses; no live retrieval claim")
    args=parser.parse_args()
    cfg=config(args.config)
    if args.offline_assets:
        fixture=Path(__file__).with_name("commons_fixture.py").resolve()
        cfg["video"]["commons_route"]={"module":str(fixture),"sha256":digest(fixture)}
    out=Path(cfg["output"])/f"online-{args.client}-fixtures"
    out.mkdir(parents=True,exist_ok=True)
    work=Path(tempfile.mkdtemp(dir=out))
    uid=catalog(module="video-generation",split="small",limit=1)[0]["uid"]
    from vcbench.cli import run
    from types import SimpleNamespace
    cfg["output"]=str(work)
    with HTTPServer(("127.0.0.1",0),ScriptedModel) as server:
        server.actions=[]
        server.client=args.client
        threading.Thread(target=server.serve_forever,daemon=True).start()
        cfg["api"]={"model":"fixture","effort":"high","endpoint":f"http://127.0.0.1:{server.server_port}/v1/chat/completions","key_env":"VCBENCH_FIXTURE_KEY"}
        os.environ["VCBENCH_FIXTURE_KEY"]="fixture"
        cfg["codex"]={"model":"fixture","binary":args.codex_binary,"effort":"high","chat_api":dict(cfg["api"],max_tokens=1024)}
        code=run(cfg,SimpleNamespace(suite="full",module=None,split=None,uid=uid,limit=None,client=args.client,track="tool-assisted",run_id="check",score=False))
        server.shutdown()
        assert code==0 and server.actions==["search_assets","download_asset","submit","finish"]+(["final"] if args.client=="codex" else [])
    root=work/"check"
    case=next((root/"cases").iterdir())
    condition=read(root/"run.json")["video_conditions"]["video-generation"]
    assert condition==read(case/"execution/condition.json")
    asset=read(case/"execution/case/registered-assets.json")[0]
    assert digest(case/"execution/case/assets"/Path(asset["runtime_path"]).name)==asset["original_sha256"]
    raw=read(case/"execution/case/retrieval/search-00.raw.json")
    assert raw["query"]["pages"] and "error" not in raw
    final=read(case/"execution/case/status.json")
    assert final["finish_requested"] and final["last_submission_id"]==final["formal_submissions"][-1]["id"]
    result=read(case/"result.json")
    video=root/result["artifact"]
    assert digest(video)==result["sha256"]
    limits=read(video.parent/"cgroup.json")
    quota,period=map(int,limits["cpu_max"].split()) if limits["cpu_max"] else (int(limits["cpu_quota"]),int(limits["cpu_period"]))
    assert quota/period==8 and int(limits["memory"])==16*1024**3,limits
    sub=final["formal_submissions"][-1]
    command=sub["execution"]["docker_command"]
    assert command[command.index("--network")+1]=="none" and condition["image"] in command
    assert sub["probe"]["frames"]==192 and sub["probe"]["fps"]=="24/1"
    evidence={"fixture_only":True,"client":args.client,"paid_model_calls":0,"asset_transport":"synthetic fixture" if args.offline_assets else "live Commons","uid":uid,"actions":server.actions,"condition":condition,"kernel_limits":limits,
              "network":"none","public_source":asset["source_page"],"license":asset["license"],"original_sha256":asset["original_sha256"],
              "probe":sub["probe"],"artifact_sha256":result["sha256"]}
    save(work/"verification.json",evidence)
    print(work/"verification.json")

if __name__=="__main__":
    main()
