"""One verified rendering environment for all video clients and answer modes."""
import contextlib
import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

from .core import ProtocolError, Unavailable, digest, read, tool_assisted

def online_generation(module, mode, client):
    return module == "video-generation" and tool_assisted(mode) and client in ("api", "codex", "claude")

def verified_image(runtime, inspection):
    if inspection.get("Id") != runtime["image"]:
        raise ProtocolError("Video renderer image ID differs from the configured runtime")
    actual = {k:inspection.get(k) for k in ("RootFS", "Config", "Architecture", "Os")}
    expected = runtime.get("image_identity")
    if expected:
        config = dict(actual["Config"])
        # Docker versions may expose absent optional fields as null.
        for name in ("Entrypoint", "OnBuild", "Volumes"):
            if name not in expected["Config"] and config.get(name, 1) is None:
                config.pop(name)
        actual["Config"] = config
        if actual != expected:
            raise ProtocolError("Video renderer filesystem/configuration differs from the runtime")
    return {"image":runtime["image"], "content_sha256":hashlib.sha256(
        json.dumps(actual, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}

def effective_fonts(runtime):
    """Select the exact same font data for freezing and model-visible notes."""
    if runtime.get("fonts") is not None:
        return runtime["fonts"], None  # Already covered by runtime_sha256.
    path = Path(__file__).parent/"data/video-fonts.json"
    if path.is_file():
        inventory = read(path)
        if inventory.get("image")==runtime.get("image"):
            return inventory["fonts"], digest(path)
    return None, None


def resolve_runtime(cfg, profile):
    name = cfg.get("video", {}).get("runtime")
    if not name:
        raise Unavailable("Set [video].runtime to the installed benchmark runtime.json")
    path = (cfg["_base"] / name).resolve()
    runtime = read(path)
    image = runtime.get("image", "")
    if not image.startswith("sha256:") or len(image) != 71:
        raise ProtocolError("The renderer requires a complete SHA-256 image ID")
    if any(not x.get("readonly") for x in runtime.get("mounts", [])):
        raise ProtocolError("Shared renderer mounts must be read-only")
    result = subprocess.run(["docker", "image", "inspect", image], capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise Unavailable("Video renderer is not installed; run scripts/setup_bundle.py --mode video")
    values = json.loads(result.stdout)
    if len(values) != 1:
        raise ProtocolError("Unexpected Docker image inspection")
    identity = verified_image(runtime, values[0])
    _, font_sha = effective_fonts(runtime)
    return runtime, {"profile":profile, "runtime_sha256":digest(path),
                     "interfaces_sha256":digest(Path(__file__).parent/"data/video-interfaces.md"),
                     "font_inventory_sha256":font_sha, "image":image,
                     "limits":runtime["limits"], "renderer":identity}

class RelayResponse:
    def __init__(self, response, url):
        self.response, self.url, self.headers = response, url, response.headers
    def read(self, size):
        return self.response.raw.read(size, decode_content=True)

class CommonsOpener:
    def __init__(self, route):
        self.route = route
    @contextlib.contextmanager
    def open(self, request, timeout):
        url = self.route.validate_url(request.full_url)
        with self.route.get(url, timeout=(10, timeout)) as response:
            response.raise_for_status()
            yield RelayResponse(response, url)

def asset_route(cfg):
    options = cfg.get("video", {}).get("commons_route")
    if not options:
        return None
    path = (cfg["_base"] / options["module"]).resolve()
    if not path.is_file() or digest(path) != options["sha256"]:
        raise Unavailable("Configured asset transport is unavailable or its revision changed")
    spec = importlib.util.spec_from_file_location("vcbench_asset_transport", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return CommonsOpener(module)
