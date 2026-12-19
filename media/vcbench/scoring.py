"""Independent evaluator. Prediction manifests never authenticate an author's protocol."""
import json
import math
import os
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from PIL import Image

from .core import Unavailable, ProtocolError, catalog, digest, fingerprint, jsonl, mounted, read, save
from .resources import image_package, image_row

EDIT_DOCS = dict(zip(("Agentic-VBench","AVE-Compass","BeyondMasks","CoVEBench","FiVE-Bench","IVEBench","OmniEdit-Bench","OpenVE-Bench","VACE-Benchmark","ViTeX-Bench"),
                     ("agentic","ave","beyondmasks","cove","five","ive","omniedit","openve","vace","vitex")))


def configured(cfg, row):
    key = row["module"]+"/"+row["source"]
    ext = cfg.get("scorers",{}).get(key)
    if ext:
        path = (cfg["_base"]/ext["program"]).resolve()
        if not path.is_file() or digest(path)!=ext.get("sha256"):
            return "configured source program missing or hash mismatch"
        return "pinned scoring entry present; per-task references checked at scoring"
    if row["source"]=="sample-pixels":
        return "bundled sample pixel metric"
    try:
        root = mounted(cfg,row["module"])
    except Unavailable as exc:
        return str(exc)
    if row["module"]=="video-editing":
        if row["source"]=="Agentic-VBench" and all(cfg.get("scoring",{}).get(k) for k in ("agentic_pins","agentic_root")):
            return "Assembly and Sequencing verifier configured; individual pins, sidecars and references checked per UID"
        doc = root/"prompt/evaluation"/(EDIT_DOCS[row["source"]]+".md")
        return f"Source program, weights or private bindings required; protocol {doc.name}"
    if row["module"]=="video-generation":
        value=cfg.get("scoring",{}).get("generation_config")
        if not value or not (cfg["_base"]/value).is_file():
            return "Missing original evaluator deployment config: [scoring].generation_config"
        try:
            sys.path.insert(0,str(root))
            from eval.runner import readiness
            bindings=read(root/"eval/mappings/native-bindings.json")["tasks"]
            issues=readiness(root,[b for b in bindings if b["benchmark"]==row["source"]],(cfg["_base"]/value).resolve()).get("issues",[])
            return "; ".join(map(str,issues)) if issues else "source-native dependencies present"
        except (ImportError,OSError,KeyError,ValueError,RuntimeError) as exc:
            return f"Native evaluator preflight: {exc}"
    if row["source"]=="paintbench":
        return "Bundled image scorer; requires reference images and PaintBench dependencies"
    if row["source"] in {"geneval2","genai_bench","qwen_image_bench"}:
        return "specialized entry configured; evaluator checks original weights/service" if cfg.get("specialized",{}).get(row["source"]) else "missing original specialized evaluator configuration"
    from .clients import setup
    try:
        setup(cfg.get("judge",{}))
        return "original source judge configured; references checked per case"
    except Unavailable as exc:
        return "original source judge: "+str(exc)


