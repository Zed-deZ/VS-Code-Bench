import argparse
from collections import Counter, deque
import contextlib
import fcntl
import json
import multiprocessing
import os
from pathlib import Path
import sys
import time

from .clients import Api, setup
from .core import DATA, MODULES, VERSION, DeliveryUnknown, ProtocolError, Unavailable, catalog, config, digest, fingerprint, jsonl, read, save, safe_name, answer_mode
from .harness import cli_ready, execute
from .images import answer_image
from .resources import bind, fetch, versions
from .scoring import configured, evaluate
from .videos import answer_video, runtime_setup


def select_args(cmd):
    cmd.add_argument("--suite",choices=["sample","reference","full"])
    cmd.add_argument("--module",choices=MODULES)
    cmd.add_argument("--split")
    cmd.add_argument("--uid")
    cmd.add_argument("--uid-list",help="JSON array of exact UIDs, preserving its order")
    cmd.add_argument("--limit",type=int)


def rows(args):
    if getattr(args,"uid_list",None):
        if any((args.suite,args.module,args.split,args.uid,args.limit)):
            raise ValueError("--uid-list cannot be combined with other selection flags")
        wanted=read(Path(args.uid_list))
        if not isinstance(wanted,list) or not wanted or not all(isinstance(u,str) for u in wanted) or len(wanted)!=len(set(wanted)):
            raise ValueError("--uid-list must be a nonempty array of distinct UIDs")
        lookup={r["uid"]:r for r in catalog("full")}
        if any(u not in lookup for u in wanted):
            raise ValueError("Unknown UID in --uid-list")
        return [lookup[u] for u in wanted]
    if not any((args.suite,args.module,args.uid)):
        raise ValueError("Select a suite, module or UID explicitly")
    return catalog(args.suite or "full",args.module,args.split,args.uid,args.limit)


@contextlib.contextmanager
def locked(path):
    path.mkdir(parents=True,exist_ok=True)
    with (path/".lock").open("a+") as stream:
        try:
            fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Run already active") from exc
        yield


def case_dir(root,uid):
    return root/"cases"/fingerprint(uid)


def case(cfg,row,root,client,track):
    folder = case_dir(root,row["uid"])
    result = {"uid":row["uid"],"track":track,"client":client}
    api = None
    try:
        bound = bind(cfg,row,folder/"inputs")
        save(folder/"public-inputs.json",bound)
        api = Api(cfg["api"],folder,strict=track=="single-turn") if client=="api" else None
        if row["module"]=="image":
            def complete(content):
                if api:
                    return api.ask([{"role":"user","content":content}])["content"]
                return execute(client,cfg[client],folder,content)
            path = answer_image(cfg,row,bound,folder,track,complete)
        else:
            path = answer_video(cfg,row,bound,folder,track,client,api)
        path = path.resolve(strict=True)
        if not path.is_relative_to(folder):
            raise ProtocolError("Output outside case directory")
        if track=="single-turn" and (not api or api.calls!=1 or api.tools_used):
            raise ProtocolError("Insufficient single-turn evidence")
        sidecar = path.parent/"solution.json"
        if row["module"]=="video-editing" and sidecar.is_file():
            if not sidecar.resolve().is_relative_to(folder):
                raise ProtocolError("Sidecar outside case directory")
            result["attachments"]={"solution.json":{"artifact":str(sidecar.relative_to(root)),"sha256":digest(sidecar)}}
        result.update(status="completed",artifact=str(path.relative_to(root)),sha256=digest(path),strict_request_verified=track=="single-turn",
                      dispatch_evidence=cfg.get("api",{}).get("endpoint_kind","unverified") if track=="single-turn" else "harness",
                      strict_certified=track=="single-turn" and cfg.get("api",{}).get("endpoint_kind")=="provider")
    except DeliveryUnknown as exc:
        result.update(status="delivery_unknown",reason=str(exc))
    except (Unavailable,FileNotFoundError,ModuleNotFoundError) as exc:
        result.update(status="blocked_dependency",reason=str(exc))
    except Exception as exc:
        result.update(status="failed",reason=f"{type(exc).__name__}: {exc}")
    lifecycle = folder/"artifact-lifecycle.json"
    if lifecycle.is_file():
        try:
            evidence = read(lifecycle)
            result.update(artifact_status=evidence["artifact_status"],author_finish_status=evidence["author_finish_status"],
                          cli_status=evidence["cli_status"],failure_origin=evidence.get("failure_origin"),artifact_lifecycle=str(lifecycle.relative_to(root)),
                          artifact_lifecycle_sha256=digest(lifecycle))
            if result["status"]!="completed" and evidence["artifact_status"]=="verified":
                path = Path(evidence["artifact"]).resolve(strict=True)
                if not path.is_relative_to(folder.resolve()) or digest(path)!=evidence["sha256"]:
                    raise ProtocolError("Retained candidate changed or escaped its case")
                retained = {"artifact":str(path.relative_to(root)),"sha256":evidence["sha256"],
                            "last_submission_id":evidence["last_submission_id"],"eligible_for_automatic_scoring":False}
                attachments = {}
                for name,meta in evidence.get("attachments",{}).items():
                    item = Path(meta["artifact"]).resolve(strict=True)
                    if not item.is_relative_to(folder.resolve()) or digest(item)!=meta["sha256"]:
                        raise ProtocolError("Retained attachment changed or escaped its case")
                    attachments[name] = {"artifact":str(item.relative_to(root)),"sha256":meta["sha256"]}
                if attachments:
                    retained["attachments"] = attachments
                result["retained_artifact"] = retained
        except (OSError,ValueError,KeyError) as exc:
            result["lifecycle_readback_error"] = f"{type(exc).__name__}: {exc}"
    if api:
        result.update(author_dispatches=api.calls,model_tool_calls=api.tools_used)
    save(folder/"result.json",result)


