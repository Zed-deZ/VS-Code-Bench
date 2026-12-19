"""Pure image prompt contracts and explicit canvas-size resolution.

Aspect-only requests use integer dimensions with the exact ratio and a longest
edge no greater than 1024. This is a registered render size, not an inference
that descriptive quality words such as "8k" specify two pixel dimensions.
"""
import json
import re
from fractions import Fraction

from .core import ProtocolError


_REPAIR_PROMISE = (
    "首次提交后，仅客观语法、执行、渲染或文件规格故障可额外技术修复最多3次，共最多4次提交。"
    "仅接收脱敏错误摘要与上一份代码，不接收渲染图、视觉评价、答案或评分反馈。"
    "保留初选后端与任务方案，只修技术故障；首个技术有效图即停止，不因题目答错或画面质量继续修改。"
)
_SINGLE_TURN = (
    "本轨道只有一次模型调用、一次完整代码提交，零工具；不提供执行或渲染反馈，也没有技术修复、再次提交或看图重画机会。"
)
_BACKENDS = {
    "svg": 'Complete SVG with explicit width and height. An authorized original may be used with <image href="{{INPUT_IMAGE_DATA_URI}}">; the runner replaces this marker. No other embedded bitmap, feImage, foreignObject, scripts or external resources.',
    "pil": "Python Pillow source; put the final PIL Image in variable image. Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance, ImageChops, ImageOps, math and np are preloaded. input_image is preloaded when an authorized input exists; copy it before edits. Explicit Image.save calls are redirected to at most 5 auxiliary PNGs; no arbitrary files.",
    "blender": "Python bpy source; build the scene and set the active camera. The authorized original is preloaded as the bpy image variable input_image for texture nodes. The runner saves and renders the final image. Do not load any files yourself.",
    "canvas_html": "Self-contained HTML/CSS/inline JavaScript Canvas. The authorized original is preloaded as window.inputImage and window.inputImageDataURI. Exact viewport, body margin=0; no network, files or frames. Finish within the fixed 1-second window; the runner takes one screenshot without feedback.",
}


def single_turn_system(system):
    """Replace the pinned package's repair promise; never mutate the source file."""
    if "技术修复最多" in system and _REPAIR_PROMISE not in system:
        raise ProtocolError("Unrecognized image repair policy; register its single-turn equivalent before dispatch")
    text = system.replace(_REPAIR_PROMISE, _SINGLE_TURN)
    text = text.replace("技术修复保持原有编辑计划。", "")
    return _SINGLE_TURN + "\n\n" + text if _SINGLE_TURN not in text else text


def single_turn_runtime(backends, size, has_input, pil_background_policy):
    unknown = set(backends) - set(_BACKENDS)
    if unknown:
        raise ProtocolError("Unregistered image backend contract: " + ", ".join(sorted(unknown)))
    return {
        "allowed_backends": list(backends), "size": list(size),
        "pil_background_policy": pil_background_policy,
        "source_pixel_policy": "authorized_input_pixels_allowed" if has_input else "no_source_image_build_from_blank",
        "editing_strategy_policy": "Choose preserve-original-pixels, reconstruction, or hybrid before the one submission; no visual feedback or best-of selection.",
        "pil_allowed_import_roots": ["PIL", "math", "random", "colorsys", "copy", "numpy"],
        "pil_import_policy": "Only the listed module roots may be imported; collections and other modules are unavailable. Use built-in lists/dicts and allowed modules.",
        "raster_safety_contract": {
            "coordinates": "Pillow uses (x,y); NumPy uses [y,x] with shape (height,width,channels).",
            "empty_results": "Check detection results before indexing, min/max, reductions or unpacking.",
            "geometry": "Check crop/paste bounds, shapes, denominators and positive dimensions against the actual input.",
            "failure": "Fail explicitly if code cannot execute; do not silently return an unchanged input just to pass. Do not read additional files or answers.",
        },
        "answer_format": "First line exactly ROUTE=<one allowed backend>; remaining text is complete executable source. No Markdown fences or extra prose.",
        "final_artifact": "One PNG of the exact requested size. The runner saves it; do not select among images.",
        "backend_outputs": {name: _BACKENDS[name] for name in backends},
        "execution_limits": {
            "network": "disabled", "memory_watchdog_bytes": 8 * 1024**3,
            "combined_log_bytes": 16 * 1024**2,
            "wall_seconds": {name: 930 if name == "blender" else 120 for name in backends},
            "cpu_seconds": {name: 900 if name == "blender" else 90 for name in backends},
        },
        "submission_policy": {"model_calls": 1, "submissions": 1, "tools": 0, "technical_repairs": 0, "feedback": "none"},
    }


def _dimensions(value, label):
    if isinstance(value, str):
        match = re.fullmatch(r"\s*(\d+)\s*[xX×]\s*(\d+)\s*(?:px|pixels)?\s*", value)
        if match:
            value = [int(match[1]), int(match[2])]
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ProtocolError(f"Ambiguous image dimensions in {label}; specify integer width and height")
    if any(type(x) is not int or not 1 <= x <= 8192 for x in value):
        raise ProtocolError(f"Image dimensions in {label} must be integers in 1..8192")
    return tuple(value)