def adapter(cfg, row, candidate, target, sidecars):
    sys.dont_write_bytecode = True
    key = row["module"]+"/"+row["source"]
    ext = cfg.get("scorers",{}).get(key)
    if ext:
        binary = (cfg["_base"]/ext["program"]).resolve()
        if not binary.is_file() or digest(binary)!=ext["sha256"]:
            raise Unavailable("Pinned scoring wrapper unavailable or changed")
        packet = {"uid":row["uid"],"source":row["source"],"artifact":str(candidate),"sha256":digest(candidate),
                  "attachments":{k:str(v) for k,v in sidecars.items()},"package":str(mounted(cfg,row["module"]))}
        save(target/"request.json",packet)
        cmd = [str(binary),str(target/"request.json")]
        if binary.suffix==".py":
            cmd.insert(0,sys.executable)
        proc = subprocess.run(cmd,cwd=target,capture_output=True,timeout=ext.get("timeout",1800))
        (target/"stdout").write_bytes(proc.stdout)
        (target/"stderr").write_bytes(proc.stderr)
        if proc.returncode:
            raise RuntimeError(f"Pinned evaluator exited {proc.returncode}")
        result = json.loads(proc.stdout)
        if result.get("uid")!=row["uid"] or result.get("sha256")!=packet["sha256"]:
            raise ProtocolError("Unbound native evaluation result")
        if result.get("status")=="unavailable":
            raise Unavailable(result["reason"])
        if result.get("status")!="scored" or not result.get("metrics"):
            raise ProtocolError("Evaluator produced no native metrics")
        return result["metrics"]
    if row["source"]=="sample-pixels":
        with Image.open(candidate) as im:
            if im.size!=(64,64):
                raise ProtocolError("Invalid sample candidate size")
            pixels = list(im.convert("RGB").getdata())
        return {"sample_blue_pixel_fraction":sum(p==(0,0,255) for p in pixels)/len(pixels)}
    if row["module"]=="image":
        hub = image_package(cfg)
        sys.path.insert(0,str(hub/"private_code"))
        import score_batch
        t = image_row(cfg,row)
        for key in ("source","reference_image"):
            path = t["evaluation_only"].get(key)
            if path:
                t["evaluation_only"][key] = str((hub/path).resolve())
        t["input_images"] = [str((hub/path).resolve()) for path in t["input_images"]]
        manifest = target/"original-case.jsonl"
        manifest.write_text(json.dumps(t)+"\n")
        if row["source"] in {"geneval2","genai_bench","qwen_image_bench"}:
            from .source_adapters import specialized
            return specialized(cfg,row,manifest,candidate,target,hub)
        judge = None
        if row["source"]!="paintbench":
            opts = cfg.get("judge")
            from inspect import signature
            required_judge = signature(score_batch.run).parameters["judge_id"].default
            if not isinstance(required_judge,str) or not opts or opts.get("model")!=required_judge:
                raise Unavailable(f"Original image scoring profile requires [judge].model = {required_judge} and its credentials")
            from .clients import Api
            client = Api(opts,target/"judge")
            judge = lambda messages: client.ask(messages)["content"]
        report = score_batch.run(manifest,{row["id"]:str(candidate)},target/"native",judge=judge,judge_id=cfg["judge"]["model"] if judge else "not_applicable_official_pixel_metrics")
        raw = list((target/"native/cases").glob("*/result.json"))
        if not raw:
            raise RuntimeError("Original scorer returned no result: "+str(report.get("errors",{})))
        result = read(raw[0])
        return result.get("metrics") or result.get("stats") or result
    if row["module"]=="video-generation":
        root = mounted(cfg,row["module"])
        value = cfg.get("scoring",{}).get("generation_config")
        if not value:
            raise Unavailable(configured(cfg,row))
        sys.path.insert(0,str(root))
        from eval.runner import score_all
        binding = next(b for b in read(root/"eval/mappings/native-bindings.json")["tasks"] if b["task_id"]==row["id"])
        if binding["samples"]!=1:
            raise Unavailable(f"Original metric requires {binding['samples']} distinct samples")
        task = next(t for t in jsonl(root/"data/main/tasks.jsonl") if t["task_id"]==row["id"])
        save(target/"native-bindings.json",[binding])
        save(target/"coordinator-tasks.json",[task])
        rows = [dict(parent_task_id=row["id"],benchmark=binding["benchmark"],available=True,video=str(candidate),sha256=digest(candidate),sample=0,id=row["id"]+"--s00",bytes=candidate.stat().st_size)]
        score_all(root,target,(cfg["_base"]/value).resolve(),rows,cfg.get("scoring",{}).get("gpu","0"),task_ids=[row["id"]])
        status = read(target/"evaluation"/binding["benchmark"]/"status.json")
        if status["status"]=="blocked":
            raise Unavailable(status.get("error","Source dependencies unavailable"))
        if status["status"]!="completed" or status.get("raw_result") is None:
            raise RuntimeError("Native evaluator: "+status["status"])
        result = status["raw_result"]
        if isinstance(result,dict):
            return result
        from .core import inside
        raw=inside(target,result)
        if digest(raw)!=status.get("results_sha256"):
            raise ProtocolError("Native score checksum mismatch")
        return read(raw)
    if row["source"]=="Agentic-VBench":
        from .source_adapters import agentic
        return agentic(cfg,row,candidate,target,sidecars)
    raise Unavailable(configured(cfg,row))