def process_birth(pid):
    try:
        return (Path("/proc")/str(pid)/"stat").read_text().rsplit(")",1)[1].split()[19]
    except (OSError,IndexError):
        return None


def records(root,selected):
    if (root/"run.json").exists() and read(root/"run.json").get("staged_protocol"):
        from .stages import records as staged_records
        return staged_records(root,selected)
    out = []
    for row in selected:
        folder = case_dir(root,row["uid"])
        if (folder/"result.json").exists():
            out.append(read(folder/"result.json"))
        else:
            state="pending"
            if (folder/"started.json").exists():
                state="interrupted_unknown"
                try:
                    owner=read(folder/"started.json")
                    if owner.get("controller_birth") and process_birth(owner["controller_pid"])==owner["controller_birth"]:
                        state="running"
                except (OSError,ValueError,KeyError):
                    pass
            out.append({"uid":row["uid"],"status":state})
    return out


def run(cfg,args):
    args.track = answer_mode(args.track)
    selected = rows(args)
    root = Path(cfg["output"])/safe_name(args.run_id)
    if args.client!="api" and args.track=="single-turn":
        raise Unavailable("CLI transports do not prove exactly one underlying dispatch. Use --mode tool-assisted or --client api.")
    staged = args.track=="single-turn" and args.client=="api" and all(r["module"].startswith("video") for r in selected)
    case_workers = case_worker_count(cfg,args,selected,staged)
    if not staged and (getattr(args,"stage","all")!="all" or getattr(args,"workers",1)!=1):
        raise ProtocolError("Separate stages and parallel workers currently support single-turn API video runs")
    if staged and args.stage=="answer" and args.score:
        raise ProtocolError("Scoring requires rendering; omit --score for answer collection")
    opts = cfg.get(args.client,{})
    if args.client=="api":
        setup(opts)
    else:
        cli_ready(opts,args.client)
    modules = {r["module"] for r in selected if r["source"]!="sample-pixels"}
    selected_video_modules = sorted(m for m in modules if m.startswith("video"))
    if selected_video_modules:
        modules.add("video-generation")
    package_versions = versions(cfg,modules)
    video_conditions = {m:runtime_setup(cfg,m,args.track,args.client)[1] for m in selected_video_modules}
    header = {"version":VERSION,"client":args.client,"track":args.track,"client_config":opts,"video_config":cfg.get("video",{}),
              "selection":[r["uid"] for r in selected],"catalog_sha256":digest(DATA/"catalog.jsonl"),"packages":package_versions,
              "code":{p.name:digest(p) for p in sorted(DATA.parent.glob("*.py"))}}
    if not staged:
        header["case_workers"] = case_workers
    if video_conditions:
        header["video_conditions"] = video_conditions
    if args.client=="api":
        header["resolved_endpoint"] = setup(opts)[0]
    if opts.get("chat_api"):
        endpoint_opts = dict(opts["chat_api"],model=opts["model"])
        header["cli_upstream_endpoint"] = setup(endpoint_opts)[0]
    if staged:
        from .stages import PROTOCOL
        header["staged_protocol"] = PROTOCOL
        # No key values: API authentication uses environment variable names only.
        header["stage_config"] = json.loads(json.dumps(
            {k:cfg[k] for k in ("_base","packages","video","api") if k in cfg}, default=str))
    with locked(root):
        if (root/"run.json").exists():
            if read(root/"run.json")!=header:
                raise ProtocolError("Run ID already bound to different inputs, code or configuration")
        else:
            save(root/"selection.json",selected)
            save(root/"run.json",header)
        if staged:
            pass
        else:
            return run_legacy_cases(cfg,args,selected,root)
    from .stages import queue
    results = queue(cfg,selected,root,"answer",args.workers)
    if args.stage=="all":
        results = queue(cfg,selected,root,"render",args.render_workers)
    score_report = evaluate(cfg,selected,results,root,root) if args.score else None
    print(json.dumps(dict(Counter(p["status"] for p in results))))
    accepted = {"render_pending"} if args.stage=="answer" else {"completed"}
    return 2 if any(p["status"] not in accepted for p in results) else (3 if score_report and any(r["status"]!="scored" for r in score_report["results"]) else 0)


