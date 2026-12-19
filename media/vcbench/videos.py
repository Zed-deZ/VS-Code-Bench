"""One isolated native executor per task. Only the coordinator handles grader manifests."""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

from .core import ProtocolError, Unavailable, digest, mounted, read, save
from .video_runtime import effective_fonts
from .clients import picture
from .video_contract import editing_contract, generation_contract, single_turn_prompt
from .video_runtime import asset_route, online_generation, resolve_runtime


def link(target, path):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.symlink_to(target)


def runtime_setup(cfg,module,track,client):
    profile = ("full-online-8s-unlimited-v1" if online_generation(module,track,client)
               else "full-offline-8s-unlimited-v1")
    return resolve_runtime(cfg,profile)


def render_environment(runtime):
    note = "Video render environment: the render container has no network access."
    commands = runtime.get("commands", {})
    if commands.get("remotion_cli"):
        browser = commands.get("chrome") or runtime.get("environment", {}).get("BROWSER_EXECUTABLE")
        if browser:
            note += (f" If you use Remotion CLI, include --browser-executable={browser} as a single "
                     "argument to remotion render. This selects the installed browser; otherwise "
                     "Remotion may try to download a browser.")
    if runtime.get("packages"):
        note += "\nInstalled packages (only these versions are asserted): " + json.dumps(runtime["packages"],sort_keys=True)
    if runtime.get("commands"):
        note += "\nRegistered executables: " + json.dumps(runtime["commands"],sort_keys=True)
    note += "\nContainer resource limits: " + json.dumps(runtime.get("limits",{}),sort_keys=True)
    note += "\nGPU access is not enabled by this executor. Use CPU rendering; host hardware labels do not grant GPU access."
    fonts, _ = effective_fonts(runtime)
    if fonts:
        # Give verified choices without copying a font database into every prompt.
        preferred = [f for f in fonts if any(k in f["path"] for k in
                     ("NotoSansCJK-Regular", "DejaVuSans.ttf", "DejaVuSerif.ttf",
                      "DejaVuSansMono.ttf", "NotoColorEmoji.ttf"))]
        choices = preferred or sorted(fonts,key=lambda f:f["path"])[:6]
        note += "\nVerified installed font choices: " + json.dumps(
            [{"family":f["family"],"path":f["path"]} for f in choices],ensure_ascii=False)
        note += "\nInstalled fonts are runtime dependencies, not registered input assets. Do not invent asset IDs for them. Glyph coverage is not exhaustively certified."
    else:
        note += "\nNo verified font-path inventory is supplied for this runtime; do not assume a named font path exists."
    if runtime.get("author_notes"):
        note += "\n" + runtime["author_notes"]
    note += "\n\n" + (Path(__file__).parent/"data/video-interfaces.md").read_text(encoding="utf-8")
    return note


def public_media(path,ffprobe):
    import mimetypes
    kind = (mimetypes.guess_type(path.name)[0] or "").split("/")[0]
    if kind not in ("video","image"):
        return {"kind":"text"}
    if kind=="image":
        from PIL import Image
        with Image.open(path) as im:
            return {"kind":"image","width":im.width,"height":im.height}
    cmd = [ffprobe,"-v","error","-count_frames","-show_streams","-show_format","-of","json",str(path)]
    data = json.loads(subprocess.check_output(cmd,timeout=120))
    vid = next(s for s in data["streams"] if s["codec_type"]=="video")
    return dict(kind=kind,width=vid["width"],height=vid["height"],fps=vid["r_frame_rate"],avg_frame_rate=vid["avg_frame_rate"],
                time_base=vid["time_base"],frames=int(vid["nb_read_frames"]),duration=float(vid.get("duration",data["format"]["duration"])),
                codec=vid["codec_name"],pixel_format=vid["pix_fmt"],has_audio=any(s["codec_type"]=="audio" for s in data["streams"]))


