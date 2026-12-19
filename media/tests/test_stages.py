import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vcbench import stages
from vcbench.cli import main
from vcbench.core import ProtocolError, read, save
from test_runner import reply


class FakeSession:
    def __init__(self,cfg,row,bound,directory,*args,**kwargs):
        self.directory=directory
    def invoke(self,name,args):
        if name!="submit":
            raise AssertionError("Only offline submit allowed")
        json.loads(args["submission_json"])
        (self.directory/"received.txt").write_text(args["submission_json"])
        (self.directory/"output.mp4").write_bytes(b"fixture-output")
    def result(self,require_finish=False):
        return self.directory/"output.mp4"


ROWS=[dict(uid="video-generation:fixture-"+str(i),module="video-generation",source="fixture") for i in range(2)]


class StageTests(unittest.TestCase):
    @contextlib.contextmanager
    def environment(self, payload=None):
        payload=payload or {"choices":[{"message":{"content":"{  \"files\" : {} }"},"finish_reason":"stop"}]}
        with tempfile.TemporaryDirectory() as d, reply(payload) as (opts,requests):
            root=Path(d)
            cfg=dict(api=opts,_base=root,packages={},video={},output=str(root))
            with patch("vcbench.stages.Session",FakeSession),patch("vcbench.stages.bind",return_value={"assets":[],"instruction":"same"}),patch("vcbench.stages.single_turn_content",return_value=[{"type":"text","text":"same"}]):
                yield cfg,root,requests

    def test_all_answers_saved_before_render_and_no_credentials_needed_for_render(self):
        with self.environment() as (cfg,root,requests):
            result=stages.queue(cfg,ROWS,root,"answer",2)
            self.assertEqual(len(requests),2)
            self.assertEqual({r["status"] for r in result},{"render_pending"})
            self.assertFalse(list(root.rglob("output.mp4")))
            # No credential env and constructor forbidden: only the persisted reply is used.
            with patch.dict(os.environ,{},clear=True),patch("vcbench.stages.Api",side_effect=AssertionError("render called model")):
                result=stages.queue(cfg,ROWS,root,"render",2)
            self.assertEqual({r["status"] for r in result},{"completed"})
            for row in ROWS:
                f=stages.folder_for(root,row)
                self.assertEqual((f/"submission.txt").read_bytes(),(f/"render/received.txt").read_bytes())
            stages.queue(cfg,ROWS,root,"answer",2)
            stages.queue(cfg,ROWS,root,"render",2)
            self.assertEqual(len(requests),2)

    def test_unknown_never_resent(self):
        with self.environment({"error":{"message":"upstream"}}) as (cfg,root,requests):
            stages.queue(cfg,ROWS,root,"answer",2)
            stages.queue(cfg,ROWS,root,"answer",2)
            self.assertEqual(len(requests),2)
            self.assertFalse(list(root.rglob("answer.json")))
        with self.environment({"choices":[]}) as (cfg,root,requests):
            f=stages.folder_for(root,ROWS[0]);f.mkdir(parents=True)
            stages.claim(f,"answer",ROWS[0]["uid"])
            stages.queue(cfg,ROWS[:1],root,"answer",1)
            self.assertEqual(len(requests),0)

    def test_tamper_blocks_render_and_never_calls_model(self):
        with self.environment() as (cfg,root,requests):
            stages.queue(cfg,ROWS[:1],root,"answer",1)
            f=stages.folder_for(root,ROWS[0]);(f/"submission.txt").write_text("{}")
            result=stages.queue(cfg,ROWS[:1],root,"render",1)
            self.assertEqual(result[0]["status"],"failed")
            self.assertIn("Answer evidence changed",result[0]["reason"])
            self.assertEqual(len(requests),1)
            self.assertFalse((f/"render").exists())

    def test_render_claim_survives_interruption(self):
        with self.environment() as (cfg,root,requests):
            stages.queue(cfg,ROWS[:1],root,"answer",1)
            f=stages.folder_for(root,ROWS[0]);stages.claim(f,"render",ROWS[0]["uid"])
            stages.queue(cfg,ROWS[:1],root,"render",1)
            self.assertFalse((f/"render").exists())
            self.assertEqual(len(requests),1)

    def test_tool_answer_not_certified_or_rendered(self):
        call={"id":"x","function":{"name":"run","arguments":"{}"}}
        payload={"choices":[{"message":{"tool_calls":[call]},"finish_reason":"tool_calls"}]}
        with self.environment(payload) as (cfg,root,requests):
            result=stages.queue(cfg,ROWS[:1],root,"answer",1)
            self.assertEqual(result[0]["status"],"failed")
            self.assertEqual(result[0]["model_tool_calls"],1)
            self.assertNotIn("strict_certified",result[0])
            self.assertFalse(list(root.rglob("answer.json")))

    def test_invalid_submission_is_still_collected_without_fix_or_regeneration(self):
        payload={"choices":[{"message":{"content":"not json"},"finish_reason":"stop"}]}
        with self.environment(payload) as (cfg,root,requests):
            result=stages.queue(cfg,ROWS[:1],root,"answer",1)
            self.assertEqual(result[0]["status"],"render_pending")
            result=stages.queue(cfg,ROWS[:1],root,"render",1)
            self.assertEqual(result[0]["status"],"failed")
            self.assertEqual(len(requests),1)

    def test_hold_leaves_unclaimed_cases_pending(self):
        with self.environment() as (cfg,root,requests):
            lease=root/"lease";lease.mkdir()
            save(lease/"provider-hold.json",{"reason":"review"})
            cfg["api"]["lease_dir"]=str(lease)
            result=stages.queue(cfg,ROWS,root,"answer",2)
            self.assertEqual({r["status"] for r in result},{"pending"})
            self.assertFalse(list(root.rglob("answer-started.json")))
            self.assertEqual(requests,[])

    def test_api_error_holds_unstarted_without_blocking_renderer(self):
        with self.environment({"error":{"message":"upstream"}}) as (cfg,root,requests):
            cfg["api"]["stop_on_api_error"]=True
            result=stages.queue(cfg,ROWS,root,"answer",1)
            self.assertEqual(len(requests),1)
            self.assertTrue((root/"API_HOLD.json").exists())
            self.assertEqual([r["status"] for r in result],["failed","pending"])

    def test_shared_render_permit_caps_parallel_execution(self):
        import multiprocessing
        import time
        with self.environment() as (cfg,root,requests):
            cfg["video"]["render_pool"]={"directory":str(root/"pool"),"slots":1}
            active=multiprocessing.Value("i",0)
            peak=multiprocessing.Value("i",0)
            def worker(n):
                folder=root/str(n);folder.mkdir()
                with stages.render_permit(cfg,folder):
                    with active.get_lock():
                        active.value+=1
                        peak.value=max(peak.value,active.value)
                    time.sleep(0.1)
                    with active.get_lock():active.value-=1
            jobs=[multiprocessing.get_context("fork").Process(target=worker,args=(n,)) for n in range(3)]
            for proc in jobs:proc.start()
            for proc in jobs:proc.join();self.assertEqual(proc.exitcode,0)
            self.assertEqual(peak.value,1)

    def test_public_cli_answer_render_separation(self):
        with self.environment() as (cfg,root,requests):
            conf=root/"model.toml"
            conf.write_text('output="runs"\n[api]\n'+'\n'.join(k+'='+json.dumps(v) for k,v in cfg["api"].items()))
            with patch("vcbench.cli.rows",return_value=ROWS),patch("vcbench.cli.versions",return_value={}),patch("vcbench.cli.runtime_setup",return_value=({},{})),contextlib.redirect_stdout(io.StringIO()):
                args=["vcbench","run","--config",str(conf),"--module","video-generation","--client","api","--track","single-turn","--run-id","example","--stage","answer","--workers","2"]
                with patch("sys.argv",args):
                    self.assertEqual(main(),0)
                self.assertEqual(len(requests),2)
                with patch.dict(os.environ,{},clear=True),patch("vcbench.stages.Api",side_effect=AssertionError("render invoked API")),patch("sys.argv",["vcbench","render","--config",str(conf),"--run","example","--workers","2"]):
                    self.assertEqual(main(),0)
                self.assertEqual(len(requests),2)


if __name__=="__main__":
    unittest.main()