def case_worker_count(cfg,args,selected,staged=False):
    count = getattr(args,"case_workers",1)
    if isinstance(count,bool) or not isinstance(count,int) or count<1:
        raise ProtocolError("case-workers must be a positive integer")
    if count>1:
        if staged or args.track!="tool-assisted" or not all(row["module"].startswith("video") for row in selected):
            raise ProtocolError("Parallel cases require tool-assisted video selection")
        pool = cfg.get("video",{}).get("render_pool",{})
        slots = pool.get("slots")
        if not pool.get("directory") or isinstance(slots,bool) or not isinstance(slots,int) or slots<1:
            raise ProtocolError("Parallel cases require a shared video.render_pool directory and positive integer slots")
    return count


def run_legacy_cases(cfg,args,selected,root):
    limit = case_worker_count(cfg,args,selected)
    waiting, active = deque(selected), []
    while waiting or active:
        remaining = []
        for worker,row in active:
            if worker.is_alive():
                remaining.append((worker,row))
            else:
                worker.join()
                print(row["uid"],records(root,[row])[0]["status"],flush=True)
        active = remaining
        if any((root/name).exists() for name in ("STOP","OPERATOR_STOP")):
            waiting.clear()
        while waiting and len(active)<limit:
            row = waiting.popleft()
            folder = case_dir(root,row["uid"])
            folder.mkdir(parents=True,exist_ok=True)
            if (folder/"started.json").exists():
                continue
            with (folder/"started.json").open("x") as stream:
                json.dump({"uid":row["uid"],"controller_pid":os.getpid(),"controller_birth":process_birth(os.getpid())},stream)
            worker = multiprocessing.get_context("fork").Process(target=case,args=(cfg,row,root,args.client,args.track))
            worker.start()
            active.append((worker,row))
        if active:
            time.sleep(0.05)
    results = records(root,selected)
    text = "".join(json.dumps(p)+"\n" for p in results)
    temp = root/"predictions.tmp"
    temp.write_text(text)
    temp.replace(root/"predictions.jsonl")
    score_report = evaluate(cfg,selected,results,root,root) if args.score else None
    print(json.dumps(dict(Counter(p["status"] for p in results))))
    if any(p["status"]!="completed" for p in results):
        return 2
    return 3 if score_report and any(r["status"]!="scored" for r in score_report["results"]) else 0



def render(cfg,args):
    from .stages import PROTOCOL, queue
    root = Path(cfg["output"])/safe_name(args.run)
    header = read(root/"run.json")
    if header.get("staged_protocol")!=PROTOCOL:
        raise ProtocolError("This run has no supported staged answers")
    current = {p.name:digest(p) for p in sorted(DATA.parent.glob("*.py"))}
    if header["code"]!=current or header["version"]!=VERSION:
        raise ProtocolError("Use the frozen runner version that collected these answers")
    frozen = dict(header["stage_config"])
    frozen["_base"] = Path(frozen["_base"])
    selected = read(root/"selection.json")
    if header["selection"]!=[r["uid"] for r in selected]:
        raise ProtocolError("Selection changed")
    modules = {r["module"] for r in selected}|{"video-generation"}
    if header["packages"]!=versions(frozen,modules):
        raise ProtocolError("Original package changed after answering")
    for module, expected in header["video_conditions"].items():
        if runtime_setup(frozen,module,"single-turn","api")[1]!=expected:
            raise ProtocolError("Render runtime changed after answering")
    results = queue(frozen,selected,root,"render",args.workers)
    print(json.dumps(dict(Counter(p["status"] for p in results))))
    return 0 if all(p["status"]=="completed" for p in results) else 2


