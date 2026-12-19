"""Synthetic lifecycle/queue fixtures; no model, renderer, or historical code runs."""
import contextlib
import copy
import io
import json
import multiprocessing
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from vcbench import cli, stages, videos
from vcbench.core import DeliveryUnknown, ProtocolError, digest, read, save
from vcbench.scoring import evaluate


def fixture_session(folder, finished=False, latest_status="rendered"):
    folder.mkdir(parents=True,exist_ok=True)
    video = folder/"last.mp4"
    video.write_bytes(b"synthetic native-passed artifact; not decoded by this integrity fixture")
    original = {"id":"submission-02","status":latest_status,"video":str(video),"video_sha256":digest(video)}
    state = {"formal_submissions":[original],"tool_calls":[]}
    author = SimpleNamespace(root=folder,state=state,finished=finished)
    author.update = lambda **kwargs: state.update(kwargs)
    session = videos.Session.__new__(videos.Session)
    session.author,session.directory = author,folder
    session.cfg,session.track = {},"tool-assisted"
    session.prompt,session.render_environment = "fixture prompt","fixture runtime"
    return session


def queue_fixture_case(cfg,row,root,client,track):
    folder = cli.case_dir(root,row["uid"])
    if row["uid"]=="video-editing:a":
        cfg["entered"].set()
        if not cfg["released"].wait(4):
            save(folder/"result.json",{"uid":row["uid"],"status":"failed","reason":"second case did not progress"})
            return
    else:
        cfg["advanced"].set()
        cfg["released"].set()
    save(folder/"result.json",{"uid":row["uid"],"status":"completed"})


def permit_fixture(cfg,folder,entered,release,go):
    if not go.wait(4):
        raise RuntimeError("fixture start missing")
    session = videos.Session.__new__(videos.Session)
    session.cfg,session.track,session.directory = cfg,"tool-assisted",folder
    def invoke(name,args):
        entered.set()
        if not release.wait(4):
            raise RuntimeError("fixture release missing")
        return {},[]
    session._invoke = invoke
    session.invoke("submit",{})


