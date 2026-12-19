import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from vcbench.clients import Api
from vcbench.core import ProtocolError, DeliveryUnknown, catalog, digest, read, save
from vcbench.cli import main
from vcbench.scoring import evaluate
from vcbench.smoke import smoke


@contextlib.contextmanager
def reply(payload):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.server.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            data=json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def log_message(self,*args):
            pass
    with HTTPServer(("127.0.0.1",0),Handler) as server:
        server.requests=[]
        threading.Thread(target=server.serve_forever,daemon=True).start()
        with patch.dict(os.environ,{"TEST_KEY":"fixture"}):
            yield {"endpoint":f"http://localhost:{server.server_port}/","model":"fixture","key_env":"TEST_KEY"},server.requests
        server.shutdown()


class RunnerTests(unittest.TestCase):
    def test_disjoint_and_nested(self):
        self.assertEqual(len(catalog()),2299)
        self.assertEqual(len(catalog("reference")),1039)
        groups = [{r["uid"] for r in catalog(module="video-editing",split=s)} for s in ("tiny","small","large")]
        self.assertTrue(groups[0]<groups[1]<groups[2])
        self.assertEqual(list(map(len,groups)),[100,300,500])
        groups = [{r["uid"] for r in catalog(module="video-generation",split=s)} for s in ("small","medium","large")]
        self.assertEqual(list(map(len,groups)),[200,300,760])
        self.assertEqual(len(set.union(*groups)),1260)

    def test_strict_prevents_second_dispatch(self):
        with tempfile.TemporaryDirectory() as d,reply({"choices":[{"message":{"content":"ok"},"finish_reason":"stop"}]}) as (opts,requests):
            api=Api(opts,Path(d),strict=True)
            api.ask([])
            with self.assertRaises(ProtocolError):
                api.ask([])
            self.assertEqual(len(requests),1)
            self.assertNotIn("tools",requests[0])

    def test_strict_tool_rejected(self):
        call={"id":"x","function":{"name":"submit","arguments":"{}"}}
        with tempfile.TemporaryDirectory() as d,reply({"choices":[{"message":{"tool_calls":[call]},"finish_reason":"tool_calls"}]}) as (opts,requests):
            api=Api(opts,Path(d),strict=True)
            with self.assertRaises(ProtocolError):
                api.ask([],({"name":"tool"},))
            self.assertEqual(len(requests),0)
            with self.assertRaises(ProtocolError):
                api.ask([])
            self.assertEqual(api.tools_used,1)

    def test_incomplete_never_retried(self):
        with tempfile.TemporaryDirectory() as d,reply({}) as (opts,requests):
            with self.assertRaises(DeliveryUnknown):
                Api(opts,Path(d),strict=True).ask([])
            self.assertEqual(len(requests),1)

    def test_external_matches_scoring_and_detects_mutation(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            cfg={"output":d,"_base":root}
            sample=smoke(cfg)
            path=Path(sample["candidate"])
            row=catalog("sample")[0]
            pred={"uid":row["uid"],"artifact":str(path),"sha256":digest(path)}
            r=evaluate(cfg,[row],[pred],root,root/"import")
            self.assertEqual(r["results"][0]["metrics"]["sample_blue_pixel_fraction"],1)
            pred["sha256"]="0"*64
            r=evaluate(cfg,[row],[pred],root,root/"bad")
            self.assertEqual(r["results"][0]["status"],"failed")
            with self.assertRaises(ProtocolError):
                evaluate(cfg,[row],[pred,pred],root,root/"duplicate")

    def test_cli_fails_closed_before_dispatch(self):
        with patch("sys.argv",["vcbench","run","--suite","sample","--client","codex","--track","single-turn","--run-id","test"]),contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(),2)

    def test_resume_unknown_does_not_dispatch_again(self):
        with tempfile.TemporaryDirectory() as d,reply({}) as (opts,requests):
            root=Path(d)
            conf=root/"model.toml"
            conf.write_text('[api]\n'+ '\n'.join(k+'='+json.dumps(v) for k,v in opts.items()))
            argv=["vcbench","run","--config",str(conf),"--suite","sample","--client","api","--track","single-turn","--run-id","run"]
            with patch("sys.argv",argv),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(),2)
                self.assertEqual(main(),2)
            self.assertEqual(len(requests),1)
            data=next((root/"runs/run/cases").glob("*/result.json"))
            self.assertEqual(read(data)["status"],"delivery_unknown")
