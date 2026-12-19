"""Bindings for evaluators supplied separately by their respective owners."""
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .core import ProtocolError, Unavailable, digest, inside, read, save
from .resources import bind, mounted


def specialized(cfg,row,manifest,candidate,output,hub):
    spec = cfg.get("specialized",{}).get(row["source"])
    required = {"geneval2":["official","checkpoint"],"genai_bench":["cache-dir","checkpoint","skills","prompts"],"qwen_image_bench":["endpoint"]}[row["source"]]
    if not isinstance(spec,dict) or any(not spec.get(k) for k in required):
        raise Unavailable("Configure [specialized."+row["source"]+"] with "+", ".join(required))
    candidates = output/"candidates.json"
    save(candidates,{row["id"]:str(candidate)})
    destination = output/"specialized"
    if (destination/"summary.json").exists():
        summary = read(destination/"summary.json")
    else:
        args = [sys.executable,str(hub/"private_code/specialized_runner.py"),"--manifest",str(manifest),"--candidates",str(candidates),"--output",str(destination)]
        for k,v in spec.items():
            if k not in {*required,"device"}:
                raise ValueError("Unrecognized specialized option "+k)
            if k not in ("endpoint","device"):
                v = (cfg["_base"]/v).resolve()
                if not v.exists():
                    raise Unavailable(f"Missing {k}: {v}")
            args.extend(["--"+k,str(v)])
        p = subprocess.run(args,cwd=hub,capture_output=True)
        (output/"native-stderr.log").write_bytes(p.stderr)
        if p.returncode:
            raise RuntimeError("Original specialized evaluator exited "+str(p.returncode))
        summary = read(destination/"summary.json")
    if summary.get("scored_count")!=1:
        raise Unavailable("Original specialized scorer has no score for this candidate")
    return {"native_results":summary["results"]}


def agentic(cfg,row,candidate,target,sidecars):
    options = cfg.get("scoring",{})
    if not options.get("agentic_root") or not options.get("agentic_pins"):
        raise Unavailable("Set [scoring].agentic_root and agentic_pins for original per-task verifiers")
    bundle = mounted(cfg,"video-editing")
    ident = row["id"]
    relative = f"samples/{ident}/task.json"
    data = None
    import zipfile
    for split in row["splits"]:
        if (bundle/split/relative).exists():
            data = read(bundle/split/relative)
            break
        if (bundle/(split+".zip")).exists():
            with zipfile.ZipFile(bundle/(split+".zip")) as z:
                data = json.loads(z.read(split+"/"+relative))
            break
    if data is None:
        raise Unavailable("Missing original task record")
    family,_,key = data["source_task_id"].partition("__")
    if family not in ("agentic_vbench_assembly","agentic_vbench_sequencing"):
        raise Unavailable("Repair family requires its distinct pinned verifier and reference assets")
    source = (cfg["_base"]/options["agentic_root"]).resolve()
    script_rel = f"tasks/{family}/{key}/steps/solve/tests/judge.py"
    verifier = inside(source,script_rel)
    pins = read((cfg["_base"]/options["agentic_pins"]).resolve())
    if not verifier.is_file() or digest(verifier)!=pins.get(script_rel):
        raise Unavailable("Missing or unpinned per-task verifier")
    for name in ("task.toml","environment/Dockerfile","steps/solve/tests/test.sh"):
        rel=f"tasks/{family}/{key}/{name}"
        file=inside(source,rel)
        if not file.is_file() or digest(file)!=pins.get(rel):
            raise Unavailable("Missing or unpinned original task environment: "+name)
    if "solution.json" not in sidecars:
        raise Unavailable("Original verifier requires the submitted solution.json attachment")
    original = bind(cfg,row,target/"cache")
    materials = target/"materials"
    materials.mkdir(exist_ok=True)
    for x,asset in zip(data["inputs"],original["assets"]):
        if x.get("media_transform_id"):
            raise Unavailable("Source verifier requires original untransformed material")
        name = Path(x["original_workspace_path"]).name
        link = materials/name
        if not link.exists():
            link.symlink_to(asset["path"])
        elif link.resolve()!=Path(asset["path"]).resolve():
            raise ProtocolError("Conflicting materials")
    python = options.get("agentic_python",sys.executable)
    probe=subprocess.run([python,"-c","import sys,cv2,numpy,json;print(json.dumps([sys.version.split()[0],cv2.__version__,numpy.__version__]))"],capture_output=True,text=True,timeout=60)
    if probe.returncode:
        raise Unavailable("Original verifier requires OpenCV and NumPy in agentic_python")
    versions=json.loads(probe.stdout)
    if not versions[1].startswith("4.13.") or int(versions[2].split(".")[0])>=3:
        raise Unavailable("Original verifier requires OpenCV 4.13.x and NumPy <3")
    save(target/"verifier-runtime.json",{"python":versions[0],"opencv":versions[1],"numpy":versions[2],
         "python_matches_original_3_12":versions[0].startswith("3.12."),"verifier_sha256":pins[script_rel]})
    out = target/"reward.json"
    cmd = [python,str(verifier),"--solution",str(sidecars["solution.json"]),"--solution-mp4",str(candidate),"--materials-dir",str(materials),"--reward-json",str(out),"--reward-txt",str(target/"reward.txt")]
    result = subprocess.run(cmd,cwd=verifier.parent,capture_output=True,timeout=1800)
    (target/"verifier.log").write_bytes(result.stdout+result.stderr)
    if result.returncode:
        raise RuntimeError("Native verifier exited "+str(result.returncode))
    score = read(out).get("reward")
    if type(score) not in (int,float) or not math.isfinite(score):
        raise ProtocolError("No finite native reward")
    return {"reward":score}
