"""OpenAI-compatible Responses API representation; state lives in the run directory."""
import json
from .core import ProtocolError, DeliveryUnknown


def input_content(content):
    if not isinstance(content, list):
        return content
    result = []
    for block in content:
        if block["type"] == "text":
            result.append({"type":"input_text", "text":block["text"]})
        elif block["type"] == "image_url":
            image = block["image_url"]
            result.append({"type":"input_image", "image_url":image["url"], **({"detail":image["detail"]} if "detail" in image else {})})
        else:
            raise ProtocolError("Unsupported Responses input block: " + block["type"])
    return result


def request(messages,tools,opts,require_tool=True):
    items = []
    for msg in messages:
        if msg.get("_responses_output"):
            items.extend(msg["_responses_output"])
            continue
        if msg["role"]=="tool":
            items.append({"type":"function_call_output","call_id":msg["tool_call_id"],"output":input_content(msg["content"])})
            continue
        content = msg.get("content")
        if content:
            if isinstance(content,list):
                content = input_content(content)
            items.append({"role":msg["role"],"content":content})
        for call in msg.get("tool_calls",[]):
            items.append({"type":"function_call","call_id":call["id"],**call["function"]})
    body = {"model":opts["model"],"input":items,"store":False,"stream":opts.get("stream",False)}
    if tools:
        body.update(tool_choice="required" if require_tool else "auto",parallel_tool_calls=False)
        body["tools"] = [{"type":"function","name":t["name"],"description":t.get("description",""),"parameters":t["parameters"]} for t in tools]
    if opts.get("effort"):
        body["include"] = ["reasoning.encrypted_content"]
        body["reasoning"] = {"effort":opts["effort"]}
    if opts.get("max_tokens"):
        body["max_output_tokens"] = opts["max_tokens"]
    return body


def terminal(raw,stream):
    if stream:
        events = []
        for lines in raw.replace(b"\r\n",b"\n").split(b"\n\n"):
            data = b"\n".join(line[5:].lstrip() for line in lines.splitlines() if line.startswith(b"data:"))
            if not data or data==b"[DONE]":
                continue
            entry = json.loads(data)
            if entry.get("type") in {"error","response.failed","response.incomplete"}:
                raise ProtocolError("Provider reported "+str(entry.get("type")))
            if entry.get("type")=="response.completed":
                events.append(entry["response"])
        if len(events)!=1:
            raise DeliveryUnknown("Expected exactly one response.completed event")
        response = events[0]
    else:
        response=json.loads(raw)
    if response.get("status")!="completed" or response.get("error"):
        raise ProtocolError("Responses API did not return completed")
    return response


def decode(raw,stream):
    response=terminal(raw,stream)
    calls,answer=[],[]
    for item in response["output"]:
        if item["type"]=="message":
            answer.extend(b["text"] for b in item["content"] if b["type"]=="output_text")
        elif item["type"]=="function_call":
            calls.append({"type":"function","id":item["call_id"],"function":{"name":item["name"],"arguments":item["arguments"]}})
        elif item["type"]!="reasoning":
            raise ProtocolError("Unregistered hosted tool: "+item["type"])
    return "".join(answer),calls