def score(cfg,args):
    if args.run:
        root = Path(cfg["output"])/safe_name(args.run)
        if not (root/"run.json").exists():
            raise ValueError("Unknown run")
        with locked(root):
            selected = read(root/"selection.json")
            return evaluate(cfg,selected,records(root,selected),root,root)
    file = Path(args.predictions).resolve()
    selected = catalog(args.suite or "full")
    predictions = jsonl(file)
    if not args.suite:
        ids = {p["uid"] for p in predictions}
        selected = [r for r in selected+catalog("sample") if r["uid"] in ids]
    if not predictions and not args.suite:
        raise ValueError("An empty manifest needs an explicit suite")
    root = Path(args.out or (str(file)+".evaluation")).resolve()
    if (root/"run.json").exists():
        raise ProtocolError("External scores need a separate output directory")
    with locked(root):
        save(root/"provenance.json",{"origin":"external","track":"unverified","predictions_sha256":digest(file)})
        return evaluate(cfg,selected,predictions,file.parent,root)


def doctor(cfg,verify=False):
    result = {"version":VERSION,"clients":{},"packages":{},"sources":{},"suites":{}}
    for name in ("api","codex","claude"):
        try:
            setup(cfg.get(name,{})) if name=="api" else cli_ready(cfg.get(name,{}),name)
            message = "configured (no paid dispatch)"
        except Unavailable as exc:
            message = str(exc)
        result["clients"][name] = {"status":message,"modes":["single-turn","tool-assisted"] if name=="api" else ["tool-assisted"]}
    for suite in ("sample","reference","full"):
        result["suites"][suite] = len(catalog(suite))
    for module in MODULES:
        try:
            versions(cfg,{module})
            message = "package present"
            if module.startswith("video"):
                for client in ("api","codex","claude"):
                    _,condition = runtime_setup(cfg,module,"tool-assisted",client)
                    result.setdefault("video_"+client,{})[module] = condition
        except (OSError,ValueError,Unavailable) as exc:
            message = str(exc)
        result["packages"][module] = message
    from .dependencies import image_dependencies, video_dependencies
    result["render_dependencies"]={"image":image_dependencies(cfg)}
    try:
        runtime,_=runtime_setup(cfg,"video-generation","single-turn","api")
        result["render_dependencies"]["video"]=video_dependencies(runtime)
    except (OSError,ValueError,Unavailable) as exc:
        result["render_dependencies"]["video"]={"status":"unavailable","reason":str(exc)}
    for r in catalog():
        key = r["module"]+"/"+r["source"]
        if key not in result["sources"]:
            result["sources"][key] = configured(cfg,r)
    if verify:
        import tempfile
        counts, errors = Counter(), []
        with tempfile.TemporaryDirectory(prefix="vcb-audit-") as tmp:
            for row in catalog():
                try:
                    bind(cfg,row,Path(tmp))
                    counts[row["module"]] += 1
                except (OSError,ValueError,RuntimeError,StopIteration) as exc:
                    errors.append({"uid":row["uid"],"reason":str(exc)})
        result["input_audit"] = {"verified":dict(counts),"errors":errors}
    return result


def inspect_run(cfg,args):
    """Read existing evidence only. Never claim, resume, execute, or regenerate."""
    root = Path(cfg["output"])/safe_name(args.run)
    selected = read(root/"selection.json")
    if getattr(args,"uid",None):
        selected = [row for row in selected if row["uid"]==args.uid]
        if not selected:
            raise ValueError("UID is not selected in this run")
    cases = []
    for row in selected:
        folder = case_dir(root,row["uid"])
        item = {"uid":row["uid"],"directory":str(folder),"result":records(root,[row])[0],"lifecycles":[],"tool_calls":[]}
        for path in (folder/"artifact-lifecycle.json",folder/"render/artifact-lifecycle.json"):
            if path.is_file():
                item["lifecycles"].append({"path":str(path),"sha256":digest(path),"record":read(path)})
        for path in sorted(folder.glob("harness-*/tool-calls/*/status.json")):
            call = {"status_path":str(path),"status":read(path)}
            for name in ("request.json","response.json","events.jsonl"):
                evidence = path.parent/name
                if evidence.is_file():
                    call[name] = {"path":str(evidence),"sha256":digest(evidence)}
            item["tool_calls"].append(call)
        cases.append(item)
    return {"run":args.run,"read_only":True,"cases":cases}


