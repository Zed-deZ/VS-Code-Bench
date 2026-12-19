import base64
import http.client
import json
import mimetypes
import os
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .leases import generation_lease, key_names, slot_for
from .core import DeliveryUnknown, ProtocolError, Unavailable, save


def picture(path, detail=None):
    data = base64.b64encode(Path(path).read_bytes()).decode()
    mime = mimetypes.guess_type(str(path))[0] or "image/png"
    return {"type":"image_url","image_url":{"url":f"data:{mime};base64,{data}", **({"detail":detail} if detail is not None else {})}}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def parts(content):
    if isinstance(content,str):
        return [{"type":"text","text":content}] if content else []
    out = []
    for part in content:
        if part["type"] == "text":
            out.append(part)
        else:
            url = part["image_url"]["url"]
            head, data = url.split(";base64,",1)
            out.append({"type":"image","source":{"type":"base64","media_type":head[5:],"data":data}})
    return out


def to_messages(messages):
    system, turns = [], []
    for m in messages:
        if m["role"] == "system":
            text=m["content"]
            if isinstance(text,list):
                if any(block.get("type")!="text" for block in text):
                    raise ProtocolError("Messages system instructions must be text")
                text="\n".join(block["text"] for block in text)
            system.append(text)
            continue
        if m.get("_anthropic_content"):
            turns.append({"role":"assistant","content":m["_anthropic_content"]})
            continue
        if m["role"] == "tool":
            role = "user"
            blocks = [{"type":"tool_result","tool_use_id":m["tool_call_id"],"content":parts(m["content"])}]
        else:
            role = m["role"]
            blocks = parts(m.get("content") or [])
            for call in m.get("tool_calls",[]):
                blocks.append({"type":"tool_use","id":call["id"],"name":call["function"]["name"],"input":json.loads(call["function"]["arguments"])})
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role":role,"content":blocks})
    return turns,"\n".join(system)


def setup(opts):
    if "max_tokens" in opts and (type(opts["max_tokens"]) is not int or opts["max_tokens"] < 1):
        raise ProtocolError("max_tokens must be a positive integer")
    endpoint = opts.get("endpoint") or os.environ.get(opts.get("endpoint_env","VCBENCH_ENDPOINT"),"")
    u = urlsplit(endpoint)
    if opts.get("endpoint_kind","unverified") not in ("provider","relay","unverified"):
        raise ValueError("endpoint_kind must be provider, relay or unverified")
    if not opts.get("model"):
        raise Unavailable("Set [api].model")
    if not u.hostname or u.username or u.password or u.query or u.fragment or (u.scheme!="https" and not (u.scheme=="http" and u.hostname in {"localhost","127.0.0.1","::1"})):
        raise Unavailable("A complete HTTPS API endpoint is required (local HTTP also supported)")
    names = key_names(opts)
    key = os.environ.get(names[0])
    if not key:
        raise Unavailable("Missing credential environment variable " + opts.get("key_env","VCBENCH_API_KEY"))
    if opts.get("wire","chat") not in {"chat","messages","responses"}:
        raise Unavailable("Supported wire protocols: chat, messages, responses")
    return endpoint,key


