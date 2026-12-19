"""Local dependency checks only: no model calls, downloads or answer execution."""
import json
import subprocess
from pathlib import Path

from .core import Unavailable

_VIDEO_PROBE = r'''
import json,sys,shutil,subprocess,importlib.metadata as md,os,importlib
r=json.load(sys.stdin)
actual={}
for name in ("Pillow","numpy","opencv-python"):
    try:
        importlib.import_module({"Pillow":"PIL","numpy":"numpy","opencv-python":"cv2"}[name])
        actual[name]=md.version(name)
    except md.PackageNotFoundError: actual[name]=None
actual["python"]=sys.version.split()[0]
actual["node"]=subprocess.check_output(["node","--version"],text=True).strip().lstrip("v")
for name in ("ffmpeg","ffprobe"):
    text=subprocess.check_output([name,"-version"],text=True).split()
    actual[name]=text[2].split("-")[0]
text=subprocess.check_output([r["commands"]["chrome"],"--version"],text=True).strip()
actual["chromium"]=text.split()[-1]
if r["commands"].get("blender"):
    text=subprocess.check_output([r["commands"]["blender"],"--version"],text=True)
    actual["blender"]=text.splitlines()[0].split()[1]
js = """const fs=require('fs'); const names=JSON.parse(process.argv[1]);
const out={};for(const name of names){out[name]=null;for(const base of ['/opt/node_modules','/opt/native/node_modules']){try{out[name]=JSON.parse(fs.readFileSync(base+'/'+name+'/package.json','utf8')).version;break}catch(e){}}}console.log(JSON.stringify(out))"""
names=[n for n in r["packages"] if n not in actual]
actual.update(json.loads(subprocess.check_output(["node","-e",js,json.dumps(names)],text=True)))
commands={k: bool(shutil.which(v)) for k,v in r["commands"].items()}
missing=[{"package":k,"expected":v,"actual":actual.get(k)} for k,v in r["packages"].items() if actual.get(k)!=v]
missing.extend({"command":k,"path":r["commands"][k]} for k,v in commands.items() if not v)
print(json.dumps({"status":"ready" if not missing else "missing","versions":actual,"commands":commands,"missing":missing}))
'''

def video_dependencies(runtime):
    command = ["docker","run","--rm","-i","--network","none","--read-only",
               "--cpus","2","--memory","2g","--pids-limit","128",
               "--tmpfs","/tmp:rw,size=128m","-e","OPENBLAS_NUM_THREADS=1",
               "-e","OMP_NUM_THREADS=1","-e","MKL_NUM_THREADS=1",runtime["image"],
               runtime["commands"]["python"],"-c",_VIDEO_PROBE]
    try:
        p = subprocess.run(command,input=json.dumps(runtime),capture_output=True,text=True,timeout=60)
    except (OSError,subprocess.TimeoutExpired) as exc:
        return {"status":"unavailable","reason":str(exc)}
    if p.returncode:
        return {"status":"unavailable","reason":p.stderr[-2000:]}
    return json.loads(p.stdout)

def image_dependencies(cfg):
    import sys
    from .resources import image_package
    try:
        hub=image_package(cfg)
        sys.path.insert(0,str(hub/"private_code"))
        from render_bridge import AstraRenderer
        renderer=AstraRenderer()
        renderer.check_runtime()
        return {"status":"ready","backends":list(renderer.backends),
                "scope":"Executable, resvg import and OS isolation preflight; not a task render"}
    except (Unavailable,OSError,RuntimeError,subprocess.SubprocessError,ImportError) as exc:
        return {"status":"unavailable","reason":str(exc)}