def main(configure=None):
    if len(sys.argv)>1 and sys.argv[1]=='video-repair':
        from .repair.cli import main as repair_main
        return repair_main(sys.argv[2:])
    parser = argparse.ArgumentParser(prog="vcbench")
    cmds = parser.add_subparsers(dest="action",required=True)
    cmds.add_parser("video-repair",help="Uniform video technical repair; use video-repair --help")
    for name in ("doctor","list","run","score","report","smoke","fetch","render","inspect"):
        cmd = cmds.add_parser(name)
        cmd.add_argument("--config",default="model.toml")
        if name=="doctor":
            cmd.add_argument("--verify-inputs",action="store_true")
        if name in ("list","run"):
            select_args(cmd)
        if name=="run":
            mode = cmd.add_mutually_exclusive_group(required=True)
            mode.add_argument("--mode",dest="track",type=answer_mode,choices=["single-turn","tool-assisted"],
                              help="single reply or benchmark tools with execution feedback")
            mode.add_argument("--track",dest="track",type=answer_mode,choices=["single-turn","tool-assisted"],help=argparse.SUPPRESS)
            cmd.add_argument("--client",choices=["api","codex","claude"],required=True)
            cmd.add_argument("--run-id",required=True)
            cmd.add_argument("--score",action="store_true")
            cmd.add_argument("--stage",choices=["all","answer"],default="all")
            cmd.add_argument("--workers",type=int,default=1,help="Concurrent answer workers")
            cmd.add_argument("--render-workers",type=int,default=1,help="Concurrent render workers after answers")
            cmd.add_argument("--case-workers",type=int,default=1,help="Concurrent tool-assisted video cases; requires a shared render pool above one")
        if name=="render":
            cmd.add_argument("--run",required=True)
            cmd.add_argument("--workers",type=int,default=1)
        if name=="inspect":
            cmd.add_argument("--run",required=True)
            cmd.add_argument("--uid")
        if name=="report":
            cmd.add_argument("--run",required=True)
        if name=="score":
            grp = cmd.add_mutually_exclusive_group(required=True)
            grp.add_argument("--run")
            grp.add_argument("--predictions")
            cmd.add_argument("--out")
            cmd.add_argument("--suite",choices=["sample","reference","full"])
        if name=="fetch":
            cmd.add_argument("--destination",required=True)
    args = parser.parse_args()
    try:
        cfg = config(args.config)
        if configure is not None:
            configure(cfg,args)
        if args.action=="run":
            return run(cfg,args)
        if args.action=="render":
            return render(cfg,args)
        if args.action=="list":
            for r in rows(args):
                print(r["uid"],r["source"],",".join(r["splits"]),sep="\t")
            return 0
        if args.action=="inspect":
            result = inspect_run(cfg,args)
        elif args.action=="doctor":
            result = doctor(cfg,args.verify_inputs)
        elif args.action=="score":
            score_report = score(cfg,args)
            print(json.dumps(score_report["by_source"],indent=2))
            return int(any(r["status"]!="scored" for r in score_report["results"]))*3
        elif args.action=="fetch":
            result = {"archive":str(fetch(args.destination))}
        elif args.action=="smoke":
            from .smoke import smoke
            result = smoke(cfg)
        else:
            root = Path(cfg["output"])/safe_name(args.run)
            h = read(root/"run.json")
            rec = records(root,read(root/"selection.json"))
            scores = read(root/"scores.json") if (root/"scores.json").is_file() else {}
            result = {"run":args.run,"client":h["client"],"mode":answer_mode(h["track"]),"model":h["client_config"].get("model"),
                      "outcomes":dict(Counter(p["status"] for p in rec)),"strict_certified_cases":sum(r.get("strict_certified",False) for r in rec),"scores":scores.get("by_source"),"metric_coverage":scores.get("metric_coverage"),"predictions":str(root/"predictions.jsonl"),"author_dispatches":sum(r.get("author_dispatches",0) for r in rec) if h["client"]=="api" else None}
        print(json.dumps(result,indent=2,ensure_ascii=False))
        return 0
    except (ValueError,OSError,RuntimeError,KeyError) as exc:
        print(f"vcbench: {exc}",file=sys.stderr)
        return 2

if __name__=="__main__":
    sys.exit(main())