class Session:
    def __init__(self,cfg,row,bound,directory,client,track="tool-assisted",run_root=None):
        root = directory/"execution"
        root.mkdir()
        (root/"build").mkdir()
        sys.dont_write_bytecode = True
        orig = mounted(cfg,"video-generation")
        self.online_assets = online_generation(row["module"],track,client)
        runtime,condition = runtime_setup(cfg,row["module"],track,client)
        self.render_environment = render_environment(runtime)
        frozen = (run_root or directory.parent.parent)/"run.json"
        if frozen.is_file() and read(frozen)["video_conditions"][row["module"]]!=condition:
            raise ProtocolError("Video runtime or author profile changed after selection")
        save(root/"condition.json",condition)
        for name in ("ffmpeg","ffprobe"):
            value = cfg.get("video",{}).get(name,name)
            binary = shutil.which(value)
            if not binary:
                raise Unavailable("Host binary missing: "+name)
            link(Path(binary).resolve(),root/"bin"/name)
        for name in ("executor","retrieval","author","model_client","provider_transport","prompt_builder"):
            link(orig/"generation"/(name+".py"),root/"source"/(name+".py"))
        link(orig,root/"original-generation")
        docs = root/"source/runtime-docs"
        docs.mkdir()
        # Public environment documentation is shared across modules and clients.
        # Keep source protocol files immutable; deploy the verified Linux interfaces.
        (docs/"environment.md").write_text(self.render_environment,encoding="utf-8")
        (docs/"interfaces.md").write_text((Path(__file__).parent/"data/video-interfaces.md").read_text(encoding="utf-8"),encoding="utf-8")
        save(root/"runtime.json",runtime)
        os.environ.update(VCBENCH_CASE_RUNTIME=str(root),VCBENCH_MODEL=cfg[client]["model"],VCBENCH_EFFORT=cfg[client].get("effort","provider-default"))
        from . import executor_binding as binding
        from prompt_builder import resolve
        experiment = resolve(orig,condition["profile"])
        save(root/"generation-experiment.json",experiment)
        if row["module"] == "video-generation":
            sys.path.insert(0,str(orig))
            from eval.mappings.build_bindings import public_case
            task = public_case({"task_id":row["id"],"prompt":bound["instruction"]},{},0)
            record = {"kind":"generation","task":task}
        else:
            editing = mounted(cfg,"video-editing")
            link(editing/"prompt",root/"editing-prompts")
            experiment = resolve(orig,"full-offline-8s-unlimited-v1")
            save(root/"editing-deployment.json",experiment)
            meta,inputs = {},[]
            for n,(a,desc) in enumerate(zip(bound["assets"],row["inputs"])):
                src = Path(a["path"])
                name = Path(desc["path"]).name
                dest = root/"public-inputs"/name
                if dest.exists():
                    raise ProtocolError("Conflicting public input basenames")
                link(src,dest)
                meta[name] = public_media(src,str(root/"bin/ffprobe"))
                inputs.append(dict(path=str(dest),sha256=a["sha256"],role=a["role"],asset_id=f"input-{n:02d}",original_archive_path=desc["path"]))
            save(root/"infrastructure/media-metadata.json",meta)
            binding.META = meta
            record = {"kind":"editing","task":{"sample_id":row["id"],"instruction":bound["instruction"],"operation_keys":bound.get("operations",[]),"inputs":inputs}}
        if track=="single-turn":
            self.single_turn_rules = (generation_contract(orig,experiment) if row["module"]=="video-generation"
                                      else editing_contract(editing))
        save(root/"tasks.json",record)
        self.author = binding.make_author(record,root/"case")
        if self.online_assets:
            if self.author.network_track!="online-assets" or not {"search_assets","download_asset"} <= {t["name"] for t in self.author.tools}:
                raise ProtocolError("The benchmark asset tools were not enabled")
            opener = asset_route(cfg)
            if opener is not None:
                self.author.media.opener = opener
        self.tools = self.author.tools
        if self.author.profile.get("profile_id")!="author-unlimited-v1":
            raise Unavailable("This adapter requires the original unlimited author profile; a limited profile needs its own token and wall-clock enforcement")
        self.directory = directory
        self.cfg, self.track = cfg, track
        self.calls = 0
        self.prompt = self.author.prompt()

    def invoke(self,name,args):
        # Staged single-turn rendering already owns its outer shared permit.
        # Tool-assisted preparation and submission use exactly the same pool.
        permit = contextlib.nullcontext()
        if getattr(self,"track",None)=="tool-assisted" and name in ("run_preparation","submit"):
            from .stages import render_permit
            permit = render_permit(self.cfg,self.directory)
        with permit:
            return self._invoke(name,args)

    def _invoke(self,name,args):
        if self.author.finished:
            raise ProtocolError("Tool call after finish")
        if self.author.terminal_reason or self.author.remaining()<=0:
            raise ProtocolError("Native author budget exhausted")
        self.calls += 1
        trace = self.directory/f"tool-{self.calls:04d}"
        save(trace.with_suffix(".request.json"),{"name":name,"arguments":args})
        if self.online_assets and name in ("search_assets","download_asset"):
            try:
                result,observations = self.author.invoke(name,args)
                if name=="search_assets":
                    raw = read(self.author.media.root/f"search-{self.author.media.search_count-1:02d}.raw.json")
                    if "error" in raw:
                        raise ProtocolError("Commons API error: "+str(raw["error"].get("code","unknown")))
            except Exception as exc:
                # Keep asset failure observable to the native author; no automatic replay.
                result,observations = {"error_type":type(exc).__name__,"error":str(exc)},[]
        else:
            result,observations = self.author.invoke(name,args)
        from model_client import Transport
        class Redactor:
            root=self.directory
            sanitize_outbound=Transport.sanitize_outbound
        visible=Redactor().sanitize_outbound(result)
        self.author.state["tool_calls"].append({"tool":name,"arguments_sha256":digest(trace.with_suffix(".request.json"))})
        if observations:
            if name=="submit" and hasattr(self.author,"feedback_text"):
                preface=self.author.feedback_text(visible)
            elif name=="submit" and self.author.experiment["experiment"]["feedback_mode"]=="visual-and-execution":
                from prompt_builder import feedback_text
                preface=feedback_text(self.author.experiment,self.author.prompt_modules,visible)
            else:
                preface="Actual observations from the tool execution, with source timestamps."
            observations=[{"type":"input_text","text":preface},*observations]
        self.author.update()
        save(trace.with_suffix(".reply.json"),{"result":result,"observations":observations})
        return visible,observations

    def snapshot_lifecycle(self,cli_status="not_applicable",error=None,require_finish=True):
        """Record evidence without completing the author or choosing an earlier attempt."""
        a = self.author
        submissions = a.state.get("formal_submissions",[])
        last = submissions[-1] if submissions else None
        record = {
            "protocol":"video-artifact-lifecycle-v1", "observed_at":time.time(),
            "selection_rule":"last_formal_submission_only", "formal_submission_count":len(submissions),
            "author_finish_status":"finished" if a.finished else "missing" if require_finish else "not_required",
            "author_finished":bool(a.finished), "cli_status":cli_status,
            "artifact_status":"no_submission", "native_validation_status":last.get("status") if last else None,
            "last_submission_id":last.get("id") if last else None,
            "original_last_submission":last, "error":error,
            "failure_origin":("bench_media_validation_timeout"
                              if last and last.get("error_type")=="MediaValidationTimeout" else None),
        }
        if last:
            record["artifact_status"] = "latest_not_passed"
            if last.get("status")=="rendered":
                try:
                    path = Path(last["video"])
                    if not path.is_absolute():
                        path = a.root/path
                    path = path.resolve(strict=True)
                    if not path.is_relative_to(self.directory.resolve()):
                        raise ProtocolError("Output outside case directory")
                    actual = digest(path)
                    if actual!=last.get("video_sha256"):
                        raise ProtocolError("Candidate hash mismatch")
                    record.update(artifact_status="verified",artifact=str(path),sha256=actual,
                                  verification="native_render_validation_and_current_sha256")
                    sidecar = path.parent/"solution.json"
                    if sidecar.is_file():
                        if not sidecar.resolve().is_relative_to(self.directory.resolve()):
                            raise ProtocolError("Sidecar outside case directory")
                        record["attachments"]={"solution.json":{"artifact":str(sidecar.resolve()),"sha256":digest(sidecar)}}
                except (OSError,KeyError,TypeError,ValueError) as exc:
                    record.update(artifact_status="verification_failed",verification_error=f"{type(exc).__name__}: {exc}")
                    for key in ("artifact","sha256","attachments"):
                        record.pop(key,None)
        # Immutable snapshots retain the original native record; the pointer is replaceable.
        snapshot = self.directory/"artifact-lifecycle"/(str(time.time_ns())+"-"+uuid.uuid4().hex+".json")
        save(snapshot,record)
        record["snapshot"] = str(snapshot)
        record["snapshot_sha256"] = digest(snapshot)
        save(self.directory/"artifact-lifecycle.json",record)
        return record

    def result(self,require_finish=True):
        a = self.author
        record = self.snapshot_lifecycle(require_finish=require_finish)
        if require_finish and not a.finished:
            raise ProtocolError("No finish for latest submission")
        if not a.state["formal_submissions"]:
            raise ProtocolError("No formal submission")
        last = a.state["formal_submissions"][-1]
        if last["status"]!="rendered":
            raise ProtocolError("Latest formal submission failed: "+str(last.get("error","")))
        if record["artifact_status"]!="verified":
            raise ProtocolError(record.get("verification_error","Candidate verification failed"))
        path = Path(record["artifact"])
        a.update(status="completed",last_submission_id=last["id"],video=str(path),video_sha256=record["sha256"])
        return path


