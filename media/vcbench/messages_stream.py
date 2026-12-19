"""Assemble an Anthropic Messages stream only after a complete message_stop."""
import json
from .core import DeliveryUnknown, ProtocolError

def decode(raw):
    message=None
    opened={}
    blocks={}
    stopped=False
    final_output_usage=False
    for packet in raw.replace(b"\r\n",b"\n").split(b"\n\n"):
        data=b"\n".join(line[5:].lstrip() for line in packet.splitlines() if line.startswith(b"data:"))
        if not data or data==b"[DONE]":
            continue
        event=json.loads(data)
        kind=event.get("type")
        if kind=="error":
            raise ProtocolError("Error event in Messages stream")
        if stopped and kind!="ping":
            raise ProtocolError("Data after message_stop")
        if kind=="message_start":
            if message is not None:
                raise ProtocolError("Duplicate message_start")
            message=event["message"]
        elif kind=="content_block_start":
            index=event["index"]
            if index in blocks:
                raise ProtocolError("Duplicate content block")
            blocks[index]=event["content_block"]
            opened[index]=""
        elif kind=="content_block_delta":
            index=event["index"]
            if index not in opened:
                raise DeliveryUnknown("No open block for delta")
            delta=event["delta"]
            field={"text_delta":"text","thinking_delta":"thinking","signature_delta":"signature"}.get(delta["type"])
            if field:
                blocks[index][field]=blocks[index].get(field,"")+delta[field]
            elif delta["type"]=="input_json_delta":
                opened[index]+=delta["partial_json"]
            else:
                raise ProtocolError("Unsupported content-block delta")
        elif kind=="content_block_stop":
            i=event["index"]
            buf=opened.pop(i)
            if buf:
                blocks[i]["input"]=json.loads(buf)
        elif kind=="message_delta":
            if message is None:
                raise DeliveryUnknown("message_delta before message_start")
            message.update(event.get("delta",{}))
            usage=event.get("usage",{})
            if "output_tokens" in usage:
                if type(usage["output_tokens"])!=int or usage["output_tokens"]<0:
                    raise ProtocolError("Invalid output token count")
                final_output_usage=True
            message.setdefault("usage",{}).update(usage)
        elif kind=="message_stop":
            stopped=True
    if message is None or not stopped or opened or not message.get("stop_reason"):
        raise DeliveryUnknown("Incomplete provider stream; raw SSE retained, no replay")
    if not final_output_usage:
        raise DeliveryUnknown("Missing final output usage in message_delta; start usage is not a final receipt")
    message["content"]=[blocks[i] for i in sorted(blocks)]
    return message
