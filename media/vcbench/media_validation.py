"""Validation budgets are separate from model output correctness."""
import ast
import json
import math
from pathlib import Path
import subprocess
import textwrap
import time


class MediaValidationTimeout(TimeoutError):
    """Infrastructure inspection exceeded its own budget; not a model-code error."""


def run_media_decode(*args, **kwargs):
    try:
        return subprocess.run(*args, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise MediaValidationTimeout("Media inspection timed out; artifact validity is unknown") from exc


def validation_timeout(duration, remaining=None):
    duration = float(duration or 0)
    if not math.isfinite(duration) or duration < 0:
        raise ValueError("Invalid encoded duration")
    seconds = max(120.0, 60.0 + duration * 8.0)
    if remaining is not None and math.isfinite(remaining):
        if remaining <= 0:
            raise TimeoutError("Explicit execution budget exhausted before media validation")
        seconds = min(seconds, remaining)
    return seconds


def bind_validation_source(source):
    old = "timeout=max(1, min(30, execution_left))"
    if source.count(old) != 1:
        raise ValueError("Unrecognized source decode budget; refusing an implicit adapter change")
    source = source.replace(old, "timeout=validation_timeout(metadata['duration'], execution_left)")
    old_map = "'-i', str(video), '-f', 'null', '-'"
    if source.count(old_map) != 1:
        raise ValueError("Unrecognized source full-video decode command")
    source = source.replace("subprocess.run([media_binary('ffmpeg'), '-v', 'error', '-xerror'", "run_media_decode([media_binary('ffmpeg'), '-v', 'error', '-xerror'")
    return source.replace(old_map, "'-i', str(video), '-map', '0:v', '-map', '0:a?', '-f', 'null', '-'")


def install_validation(engine, source_path):
    def probe(path, timeout=None):
        begin = time.monotonic()
        args = [engine.media_binary("ffprobe"), "-v", "error", "-show_streams",
                "-show_format", "-of", "json", str(path)]
        # The first metadata read does not decode the complete media.
        meta = run_media_decode(args, capture_output=True, text=True, check=True,
                              timeout=validation_timeout(0, timeout))
        data = json.loads(meta.stdout)
        video = next(s for s in data["streams"] if s["codec_type"] == "video")
        duration = float(video.get("duration") or data.get("format", {}).get("duration") or 0)
        remaining = None if timeout is None else timeout - (time.monotonic() - begin)
        counted = run_media_decode(args[:3] + ["-count_frames"] + args[3:],
                                 capture_output=True, text=True, check=True,
                                 timeout=validation_timeout(duration, remaining))
        data = json.loads(counted.stdout)
        video = next(s for s in data["streams"] if s["codec_type"] == "video")
        return {"width": video["width"], "height": video["height"],
                "fps": video["r_frame_rate"], "frames": int(video.get("nb_read_frames", 0)),
                "duration": float(video.get("duration") or data["format"]["duration"]),
                "codec": video.get("codec_name"), "pixel_format": video.get("pix_fmt"),
                "has_audio": any(s.get("codec_type") == "audio" for s in data["streams"])}
    engine.probe = probe
    engine.validation_timeout = validation_timeout
    engine.run_media_decode = run_media_decode
    source = Path(source_path).read_text()
    cls = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == "Author")
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "submit")
    method_source = bind_validation_source(textwrap.dedent(ast.get_source_segment(source, method)))
    namespace = dict(vars(engine))
    exec(compile(method_source, "<vcbench-duration-aware-media-validation-v1>", "exec"), namespace)
    engine.Author.submit = namespace["submit"]
