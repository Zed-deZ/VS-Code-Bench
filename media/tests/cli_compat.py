"""Exercise real CLI binaries against a local protocol fixture, without a live model account."""
import argparse
import contextlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from vcbench.core import save
from vcbench.harness import execute
from vcbench.images import sample_render

SVG = 'ROUTE=svg\n<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" fill="blue"/></svg>'


class Fixture(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        result = {"data":[{"id":"vcbench-fixture","object":"model"}]}
        self.send_json(result)

    def send_json(self,result):
        body = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        payload=json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
        trace = {"path":self.path,"tools":[t.get("name") for t in payload.get("tools",[])]}
        namespaces={t["name"]:[m.get("name") for m in t.get("tools",[])] for t in payload.get("tools",[]) if t.get("type")=="namespace"}
        trace["namespaces"]=namespaces
        if "mcp__vcbench" in namespaces:
            trace["tools"] += ["mcp__vcbench__"+n for n in namespaces["mcp__vcbench"]]
        self.server.calls.append(trace)
        if "count_tokens" in self.path:
            self.send_json({"input_tokens":10})
            return
        if self.server.with_tools and not self.server.echo_calls and any(n and "get_document" in n for n in trace["tools"]):
            from vcbench.cli_bridge import envelopes
            name=next(n for n in trace["tools"] if n and "get_document" in n)
            reply={"content":"","tool_calls":[{"id":"call_fixture","type":"function","function":{"name":name,"arguments":"{}"}}]}
            complete,events=envelopes(reply,"resp_fixture","vcbench-fixture",{"prompt_tokens":10,"completion_tokens":4},"messages" in self.path)
            if "mcp__vcbench" in namespaces:
                for event in events:
                    item=event.get("item",{})
                    if item.get("type")=="function_call":
                        item.update(namespace="mcp__vcbench",name="get_document")
                complete["output"][0].update(namespace="mcp__vcbench",name="get_document")
            if not payload.get("stream"):
                self.send_json(complete)
                return
        elif "messages" in self.path:
            base={"id":"msg_fixture","model":"vcbench-fixture","type":"message","role":"assistant","content":[],"stop_reason":None,"stop_sequence":None,"usage":{"input_tokens":10,"output_tokens":1}}
            if not payload.get("stream"):
                self.send_json(dict(base,content=[{"type":"text","text":SVG}],stop_reason="end_turn"))
                return
            events=[{"type":"message_start","message":base},
                    {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}},
                    {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":SVG}},
                    {"type":"content_block_stop","index":0},{"type":"message_delta","delta":{"stop_reason":"end_turn","stop_sequence":None},"usage":{"output_tokens":12}},{"type":"message_stop"}]
        elif "responses" in self.path:
            item={"id":"msg_fixture","type":"message","role":"assistant","status":"completed","content":[{"type":"output_text","text":SVG,"annotations":[]}]}
            base={"id":"resp_fixture","object":"response","model":"vcbench-fixture","created_at":int(time.time()),"status":"completed","output":[item],"usage":{"input_tokens":10,"output_tokens":12,"total_tokens":22}}
            if not payload.get("stream"):
                self.send_json(base)
                return
            events=[{"type":"response.created","response":dict(base,status="in_progress",output=[])},
                    {"type":"response.output_item.added","output_index":0,"item":dict(item,status="in_progress",content=[])},
                    {"type":"response.content_part.added","output_index":0,"content_index":0,"item_id":item["id"],"part":{"type":"output_text","text":"","annotations":[]}},
                    {"type":"response.output_text.delta","output_index":0,"content_index":0,"item_id":item["id"],"delta":SVG},
                    {"type":"response.output_text.done","output_index":0,"content_index":0,"item_id":item["id"],"text":SVG},
                    {"type":"response.output_item.done","output_index":0,"item":item},{"type":"response.completed","response":base}]
        else:
            self.send_json({})
            return
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        for i,event in enumerate(events):
            event["sequence_number"]=i
            self.wfile.write(("event: "+event["type"]+"\ndata: "+json.dumps(event)+"\n\n").encode())
        self.wfile.flush()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("client",choices=["codex","claude"])
    parser.add_argument("binary")
    parser.add_argument("output",type=Path)
    parser.add_argument("--tools-smoke",action="store_true")
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    with ThreadingHTTPServer(("127.0.0.1",0),Fixture) as server:
        server.calls=[]
        server.with_tools=args.tools_smoke
        server.echo_calls=[]
        class Echo:
            tools=[{"name":"get_document","description":"Read test fixture.","parameters":{"type":"object","properties":{},"required":[],"additionalProperties":False}}]
            def invoke(self,name,arguments):
                assert name=="get_document" and arguments=={}
                server.echo_calls.append(name)
                return {"source":"fixture-tool-executed"},[]
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f"http://127.0.0.1:{server.server_port}"
        opts={"binary":args.binary,"model":"vcbench-fixture","timeout":75}
        env={"VCBENCH_FIXTURE_KEY":"local-test","ANTHROPIC_API_KEY":"local-test","ANTHROPIC_AUTH_TOKEN":"local-test","ANTHROPIC_BASE_URL":url,"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC":"1","NO_PROXY":"127.0.0.1,localhost"}
        if args.client=="codex":
            opts.update(base_url=url+"/v1",key_env="VCBENCH_FIXTURE_KEY")
        try:
            with patch.dict(os.environ,env):
                answer=execute(args.client,opts,args.output,[{"type":"text","text":"Produce the sample 64 by 64 blue SVG with ROUTE=svg on its own first line."}],Echo() if args.tools_smoke else None)
            if args.tools_smoke and server.echo_calls!=["get_document"]:
                raise AssertionError("Expected one actual registered MCP call")
            image=sample_render(answer,args.output)
            print("Real CLI; fixture model; rendered",image)
        finally:
            server.shutdown()
            save(args.output/"fixture-requests.json",server.calls)


if __name__=="__main__":
    main()
