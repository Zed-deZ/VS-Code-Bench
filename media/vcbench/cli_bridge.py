"""Optional per-invocation loopback transport for CLI clients using a chat-only provider.

This is an explicitly different transport profile. Model replies, tool arguments and
usage originate from the configured upstream client. The bridge never calls tools.
"""
import contextlib
import hmac
import json
import secrets
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .clients import Api
from .core import DeliveryUnknown, ProtocolError, save


def content(blocks):
    if isinstance(blocks,str):
        return blocks
    out=[]
    for b in blocks:
        if b["type"] in ("input_text","output_text","text"):
            out.append({"type":"text","text":b["text"]})
        elif b["type"] in ("input_image","image"):
            if b["type"]=="image":
                s=b["source"]
                url="data:"+s["media_type"]+";base64,"+s["data"]
            else:
                url=b["image_url"]
            out.append({"type":"image_url","image_url":{"url":url, **({"detail":b["detail"]} if "detail" in b else {})}})
        else:
            raise ProtocolError("Unsupported CLI content block: "+b["type"])
    return out


def chat_tool_results(messages):
    """Chat tool replies carry text; original images follow the complete batch."""
    result, images, outstanding = [], [], set()

    def flush_images():
        if images:
            if outstanding:
                raise ProtocolError("Cannot deliver tool images before all tool results in the batch")
            result.append({"role":"user","content":list(images)})
            images.clear()

    for message in messages:
        if message["role"] == "tool":
            parts = message["content"]
            if isinstance(parts, list):
                text = "\n".join(part["text"] for part in parts if part["type"] == "text")
                pictures = [part for part in parts if part["type"] == "image_url"]
                if pictures:
                    images.append({"type":"text","text":"Original observations from tool call_id=" +
                                   json.dumps(message["tool_call_id"], ensure_ascii=False) + ":"})
                    images.extend(pictures)
                message = dict(message, content=text)
            result.append(message)
            outstanding.discard(message["tool_call_id"])
            continue
        flush_images()
        calls = message.get("tool_calls")
        if calls:
            outstanding.update(call["id"] for call in calls)
        result.append(message)
    flush_images()
    return result


def translated(body,claude):
    messages=[]
    system=body.get("system" if claude else "instructions")
    if system:
        messages.append({"role":"system","content":content(system)})
    items=body.get("messages" if claude else "input",[])
    if isinstance(items,str):
        items=[{"role":"user","content":items}]
    for m in items:
        if m.get("type")=="function_call_output":
            messages.append({"role":"tool","tool_call_id":m["call_id"],"content":content(m["output"])})
        elif m.get("type")=="function_call":
            call={"type":"function","id":m["call_id"],"function":{"name":(m.get("namespace")+"__" if m.get("namespace") else "")+m["name"],"arguments":m["arguments"]}}
            if messages and messages[-1].get("role")=="assistant" and messages[-1].get("tool_calls") and not messages[-1].get("content"):
                messages[-1]["tool_calls"].append(call)
            else:
                messages.append({"role":"assistant","content":"","tool_calls":[call]})
        elif "role" in m:
            role=m["role"]
            blocks=m.get("content",[])
            if isinstance(blocks,str):
                messages.append({"role":"system" if role=="developer" else role,"content":blocks})
                continue
            normal, calls = [],[]
            for b in blocks:
                if b["type"]=="tool_use":
                    calls.append({"type":"function","id":b["id"],"function":{"name":b["name"],"arguments":json.dumps(b["input"])}})
                elif b["type"]=="tool_result":
                    parts=content(b["content"])
                    messages.append({"role":"tool","tool_call_id":b["tool_use_id"],"content":parts})
                elif b["type"] not in ("thinking","redacted_thinking"):
                    normal.extend(content([b]))
            if normal or calls:
                messages.append({"role":"system" if role=="developer" else role,"content":normal,**({"tool_calls":calls} if calls else {})})
        elif m.get("type")!="reasoning":
            raise ProtocolError("Unsupported CLI input")
    tools=[]
    for t in body.get("tools",[]):
        if not claude and t.get("type")=="namespace" and t.get("name")=="mcp__vcbench":
            for member in t.get("tools",[]):
                if member.get("type")=="function":
                    tools.append({"name":"mcp__vcbench__"+member["name"],"description":member.get("description",""),"parameters":member["parameters"]})
            continue
        if t.get("name","").startswith("mcp__vcbench__"):
            tools.append({"name":t["name"],"description":t.get("description",""),"parameters":t["input_schema"] if claude else t["parameters"]})
    return chat_tool_results(messages),tools


