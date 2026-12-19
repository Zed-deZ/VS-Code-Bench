"""Count the exact serialized request without truncating or estimating tokens."""
from collections import Counter

from .core import ProtocolError, save


def images(value):
    if isinstance(value, dict):
        if value.get("type") in {"image_url", "input_image", "image"}:
            yield value
        else:
            for child in value.values():
                yield from images(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from images(child)


def image_detail(block):
    value = block.get("image_url")
    return value.get("detail", block.get("detail")) if isinstance(value, dict) else block.get("detail")


def check_request(opts, messages, body, payload, prefix):
    original = list(images(messages))
    actual = list(images(body))
    details = Counter(str(image_detail(x)) for x in original)
    limits, errors = {}, []
    for key in ("max_images", "max_request_bytes"):
        value = opts.get(key)
        if value is not None and (type(value) is not int or value < 0):
            errors.append(key + " must be a nonnegative integer")
        limits[key] = value
    if not errors:
        if limits["max_images"] is not None and len(actual) > limits["max_images"]:
            errors.append(f"Image count {len(actual)} exceeds max_images={limits['max_images']}")
        if limits["max_request_bytes"] is not None and len(payload) > limits["max_request_bytes"]:
            errors.append(f"Request body {len(payload)} bytes exceeds max_request_bytes={limits['max_request_bytes']}")
    wire = opts.get("wire", "chat")
    report = {
        "status": "rejected" if errors else "accepted", "wire": wire,
        "input_images": len(original), "wire_images": len(actual),
        "request_bytes": len(payload), "limits": limits,
        "requested_image_detail_counts": dict(details),
        "wire_image_detail_counts": dict(Counter(str(image_detail(x)) for x in actual)),
        "image_detail_transport": "not_expressible_in_messages_protocol" if wire == "messages" else "preserved",
        "image_detail_omitted_count": sum(image_detail(x) is not None for x in original) if wire == "messages" else 0,
        "modified_public_inputs": False, "token_estimate": None, "errors": errors,
    }
    save(prefix.with_suffix(".preflight.json"), report)
    if errors:
        raise ProtocolError("Input preflight rejected before HTTP: " + "; ".join(errors))
    return report