def _ratio(value, label):
    match = re.fullmatch(r"\s*(\d+)\s*[:/]\s*(\d+)\s*", str(value))
    if not match or int(match[1]) < 1 or int(match[2]) < 1:
        raise ProtocolError(f"Ambiguous image aspect ratio in {label}; specify positive width:height")
    return Fraction(int(match[1]), int(match[2]))


def _spec_constraints(spec, label):
    dims, ratios = [], []
    if spec is None:
        return dims, ratios
    if not isinstance(spec, dict):
        raise ProtocolError(f"Image {label} must be an object")
    if "width" in spec or "height" in spec:
        dims.append(_dimensions([spec.get("width"), spec.get("height")], label))
    for key in ("size", "resolution", "dimensions"):
        if key in spec:
            dims.append(_dimensions(spec[key], label + "." + key))
    for key in ("aspect_ratio", "aspect ratio"):
        if key in spec:
            ratios.append(_ratio(spec[key], label + "." + key))
    if "format" in spec and re.search(r"\d+\s*[:/]\s*\d+", str(spec["format"])):
        ratios.append(_ratio(spec["format"], label + ".format"))
    return dims, ratios


def _prompt_constraints(prompt):
    dims, ratios = [], []
    # Tolerates quoted JSON keys, including malformed JSON in original prompts.
    # Only explicitly labelled canvas/aspect fields count; object/grid numbers do not.
    labels = r"aspect[_ ]ratio|canvas[_ ]ratio|宽高比|纵横比|画幅比例|format"
    pattern = r"(?i)(?<![\w])(?P<label>" + labels + r")[\"']?\s*[:=：]\s*[\"']?(?P<value>[^\n,}\]]+)"
    for match in re.finditer(pattern, prompt):
        value = match["value"].strip().rstrip('"\'')
        found = re.findall(r"(?<![\d.])(\d+\s*[:/]\s*\d+)(?![\d.])", value)
        if not found and match["label"].lower() == "format":
            if re.search(r"(?i)portrait|landscape|widescreen|vertical|horizontal|竖版|横版|竖屏|横屏", value):
                raise ProtocolError("Ambiguous image format; specify its exact aspect ratio")
            continue  # PNG/SVG/other media-format labels are not aspect ratios.
        if not found:
            raise ProtocolError("Ambiguous explicit aspect ratio in original image instruction")
        ratios.extend(_ratio(x, "original instruction") for x in found)
        alternative = re.match(r"(?i)\s*,\s*(?:or|and|或|或者)\s*(\d+\s*[:/]\s*\d+)", prompt[match.end():])
        if alternative:
            ratios.append(_ratio(alternative[1], "original instruction alternative"))
    for match in re.finditer(r"(?i)(\d+\s*[:/]\s*\d+)\s+(?:aspect[ _]ratio|宽高比|纵横比)", prompt):
        ratios.append(_ratio(match[1], "original instruction"))
    # Exact pixel dimensions must be labelled as the output/canvas, not an object.
    pixel_pattern = r"(?i)(?:canvas(?: size)?|image size|output size|output dimensions|resolution|分辨率|画布尺寸|输出尺寸)[\"']?\s*[:=：]\s*[\"']?(\d+\s*[xX×]\s*\d+)(?:\s*(?:px|pixels))?"
    dims.extend(_dimensions(m[1], "original instruction") for m in re.finditer(pixel_pattern, prompt))
    try:
        parsed = json.loads(prompt)
    except (TypeError, ValueError):
        parsed = None
    if isinstance(parsed, dict):
        # Top-level numeric canvas width/height are explicit; nested object sizes are not.
        if "width" in parsed or "height" in parsed:
            dims.append(_dimensions([parsed.get("width"), parsed.get("height")], "original instruction"))
        if "output_spec" in parsed:
            d, a = _spec_constraints(parsed["output_spec"], "original instruction output_spec")
            dims.extend(d); ratios.extend(a)
    return dims, ratios


def resolve_image_size(task, input_size=None, output_spec=None):
    """Prefer explicit dimensions, then explicit ratio, then input size or square.

    Contradictory declarations are rejected, including metadata versus the
    original task. The prompt is inspected but never rewritten.
    """
    dims, ratios = [], []
    for spec, label in ((output_spec, "catalog output_spec"), (task.get("output_spec"), "task output_spec")):
        d, a = _spec_constraints(spec, label); dims.extend(d); ratios.extend(a)
    prompt_dims, prompt_ratios = _prompt_constraints(task.get("prompt", ""))
    dims.extend(prompt_dims); ratios.extend(prompt_ratios)
    if len(set(dims)) > 1 or len(set(ratios)) > 1:
        raise ProtocolError("Conflicting image output dimensions/aspect ratios; resolve the task contract before dispatch")
    size = dims[0] if dims else None
    ratio = ratios[0] if ratios else None
    if size and ratio and Fraction(*size) != ratio:
        raise ProtocolError("Image output dimensions conflict with the explicit original aspect ratio")
    if size:
        return size
    if ratio:
        scale = 1024 // max(ratio.numerator, ratio.denominator)
        if scale < 1:
            raise ProtocolError("Explicit image aspect ratio cannot fit the registered 1024-pixel render budget exactly")
        return _dimensions((ratio.numerator * scale, ratio.denominator * scale), "aspect ratio")
    return _dimensions(input_size if input_size is not None else (1024, 1024), "input/default canvas")