def convert_observations(observations):
    content = []
    for item in observations:
        if item["type"]=="input_text":
            content.append({"type":"text","text":item["text"]})
        else:
            image = {"url":item["image_url"]}
            if "detail" in item:
                image["detail"] = item["detail"]
            content.append({"type":"image_url","image_url":image})
    return content


def single_turn_content(session,row):
    prompt = single_turn_prompt(session.author.packet(), session.single_turn_rules, row["module"])
    content = [{"type":"text","text":prompt+"\n\n"+session.render_environment}]
    if row["module"]=="video-editing":
        for item in session.author.original_inputs:
            info,obs = session.author.invoke("observe_input",{"asset_id":item["asset_id"]})
            content += [{"type":"text","text":json.dumps(info)}]+convert_observations(obs)
    from .observations import compact_observations
    return compact_observations(content)


def answer_video(cfg,row,bound,directory,track,client,api):
    from .harness import execute
    session = Session(cfg,row,bound,directory,client,track)
    cli_status = "not_applicable" if client=="api" else "not_started"
    failure = None
    try:
        if track=="single-turn":
            answer = api.ask([{"role":"user","content":single_turn_content(session,row)}])["content"]
            session.invoke("submit",{"submission_json":answer})
            return session.result(require_finish=False)
        prompt = session.prompt+"\n\n"+session.render_environment
        content = [{"type":"text","text":prompt}]
        if client!="api":
            cli_status = "running"
            execute(client,cfg[client],directory,content,session)
            cli_status = "returned"
            return session.result()
        messages = [{"role":"user","content":prompt}]
        while not session.author.finished:
            reply = api.ask(messages, session.tools)
            messages.append(reply)
            calls = reply.get("tool_calls",[])
            if not calls:
                raise ProtocolError("Author stopped without finish")
            media = []
            for call in calls:
                name = call["function"]["name"]
                try:
                    result,obs = session.invoke(name,json.loads(call["function"]["arguments"]))
                except (ValueError,KeyError) as exc:
                    result,obs = {"error":str(exc)},[]
                messages.append({"role":"tool","tool_call_id":call["id"],"content":json.dumps(result)})
                media.extend(convert_observations(obs))
            if media:
                messages.append({"role":"user","content":media})
        return session.result()
    except BaseException as exc:
        failure = f"{type(exc).__name__}: {exc}"
        if cli_status=="running":
            cli_status = "failed"
        raise
    finally:
        try:
            session.snapshot_lifecycle(cli_status=cli_status,error=failure,require_finish=track!="single-turn")
        except Exception:
            # An evidence-write error must not replace the original execution error.
            if failure is None:
                raise
