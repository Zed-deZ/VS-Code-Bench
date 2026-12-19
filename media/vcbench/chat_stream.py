"""Assemble one Chat Completions SSE response; incomplete streams are never replayed."""
import json
from .core import DeliveryUnknown, ProtocolError


def evidence(raw):
    """Keep usage that arrived even when completion validation later fails."""
    result = {"done": False, "finish_reason": None, "usage": None,
              "usage_event_seen": False, "usage_status": "missing"}
    for packet in raw.replace(b"\r\n", b"\n").split(b"\n\n"):
        data = b"\n".join(line[5:].lstrip() for line in packet.splitlines() if line.startswith(b"data:"))
        if data == b"[DONE]":
            result["done"] = True
            continue
        try:
            item = json.loads(data)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(item, dict):
            continue
        choices = item.get("choices")
        if isinstance(choices, list):
            for choice in choices:
                if isinstance(choice, dict) and choice.get("index") == 0 and choice.get("finish_reason") is not None:
                    result["finish_reason"] = choice["finish_reason"]
        if item.get("usage") is not None:
            result.update(usage=item["usage"], usage_event_seen=True, usage_status="observed_unverified")
    return result


def decode(raw):
    identity = {}
    text, reasoning, refusal, annotations = [], [], [], []
    tools = {}
    finish = None
    done = False
    usage = None
    final_usage_seen = False
    seen_choice = False
    for packet in raw.replace(b"\r\n", b"\n").split(b"\n\n"):
        data = b"\n".join(line[5:].lstrip() for line in packet.splitlines() if line.startswith(b"data:"))
        if not data:
            continue
        if done:
            raise ProtocolError("Data after Chat stream [DONE]")
        if data == b"[DONE]":
            done = True
            continue
        try:
            event = json.loads(data)
        except (ValueError, UnicodeDecodeError) as exc:
            raise DeliveryUnknown("Malformed/truncated Chat SSE; raw stream retained") from exc
        if not isinstance(event, dict):
            raise ProtocolError("Non-object Chat stream event")
        if event.get("error"):
            raise ProtocolError("Provider error event in Chat stream")
        for key in ("id", "model"):
            if event.get(key) is not None:
                if key in identity and identity[key] != event[key]:
                    raise ProtocolError("Chat stream changed " + key)
                identity[key] = event[key]
        for key in ("created", "system_fingerprint", "service_tier"):
            if key in event:
                identity[key] = event[key]
        choices = event.get("choices")
        if not isinstance(choices, list) or len(choices) > 1:
            raise ProtocolError("Expected one Chat stream choice")
        for choice in choices:
            if not isinstance(choice, dict):
                raise ProtocolError("Invalid Chat stream choice")
            if choice.get("index") != 0:
                raise ProtocolError("Unexpected Chat stream choice index")
            seen_choice = True
            delta = choice.get("delta", {})
            if not isinstance(delta, dict):
                raise ProtocolError("Invalid Chat stream delta")
            if finish is not None and (delta or choice.get("finish_reason") is not None):
                raise ProtocolError("Chat choice data after finish_reason")
            unknown = set(delta) - {"role", "content", "reasoning_content", "reasoning", "refusal", "annotations", "tool_calls"}
            if unknown or delta.get("role", "assistant") != "assistant":
                raise ProtocolError("Unregistered Chat stream delta: " + ",".join(sorted(unknown)))
            for key, target in (("content", text), ("reasoning_content", reasoning), ("reasoning", reasoning), ("refusal", refusal)):
                if delta.get(key) is not None:
                    if not isinstance(delta[key], str):
                        raise ProtocolError("Non-text Chat stream " + key)
                    target.append(delta[key])
            if delta.get("annotations"):
                if not isinstance(delta["annotations"], list):
                    raise ProtocolError("Invalid Chat annotations")
                annotations.extend(delta["annotations"])
            call_deltas = delta.get("tool_calls") or []
            if not isinstance(call_deltas, list):
                raise ProtocolError("Invalid streamed tool calls")
            for call in call_deltas:
                if not isinstance(call, dict):
                    raise ProtocolError("Invalid streamed tool call")
                index = call.get("index")
                if type(index) is not int or index < 0 or call.get("type", "function") != "function":
                    raise ProtocolError("Unsupported streamed tool call")
                dst = tools.setdefault(index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                if call.get("id"):
                    if dst["id"] and dst["id"] != call["id"]:
                        raise ProtocolError("Streamed tool call changed id")
                    dst["id"] = call["id"]
                function = call.get("function") or {}
                if not isinstance(function, dict):
                    raise ProtocolError("Invalid streamed tool function")
                for key, value in function.items():
                    if key not in {"name", "arguments"} or not isinstance(value, str):
                        raise ProtocolError("Invalid streamed tool function")
                    dst["function"][key] += value
            if choice.get("finish_reason") is not None:
                finish = choice["finish_reason"]
        if "usage" in event and finish is not None:
            usage = event["usage"]
            if usage is not None and not isinstance(usage, dict):
                raise ProtocolError("Invalid final Chat usage")
            final_usage_seen = True
    if not done or not seen_choice or finish is None:
        raise DeliveryUnknown("Incomplete Chat stream: require finish_reason and [DONE]; raw SSE retained, no replay")
    if finish not in {"stop", "tool_calls"}:
        raise ProtocolError("Incomplete Chat finish_reason: " + str(finish))
    if sorted(tools) != list(range(len(tools))) or any(not t["id"] or not t["function"]["name"] for t in tools.values()):
        raise DeliveryUnknown("Incomplete streamed tool-call identity")
    if bool(tools) != (finish == "tool_calls"):
        raise ProtocolError("Chat finish_reason disagrees with tool calls")
    message = {"role": "assistant", "content": "".join(text)}
    if tools:
        message["tool_calls"] = [tools[i] for i in sorted(tools)]
    if reasoning:
        message["reasoning_content"] = "".join(reasoning)
    if refusal:
        message["refusal"] = "".join(refusal)
    if annotations:
        message["annotations"] = annotations
    return {**identity, "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": usage, "stream_terminal": {"done": True, "finish_reason": finish, "final_usage_seen": final_usage_seen,
            "usage_status": "provided" if usage is not None else "missing"}}
