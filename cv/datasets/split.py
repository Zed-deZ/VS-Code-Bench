import hashlib

def ordered(items, key=str):
    return sorted(items, key=lambda item: hashlib.sha256(
        ("cvbench-v1:" + key(item)).encode("utf-8")
    ).digest())
