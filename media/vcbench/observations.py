"""Lossless repeated-image references for the single-turn observation protocol."""
import copy
import hashlib
import json


def compact_observations(content):
    """Keep every text/timestamp and first image; reference exact later duplicates."""
    output, seen = [], {}
    for part in content:
        if part.get("type") != "image_url":
            output.append(copy.deepcopy(part))
            continue
        # Equal bytes at different requested detail levels remain distinct.
        key = hashlib.sha256(json.dumps(part["image_url"], sort_keys=True).encode()).hexdigest()
        if key in seen:
            output.append({"type":"text","text":f"Observation pixels identical to image {seen[key]}; the preceding timestamp and asset context still apply."})
        else:
            label = f"I{len(seen)+1:04d}"
            seen[key] = label
            output.append({"type":"text","text":f"Observation image {label} (pixel reference for any later exact repeats)."})
            output.append(copy.deepcopy(part))
    return output