class ArtifactLifecycleTests(unittest.TestCase):
    def test_missing_finish_retains_verified_last_artifact_without_completing_author(self):
        with tempfile.TemporaryDirectory() as raw:
            session = fixture_session(Path(raw))
            before = copy.deepcopy(session.author.state)
            with self.assertRaisesRegex(ProtocolError,"No finish"):
                session.result()
            record = read(Path(raw)/"artifact-lifecycle.json")
            self.assertEqual(record["artifact_status"],"verified")
            self.assertEqual(record["author_finish_status"],"missing")
            self.assertEqual(record["last_submission_id"],"submission-02")
            self.assertEqual(session.author.state,before)
            self.assertFalse(session.author.finished)
            self.assertEqual(digest(record["snapshot"]),record["snapshot_sha256"])

    def test_last_failed_never_selects_earlier_success(self):
        with tempfile.TemporaryDirectory() as raw:
            session = fixture_session(Path(raw),finished=True)
            session.author.state["formal_submissions"].append({"id":"submission-03","status":"failed","error":"fixture render failed"})
            with self.assertRaisesRegex(ProtocolError,"Latest formal submission failed"):
                session.result()
            record = read(Path(raw)/"artifact-lifecycle.json")
            self.assertEqual(record["artifact_status"],"latest_not_passed")
            self.assertEqual(record["last_submission_id"],"submission-03")
            self.assertNotIn("artifact",record)

    def test_hash_mismatch_is_not_a_retained_valid_artifact(self):
        with tempfile.TemporaryDirectory() as raw:
            session = fixture_session(Path(raw),finished=True)
            (Path(raw)/"last.mp4").write_bytes(b"changed")
            with self.assertRaisesRegex(ProtocolError,"hash mismatch"):
                session.result()
            record = read(Path(raw)/"artifact-lifecycle.json")
            self.assertEqual(record["artifact_status"],"verification_failed")
            self.assertNotIn("artifact",record)

    def test_single_turn_does_not_require_invented_finish(self):
        with tempfile.TemporaryDirectory() as raw:
            session = fixture_session(Path(raw))
            self.assertEqual(session.result(require_finish=False),Path(raw)/"last.mp4")
            self.assertFalse(session.author.finished)
            self.assertEqual(read(Path(raw)/"artifact-lifecycle.json")["author_finish_status"],"not_required")

    def test_cli_disconnect_preserves_original_error_and_artifact(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            session = fixture_session(folder)
            with patch("vcbench.videos.Session",return_value=session),patch("vcbench.harness.execute",side_effect=DeliveryUnknown("fixture disconnect")):
                with self.assertRaisesRegex(DeliveryUnknown,"fixture disconnect"):
                    videos.answer_video({"codex":{}},{"module":"video-editing"},{},folder,"tool-assisted","codex",None)
            record = read(folder/"artifact-lifecycle.json")
            self.assertEqual(record["cli_status"],"failed")
            self.assertEqual(record["artifact_status"],"verified")
            self.assertEqual(record["author_finish_status"],"missing")
            self.assertIn("fixture disconnect",record["error"])

    def test_cli_returned_without_finish_stays_distinct_from_cli_failure(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            session = fixture_session(folder)
            with patch("vcbench.videos.Session",return_value=session),patch("vcbench.harness.execute",return_value="done"):
                with self.assertRaisesRegex(ProtocolError,"No finish"):
                    videos.answer_video({"codex":{}},{"module":"video-editing"},{},folder,"tool-assisted","codex",None)
            self.assertEqual(read(folder/"artifact-lifecycle.json")["cli_status"],"returned")

    def test_error_result_exposes_retained_artifact_without_automatic_scoring(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            row = {"uid":"video-editing:fixture","module":"video-editing","source":"fixture"}
            folder = cli.case_dir(root,row["uid"])
            session = fixture_session(folder)
            (folder/"solution.json").write_text('{"fixture":true}')
            session.snapshot_lifecycle(cli_status="failed",error="fixture disconnect")
            with patch("vcbench.cli.bind",return_value={}),patch("vcbench.cli.answer_video",side_effect=DeliveryUnknown("fixture disconnect")):
                cli.case({"codex":{}},row,root,"codex","tool-assisted")
            result = read(folder/"result.json")
            self.assertEqual(result["status"],"delivery_unknown")
            self.assertNotIn("artifact",result)
            self.assertEqual(result["retained_artifact"]["sha256"],digest(folder/"last.mp4"))
            self.assertIn("solution.json",result["retained_artifact"]["attachments"])
            with patch("vcbench.scoring.adapter",side_effect=AssertionError("must not score retained candidate")):
                report = evaluate({},[row],[result],root,root/"scores")
            self.assertEqual(report["results"][0]["status"],"no_candidate")

    def test_snapshots_are_additive_and_preserve_original_native_record(self):
        with tempfile.TemporaryDirectory() as raw:
            session = fixture_session(Path(raw))
            first = session.snapshot_lifecycle()
            original_bytes = Path(first["snapshot"]).read_bytes()
            session.snapshot_lifecycle(cli_status="returned")
            self.assertEqual(Path(first["snapshot"]).read_bytes(),original_bytes)
            self.assertEqual(len(list((Path(raw)/"artifact-lifecycle").glob("*.json"))),2)

    def test_observation_image_detail_survives_conversion(self):
        original = [{"type":"input_text","text":"frame"},{"type":"input_image","image_url":"data:image/png;base64,eA==","detail":"high"},{"type":"input_image","image_url":"data:image/png;base64,eQ=="}]
        result = videos.convert_observations(original)
        self.assertEqual(result[0],{"type":"text","text":"frame"})
        self.assertEqual(result[1]["image_url"]["detail"],"high")
        self.assertNotIn("detail",result[2]["image_url"])

    def test_inspect_is_read_only_and_never_executes(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)/"run"
            row = {"uid":"video-editing:fixture","module":"video-editing"}
            save(root/"selection.json",[row])
            folder = cli.case_dir(root,row["uid"])
            session = fixture_session(folder)
            session.snapshot_lifecycle()
            call = folder/"harness-0001/tool-calls/abc"
            save(call/"status.json",{"operation_id":"abc","execution_state":"completed","delivery_state":"connection_closed"})
            save(call/"request.json",{"id":7})
            save(call/"response.json",{"result":"fixture"})
            before = {str(p):digest(p) for p in root.rglob("*") if p.is_file()}
            with patch("vcbench.cli.execute",side_effect=AssertionError("no execution")),patch("vcbench.cli.case",side_effect=AssertionError("no case run")):
                result = cli.inspect_run({"output":raw},SimpleNamespace(run="run",uid=row["uid"]))
            after = {str(p):digest(p) for p in root.rglob("*") if p.is_file()}
            self.assertEqual(before,after)
            self.assertTrue(result["read_only"])
            self.assertEqual(result["cases"][0]["tool_calls"][0]["status"]["delivery_state"],"connection_closed")
            self.assertIn("response.json",result["cases"][0]["tool_calls"][0])

    def test_parallel_case_limit_requires_explicit_shared_render_pool(self):
        args = SimpleNamespace(track="tool-assisted",case_workers=2)
        selected = [{"module":"video-editing"}]
        with self.assertRaisesRegex(ProtocolError,"render_pool"):
            cli.case_worker_count({},args,selected)
        cfg = {"video":{"render_pool":{"directory":"fixture","slots":1}}}
        self.assertEqual(cli.case_worker_count(cfg,args,selected),2)
        self.assertEqual(cli.case_worker_count({},SimpleNamespace(track="tool-assisted"),selected),1)
        with self.assertRaises(ProtocolError):
            cli.case_worker_count(cfg,args,selected,staged=True)

    def test_blocked_case_does_not_serialize_other_author_when_parallel_enabled(self):
        context = multiprocessing.get_context("fork")
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            cfg = {"video":{"render_pool":{"directory":str(root/"pool"),"slots":2}},
                   "entered":context.Event(),"advanced":context.Event(),"released":context.Event()}
            selected = [{"uid":"video-editing:a","module":"video-editing"},{"uid":"video-editing:b","module":"video-editing"}]
            args = SimpleNamespace(track="tool-assisted",client="codex",case_workers=2,score=False)
            with patch("vcbench.cli.case",side_effect=queue_fixture_case),contextlib.redirect_stdout(io.StringIO()):
                result = cli.run_legacy_cases(cfg,args,selected,root)
            self.assertEqual(result,0)
            self.assertTrue(cfg["entered"].is_set())
            self.assertTrue(cfg["advanced"].is_set())
            self.assertEqual([item["status"] for item in cli.records(root,selected)],["completed","completed"])

    def test_tool_assisted_uses_same_pool_as_staged_rendering(self):
        context = multiprocessing.get_context("fork")
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            cfg = {"video":{"render_pool":{"directory":str(root/"pool"),"slots":1}}}
            entered,release,go = context.Event(),context.Event(),context.Event()
            first,second = root/"staged",root/"tool"
            first.mkdir();second.mkdir()
            process = context.Process(target=permit_fixture,args=(cfg,second,entered,release,go))
            try:
                process.start()  # Start before the parent holds an inherited flock descriptor.
                with stages.render_permit(cfg,first):
                    go.set()
                    self.assertFalse(entered.wait(0.3))
                self.assertTrue(entered.wait(3))
                release.set()
                process.join(3)
                self.assertEqual(process.exitcode,0)
            finally:
                release.set()
                process.join(5)
            self.assertEqual(read(first/"render-permit.json")["slot"],read(second/"render-permit.json")["slot"])

    def test_staged_single_turn_does_not_take_second_permit(self):
        with tempfile.TemporaryDirectory() as raw:
            session = videos.Session.__new__(videos.Session)
            session.track,session.cfg,session.directory = "single-turn",{},Path(raw)
            session._invoke = lambda name,args: ({"ok":True},[])
            with patch("vcbench.stages.render_permit",side_effect=AssertionError("double permit")):
                self.assertEqual(session.invoke("submit",{})[0],{"ok":True})


if __name__=="__main__":
    unittest.main()
