"""Offline transport fixture; never contributes scores to model runs."""
import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import os

from .cli import case
from .core import catalog, read, fingerprint
from .scoring import evaluate

class Fixture(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert "tools" not in body and body["n"]==1
        self.server.count += 1
        answer = 'ROUTE=svg\n<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" fill="#0000ff"/></svg>'
        reply = json.dumps({"choices":[{"finish_reason":"stop","message":{"content":answer}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length",str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)
    def log_message(self,*args):
        pass

def smoke(cfg):
    dest = Path(cfg["output"])/"offline-samples"
    dest.mkdir(parents=True,exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=dest))
    with HTTPServer(("127.0.0.1",0),Fixture) as server:
        server.count=0
        threading.Thread(target=server.serve_forever,daemon=True).start()
        os.environ["VCBENCH_FIXTURE_KEY"]="local"
        options = dict(cfg,api={"model":"offline-fixture","key_env":"VCBENCH_FIXTURE_KEY","endpoint":f"http://127.0.0.1:{server.server_port}/v1/chat/completions"})
        row=catalog("sample")[0]
        case(options,row,root,"api","single-turn")
        server.shutdown()
        assert server.count==1
    result = read(root/"cases"/fingerprint(row["uid"])/"result.json")
    report = evaluate(options,[row],[result],root,root)
    metric=report["results"][0]["metrics"]["sample_blue_pixel_fraction"]
    assert metric==1 and result["author_dispatches"]==1
    return {"fixture_only":True,"dispatches":1,"sample_blue_pixel_fraction":metric,"candidate":str(root/result["artifact"])}
