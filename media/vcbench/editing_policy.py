"""Resolve only explicit public path and whole-clip timing instructions."""
import re
from .core import ProtocolError


def output_policy(task):
    instruction = task["instruction"]
    assembly = instruction.startswith("# Video Assembly Task")
    ordering = instruction.startswith("# Video Ordering Task")
    workspace = "/workspace/" in instruction
    paths = set(re.findall(r"/workspace/output/[A-Za-z0-9_.-]+[.]mp4", instruction))
    if len(paths) > 1:
        raise ProtocolError("Ambiguous public output paths; specify one output video")
    output = next(iter(paths), None)
    if output is None:
        output = ("/workspace/output/solution.mp4" if assembly or ordering
                  else "/workspace/output/output.mp4") if workspace else "/work/video.mp4"
    operations = set(task.get("operation_keys", []))
    # Local object/camera speed changes do not authorize arbitrary clip length.
    # Only an explicit whole-video temporal request relaxes source duration.
    text = instruction.lower()
    clauses = re.split(r"[.!?;\n]", text)
    whole_clip = any(
        re.search(r"\b(entire|whole|full)\s+(video|clip|scene)\b", clause)
        and re.search(r"slow[- ]motion|playback\s+speed|(?:decrease|increase|change|reduce)\s+(?:the\s+)?(?:motion\s+)?speed|(?:slow|speed)\s+(?:down|up)", clause)
        for clause in clauses)
    dynamic = assembly or ordering or "playback.speed" in operations or (
        "motion.speed" in operations and whole_clip)
    return {"workspace_aliases": workspace, "assembly": assembly, "ordering": ordering,
            "dynamic_output": dynamic, "output_path": output}