def evaluate(cfg, rows, predictions, base, output):
    allowed = {r["uid"]:r for r in rows}
    items = {}
    for p in predictions:
        uid = p["uid"]
        if uid not in allowed or uid in items:
            raise ProtocolError(f"Unselected or duplicate prediction: {uid}")
        items[uid] = p
    results = []
    official_groups = defaultdict(list)
    counts = defaultdict(Counter)
    for uid,row in allowed.items():
        key = row["module"]+"/"+row["source"]
        counts[key]["expected"] += 1
        result = {"uid":uid,"source":key}
        p = items.get(uid,{})
        try:
            if not p.get("artifact"):
                result.update(status="no_candidate",reason=p.get("reason",p.get("status","missing prediction")))
            else:
                path = (base/p["artifact"]).resolve(strict=True)
                if digest(path)!=p.get("sha256"):
                    raise ProtocolError("Missing or changed candidate hash")
                if row["module"]=="image":
                    with Image.open(path) as im:
                        if im.format!="PNG":
                            raise ProtocolError("Expected PNG")
                        im.verify()
                sidecars = {}
                for name, meta in p.get("attachments", {}).items():
                    if Path(name).name != name:
                        raise ProtocolError("Invalid sidecar name")
                    file = (base/meta["artifact"]).resolve(strict=True)
                    if digest(file)!=meta["sha256"]:
                        raise ProtocolError("Sidecar hash mismatch")
                    sidecars[name] = file
                target = output/"native"/fingerprint([uid,p["sha256"],p.get("attachments",{}),cfg.get("scorers",{}),cfg.get("scoring",{}),cfg.get("specialized",{}),cfg.get("judge",{})])
                target.mkdir(parents=True,exist_ok=True)
                result.update(status="scored",metrics=adapter(cfg,row,path,target,sidecars),sha256=p["sha256"])
                files=list((target/"native/cases").glob("*/result.json"))
                if row["module"]=="image" and len(files)==1:
                    official_groups[row["source"]].append(read(files[0]))
        except (Unavailable,ModuleNotFoundError,FileNotFoundError) as exc:
            result.update(status="unavailable",reason=str(exc))
        except Exception as exc:
            result.update(status="failed",reason=f"{type(exc).__name__}: {exc}")
        counts[key][result["status"]] += 1
        results.append(result)
    report = {"by_source":{k:{s:v.get(s,0) for s in ("expected","scored","failed","unavailable","no_candidate")} for k,v in counts.items()},"results":results}
    from .coverage import metric_coverage
    report["metric_coverage"] = metric_coverage(cfg,results)
    report["source_aggregates"] = {}
    if official_groups:
        import importlib
        from score_batch import ADAPTERS
        for source,raw in official_groups.items():
            cases=[image_row(cfg,r) for r in rows if r["module"]=="image" and r["source"]==source]
            try:
                adapter_module=importlib.import_module(ADAPTERS[source])
                if source=="paintbench":
                    agg=adapter_module.aggregate(raw,cases,"candidate",n_boot=0)
                elif source=="genpuzzle":
                    agg=adapter_module.aggregate(raw,cases)
                else:
                    agg=adapter_module.aggregate(raw,[r["case_id"] for r in cases])
                report["source_aggregates"][source]={"status":"computed","native":agg}
            except (ImportError,ValueError,OSError,TypeError) as exc:
                report["source_aggregates"][source]={"status":"unavailable","reason":str(exc)}
    save(output/"scores.json",report)
    return report