def envelopes(reply,uid,model,usage,claude):
    text,calls=reply.get("content",""),reply.get("tool_calls",[])
    if type(usage.get("prompt_tokens"))!=int or type(usage.get("completion_tokens"))!=int:
        raise ProtocolError("Missing upstream token usage")
    counts={"input_tokens":usage["prompt_tokens"],"output_tokens":usage["completion_tokens"]}
    if claude:
        blocks=([{"type":"text","text":text}] if text else [])+[{"type":"tool_use","id":c["id"],"name":c["function"]["name"],"input":json.loads(c["function"]["arguments"])} for c in calls]
        reason="tool_use" if calls else "end_turn"
        complete={"type":"message","id":uid,"model":model,"role":"assistant","content":blocks,"stop_reason":reason,"stop_sequence":None,"usage":counts}
        events=[{"type":"message_start","message":dict(complete,content=[],stop_reason=None)}]
        for i,b in enumerate(blocks):
            initial=dict(b,text="") if b["type"]=="text" else dict(b,input={})
            delta=({"type":"text_delta","text":b["text"]} if b["type"]=="text" else {"type":"input_json_delta","partial_json":json.dumps(b["input"])})
            events.extend([{"type":"content_block_start","index":i,"content_block":initial},{"type":"content_block_delta","index":i,"delta":delta},{"type":"content_block_stop","index":i}])
        events.extend([{"type":"message_delta","delta":{"stop_reason":reason},"usage":counts},{"type":"message_stop"}])
        return complete,events
    items=[]
    if text:
        items.append({"id":"msg_"+uid,"type":"message","role":"assistant","status":"completed","content":[{"type":"output_text","text":text,"annotations":[]}]})
    for c in calls:
        items.append({"type":"function_call","id":"fc_"+c["id"],"call_id":c["id"],"status":"completed",**c["function"]})
    complete={"id":uid,"object":"response","model":model,"status":"completed","output":items,"usage":dict(counts,total_tokens=sum(counts.values()))}
    events=[{"type":"response.created","response":dict(complete,status="in_progress",output=[])}]
    for i,item in enumerate(items):
        events.append({"type":"response.output_item.added","output_index":i,"item":dict(item,status="in_progress",**({"content":[]} if item["type"]=="message" else {"arguments":""}))})
        if item["type"]=="message":
            events.extend([{"type":"response.content_part.added","item_id":item["id"],"output_index":i,"content_index":0,"part":{"type":"output_text","text":""}},
                           {"type":"response.output_text.delta","item_id":item["id"],"output_index":i,"content_index":0,"delta":text},
                           {"type":"response.output_text.done","item_id":item["id"],"output_index":i,"content_index":0,"text":text}])
        else:
            events.append({"type":"response.function_call_arguments.delta","item_id":item["id"],"output_index":i,"delta":item["arguments"]})
        events.append({"type":"response.output_item.done","output_index":i,"item":item})
    events.append({"type":"response.completed","response":complete})
    return complete,events


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send_json(self,status,body):
        raw=json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        # A local discovery reply describes only the operator-selected model.
        self.send_json(200,{"data":[{"id":self.server.api.opts["model"],"object":"model"}]})

    def do_POST(self):
        token=self.headers.get("x-api-key") or self.headers.get("Authorization","").removeprefix("Bearer ")
        if not hmac.compare_digest(token,self.server.token):
            return self.send_json(403,{"error":{"message":"Invalid local client token"}})
        path=self.path.split("?")[0]
        if path not in ("/v1/messages","/v1/responses"):
            return self.send_json(404,{"error":{"message":"Unsupported local transport operation"}})
        with self.server.lock:
            try:
                if self.server.stop:
                    raise ProtocolError("Transport stopped after an unsuccessful dispatch")
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                claude=path=="/v1/messages"
                messages,tools=translated(body,claude)
                if body.get("previous_response_id"):
                    messages=self.server.history[body["previous_response_id"]]+messages
                api=self.server.api
                if body.get("model")!=api.opts["model"]:
                    raise ProtocolError("CLI requested a different model than the run configuration")
                reply=api.ask(messages,tools,require_tool=False)
                raw=json.loads((api.directory/f"call-{api.calls:04d}.response.json").read_bytes())
                if any(c["function"]["name"] not in {t["name"] for t in tools} for c in reply.get("tool_calls",[])):
                    raise ProtocolError("Unregistered upstream tool")
                uid=raw.get("id") or ("vcbench_"+uuid.uuid4().hex)
                usage=raw.get("usage",{})
                if api.opts.get("wire") in ("messages","responses"):
                    usage={"prompt_tokens":usage.get("input_tokens"),"completion_tokens":usage.get("output_tokens")}
                full,events=envelopes(reply,uid,api.opts["model"],usage,claude)
                self.server.history[uid]=messages+[reply]
                namespaces={t.get("name") for t in body.get("tools",[]) if t.get("type")=="namespace"}
                if not claude and "mcp__vcbench" in namespaces:
                    for item in full["output"]:
                        if item["type"]=="function_call" and item["name"].startswith("mcp__vcbench__"):
                            item["namespace"]="mcp__vcbench"
                            item["name"]=item["name"].removeprefix("mcp__vcbench__")
                    for event in events:
                        item=event.get("item",{})
                        if item.get("type")=="function_call" and item["name"].startswith("mcp__vcbench__"):
                            item["namespace"]="mcp__vcbench"
                            item["name"]=item["name"].removeprefix("mcp__vcbench__")
                if not body.get("stream"):
                    return self.send_json(200,full)
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream")
                self.end_headers()
                for n,event in enumerate(events):
                    if not claude:
                        event["sequence_number"]=n
                    self.wfile.write(("event: "+event["type"]+"\ndata: "+json.dumps(event)+"\n\n").encode())
            except Exception as exc:
                self.server.stop=True
                path=self.server.api.directory/"bridge-error.json"
                if not path.exists():
                    save(path,{"type":type(exc).__name__,"reason":str(exc)})
                self.send_json(502 if isinstance(exc,DeliveryUnknown) else 400,{"type":"error","error":{"type":"api_error","message":str(exc)}})


