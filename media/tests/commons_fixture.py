"""Deterministic transport fixture, never a real Commons download or benchmark asset."""
import contextlib
import io
import json
from types import SimpleNamespace
from urllib.parse import urlsplit
from PIL import Image

IMAGE_URL = "https://upload.wikimedia.org/vcbench-fixture.png"


def validate_url(url):
    part = urlsplit(url)
    if part.scheme != "https" or part.hostname not in ("commons.wikimedia.org", "upload.wikimedia.org"):
        raise ValueError("Unexpected fixture URL")
    return url


@contextlib.contextmanager
def get(url, timeout):
    validate_url(url)
    image = io.BytesIO()
    Image.new("RGB", (64, 64), "blue").save(image, format="PNG")
    png = image.getvalue()
    if url.startswith("https://commons.wikimedia.org/w/api.php?"):
        raw = json.dumps({"fixture_only": True, "query": {"pages": [
            {"index": 1, "pageid": 1, "title": "File:Vcbench-synthetic-fixture.png",
             "imageinfo": [{"url": IMAGE_URL, "descriptionurl": "https://commons.wikimedia.org/wiki/File:Vcbench-synthetic-fixture.png",
                            "size": len(png), "width": 64, "height": 64, "mime": "image/png",
                            "extmetadata": {"LicenseShortName": {"value": "CC0"},
                                            "LicenseUrl": {"value": "https://creativecommons.org/publicdomain/zero/1.0/"},
                                            "Artist": {"value": "Synthetic protocol fixture"}}}]}]}}).encode()
        kind = "application/json"
    elif url == IMAGE_URL:
        raw, kind = png, "image/png"
    else:
        raise ValueError("Unexpected fixture resource")
    class Stream(io.BytesIO):
        def read(self, size=-1, decode_content=True):
            return super().read(size)
    yield SimpleNamespace(headers={"content-length": str(len(raw)), "content-type": kind},
                          raw=Stream(raw), raise_for_status=lambda: None)