class Api:
    def __init__(self, opts, directory, strict=False):
        self.opts = opts
        self.endpoint,self.key = setup(opts)
        self.directory,self.strict = directory,strict
        names = key_names(opts)
        self.slot = slot_for(directory,len(names))
        self.key = os.environ[names[self.slot]]
        self.calls = self.tools_used = 0

    def ask(self, messages, tools=(), require_tool=True):
        if self.strict and (self.calls or tools):
            raise ProtocolError("single-turn permits one generation and zero tools")
        with generation_lease(self.opts,self.slot,self.directory):
            return self._dispatch(messages,tools,require_tool)

    def _dispatch(self,messages,tools,require_tool):
        opts = self.opts
        native = opts.get("wire","chat") == "messages"
        body = {"model":opts["model"]}
        headers = {"Content-Type":"application/json"}
        uses_responses = opts.get("wire")=="responses"
        if uses_responses:
            from . import responses
            headers["Authorization"] = "Bearer " + self.key
            body = responses.request(messages,tools,opts,require_tool)
        elif native:
            turns, system = to_messages(messages)
            body.update(messages=turns,max_tokens=opts.get("max_tokens",4096))
            if system:
                body["system"] = system
            headers["anthropic-version"] = "2023-06-01"
            if opts.get("auth") == "bearer":
                headers["Authorization"] = "Bearer " + self.key
            else:
                headers["x-api-key"] = self.key
            if tools:
                body["tool_choice"] = {"type":"any" if require_tool else "auto","disable_parallel_tool_use":True}
                body["tools"] = [{"name":t["name"],"description":t.get("description",""),"input_schema":t["parameters"]} for t in tools]
            if "thinking" in opts:
                body["thinking"] = {"type":opts["thinking"]}
            if opts.get("stream"):
                body["stream"] = True
            if "effort" in opts:
                if opts.get("effort_field")=="reasoning_effort":
                    body["reasoning_effort"]=opts["effort"]
                else:
                    body["output_config"] = {"effort":opts["effort"]}
        else:
            headers["Authorization"] = "Bearer " + self.key
            body.update(messages=messages,n=1)
            if "max_tokens" in opts:
                body["max_completion_tokens"] = opts["max_tokens"]
            if "effort" in opts:
                body["reasoning_effort"] = opts["effort"]
            if opts.get("stream"):
                body.update(stream=True, stream_options={"include_usage":True})
            if tools:
                body.update(tool_choice="required" if require_tool else "auto",parallel_tool_calls=False)
                body["tools"] = [{"type":"function","function":t} for t in tools]
        prefix = self.directory / f"call-{self.calls + 1:04d}"
        payload = json.dumps(body).encode()
        from .input_preflight import check_request
        check_request(opts, messages, body, payload, prefix)
        self.calls += 1
        save(prefix.with_suffix(".request.json"),body)
        request = urllib.request.Request(self.endpoint,payload,headers)
        try:
            with urllib.request.build_opener(NoRedirect()).open(request,timeout=opts.get("timeout",300)) as reply:
                if body.get("stream"):
                    stream_file=prefix.with_suffix(".response.sse")
                    with stream_file.open("xb") as out:
                        while True:
                            chunk=reply.read1(65536)
                            if not chunk:
                                break
                            out.write(chunk)
                            out.flush()
                    response=stream_file.read_bytes()
                else:
                    response = reply.read()
        except urllib.error.HTTPError as exc:
            prefix.with_suffix(".error").write_bytes(exc.read())
            raise ProtocolError(f"Provider HTTP {exc.code}") from None
        except (OSError, EOFError, http.client.HTTPException) as exc:
            if body.get("stream"):
                observed = {"usage":None}
                if not native and not uses_responses and prefix.with_suffix(".response.sse").is_file():
                    from .chat_stream import evidence
                    observed = evidence(prefix.with_suffix(".response.sse").read_bytes())
                save(prefix.with_suffix(".stream-status.json"), {"status":"transport_incomplete", "error_type":type(exc).__name__, **observed})
            raise DeliveryUnknown(f"No complete HTTP reply ({type(exc).__name__})") from None
        if not body.get("stream"):
            prefix.with_suffix(".response.json").write_bytes(response)
        try:
            if native and body.get("stream"):
                from . import messages_stream
                r = messages_stream.decode(response)
                save(prefix.with_suffix(".response.json"),r)
            elif not uses_responses and body.get("stream"):
                from . import chat_stream
                try:
                    r = chat_stream.decode(response)
                except (DeliveryUnknown, ProtocolError) as exc:
                    save(prefix.with_suffix(".stream-status.json"), {"status":"incomplete_or_invalid", "error_type":type(exc).__name__, "reason":str(exc), **chat_stream.evidence(response)})
                    raise
                save(prefix.with_suffix(".response.json"),r)
                save(prefix.with_suffix(".stream-status.json"), {"status":"completed", **r["stream_terminal"], "usage":r.get("usage")})
            else:
                r = {} if uses_responses else json.loads(response)
            if r.get("error"):
                raise ProtocolError("Provider returned an API error")
            if uses_responses:
                answer,calls = responses.decode(response,body["stream"])
            elif native:
                if r["stop_reason"] not in ("end_turn","tool_use","stop_sequence"):
                    raise ProtocolError(f"Incomplete stop: {r['stop_reason']}")
                blocks = r["content"]
                if any(b.get("type") not in {"text","thinking","redacted_thinking","tool_use"} for b in blocks):
                    raise ProtocolError("Unregistered provider content or hosted tool")
                calls = [{"id":b["id"],"type":"function","function":{"name":b["name"],"arguments":json.dumps(b["input"])}} for b in blocks if b.get("type")=="tool_use"]
                answer = "".join(b.get("text","") for b in blocks if b.get("type")=="text")
            else:
                if len(r["choices"]) != 1 or r["choices"][0]["finish_reason"] not in ("stop","tool_calls"):
                    raise ProtocolError("Expected one completed answer; finish reasons "+str([c.get("finish_reason") for c in r["choices"]]))
                m = r["choices"][0]["message"]
                calls,answer = m.get("tool_calls",[]),m.get("content") or ""
                if m.get("function_call"):
                    raise ProtocolError("Unexpected legacy function call")
        except (KeyError,TypeError,json.JSONDecodeError) as exc:
            raise DeliveryUnknown("No complete decodable generation reply") from exc
        if uses_responses:
            r = responses.terminal(response,body["stream"])
            if body["stream"]:
                save(prefix.with_suffix(".response.json"),r)
        model = r.get("model")
        save(prefix.with_suffix(".receipt.json"),{"response_id":r.get("id"),"credential_slot":self.slot+1 if opts.get("key_envs") else None,"requested_model":opts["model"],"returned_model":model,"usage":r.get("usage"),"usage_status":"provided" if r.get("usage") is not None else "missing","tools":[c["function"]["name"] for c in calls]})
        aliases = opts.get("model_aliases",[])
        if model is not None and model not in (opts["model"],*aliases):
            raise ProtocolError("Returned model differs from configured model and allowed aliases")
        self.tools_used += len(calls)
        if self.strict and calls:
            raise ProtocolError("Provider attempted a tool in single-turn")
        return {"role":"assistant","content":answer,**({"tool_calls":calls} if calls else {}),**({"_responses_output":r["output"]} if uses_responses else {}),**({"_anthropic_content":r["content"]} if native else {})}