def upstream_options(options):
    """Resolve author settings without silently dropping a declared output cap."""
    upstream = dict(options["chat_api"], model=options["model"])
    upstream.setdefault("wire", "chat")
    if "effort" in options:
        upstream["effort"] = options["effort"]
    for name in ("max_tokens", "max_images", "max_request_bytes"):
        if name not in options:
            continue
        if name in upstream and upstream[name] != options[name]:
            raise ProtocolError("Conflicting " + name + " in CLI and chat_api configuration")
        upstream[name] = options[name]
    return upstream


@contextlib.contextmanager
def transport(options,client,directory):
    if not options.get("chat_api"):
        unsupported = {"max_tokens", "max_images", "max_request_bytes"}.intersection(options)
        if unsupported:
            raise ProtocolError("Direct CLI cannot enforce these API options: " +
                                ", ".join(sorted(unsupported)) + "; use explicit chat_api configuration")
        yield options,{}
        return
    upstream=upstream_options(options)
    api=Api(upstream,directory/"upstream-chat")
    save(directory/"upstream-policy.json",
         {key:upstream[key] for key in ("wire", "model", "effort", "max_tokens",
                                       "max_images", "max_request_bytes") if key in upstream})
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        server.api,server.token,server.lock,server.stop,server.history=api,secrets.token_urlsafe(32),threading.Lock(),False,{}
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f"http://127.0.0.1:{server.server_port}"
        env={"NO_PROXY":"localhost,127.0.0.1","no_proxy":"localhost,127.0.0.1"}
        effective=dict(options)
        if client=="codex":
            effective.update(base_url=url+"/v1",key_env="VCBENCH_BRIDGE_TOKEN",requires_openai_auth=False)
            env["VCBENCH_BRIDGE_TOKEN"]=server.token
        else:
            env.update(ANTHROPIC_BASE_URL=url,ANTHROPIC_AUTH_TOKEN=server.token,ANTHROPIC_API_KEY=server.token,CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        try:
            yield effective,env
        finally:
            server.shutdown()
