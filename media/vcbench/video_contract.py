"""Single-turn video submission rules shared by every author model."""
import copy
import json

from .core import ProtocolError, digest, read


def generation_contract(root, experiment):
    matches = [name for name in experiment["source_hashes"]
               if name.startswith("modules/07-execution-contract") and name.endswith(".md")]
    if len(matches) != 1:
        raise ProtocolError("Expected one source submission contract in the selected generation recipe")
    name = matches[0]
    path = root / "prompt" / name
    if path.resolve().parent != (root / "prompt/modules").resolve() or digest(path) != experiment["source_hashes"][name]:
        raise ProtocolError("Generation submission contract differs from the selected recipe")
    text = path.read_text(encoding="utf-8")
    # The native tool invocation and Finish sections cannot be performed in this track.
    if not all(marker in text for marker in ("\n## Submit\n", "\n## Finish\n", "\n## Coordinator enforcement and retained output\n")):
        raise ProtocolError("Unrecognized generation submission contract layout")
    submit = text.split("\n## Submit\n", 1)[1].split("\n## Finish\n", 1)[0].strip()
    # The schema and asset rules remain unchanged. Remove only the source's
    # standalone native-loop paragraph, which promises revisions unavailable here.
    paragraphs = submit.split("\n\n")
    submit = "\n\n".join(p for p in paragraphs
                         if not p.startswith(("Every submit is recorded,", "An explicit submit consumes")))
    submit += ("\n\nThe one submitted source object is frozen and executed offline. "
               "Execution results are recorded for the operator; no revision or finish response is requested.")
    enforcement = text.split("\n## Coordinator enforcement and retained output\n", 1)[1].strip()
    return f"Generation source schema and asset rules ({name}); single-turn lifecycle\n\n## Submit\n\n{submit}\n\n## Coordinator enforcement and retained output\n\n{enforcement}"


def editing_contract(root):
    prompt = root / "prompt"
    names = read(prompt / "manifest.json")["default_prompt_files"]
    contract = "07-execution-contract.md"
    if names.count(contract) != 1:
        raise ProtocolError("Expected one submission contract in the editing profile")
    files = [contract, *[n for n in names if n.startswith(("methods/", "options/"))
                         and n != "options/one-round.md"]]
    texts = []
    for name in files:
        path = (prompt / name).resolve(strict=True)
        if not path.is_relative_to(prompt.resolve()):
            raise ProtocolError("Editing contract outside the public prompt directory")
        texts.append(path.read_text(encoding="utf-8"))
    return "\n\n".join(texts)


def single_turn_packet(packet):
    """Remove tool-loop metadata, keeping the source packet untouched on disk."""
    public = copy.deepcopy(packet)
    for key in ("model", "reasoning_effort", "preparation_budget", "preview_spec",
                "formal_feedback_spec", "feedback_spec", "stop_rule", "iteration_policy",
                "max_submissions", "predecessor_round"):
        public.pop(key, None)
    for key in ("environment_manifest", "execution_budget", "formal_execution_budget"):
        value = public.get(key)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                continue
        if isinstance(value, dict):
            value.pop("documentation", None)
            value.pop("required_execution_host", None)
            value.pop("binding_origin", None)
            for field in ("max_submissions", "infrastructure_retries_per_frozen_submission",
                          "infrastructure_retry_shares_submission_time_limit",
                          "global_author_workers", "global_code_render_workers"):
                value.pop(field, None)
            public[key] = value
    if public.get("public_input_manifest") == public.get("public_asset_manifest"):
        public.pop("public_input_manifest", None)
    if "input_observations" in public:
        public["input_observations"] = "The original input observations are attached to this request."
    public["answer_protocol"] = {"version": "single-turn-authoring-v2",
                                "model_generations": 1, "tools": 0, "revisions": 0}
    return public


def single_turn_prompt(packet, rules, module):
    # Model identity is transport metadata, not a task input. Preserve the original packet on disk.
    public_packet = single_turn_packet(packet)
    sections = [
        "Single-turn video authoring. Submit one complete JSON object as the entire response. "
        "No Markdown fences or surrounding text. There are no model tools, preparation runs, "
        "feedback, revisions, or finish call. Submit the complete source in this response. "
        "The runtime inventory determines available libraries; source document names do not imply "
        "installed dependencies. Use the explicit installed-package inventory and environment "
        "instructions included here; do not assume unlisted packages or environment variables.",
        "Public task packet\n" + json.dumps(public_packet, ensure_ascii=False, sort_keys=True),
        "Effective execution policy: the submission runs in the declared offline container. "
        "Network access and auxiliary generative models remain unavailable even if quoted "
        "original task wording suggests downloading assets or pretrained models. Use only "
        "registered inputs and installed software. The original task wording is retained "
        "for provenance; it does not grant missing capabilities.",
        rules,
        "Task fidelity: implement the requested subjects, actions, relations and changes over time. "
        "Keep identities, geometry, composition and motion coherent across frames. Editing must "
        "preserve content outside the requested change. Choose a suitable installed backend; "
        "a camera move over a still image is not a substitute for requested subject motion.",
        "Use complete text source files with safe relative POSIX paths. No duplicate JSON keys, "
        "absolute paths, parent traversal, backslashes, or files in the reserved assets, node_modules "
        "or native_node_modules directories. Start command with an executable registered in the "
        "environment or its allowed basename. Keep the command an argv array; do not install anything. "
        "Submit exactly one candidate and follow the task packet's output specification.",
        'The assets array lists registered original binary dependencies, not things depicted in the video. '
        'For pure code drawing or animation with no binary asset dependencies, the file named by '
        'assets_manifest must contain {"assets":[]}. Keep code-generated SVG, geometry or frames in '
        'the submitted source or regenerate them at execution; do not invent asset IDs. Installed system fonts are runtime dependencies and do not need invented input-asset IDs. For every '
        'registered original actually used, copy its asset_id, runtime_path and sha256 (or original_sha256) from the '
        'public manifest and supply the required origin, intended_use and applicable provenance. '
        'The file named by preview_log must contain {"runs":[]} because no author preparations '
        'occurred. Supplied input observations are not author preview runs.',
    ]
    if module == "video-generation":
        sections.append("Generation requires action=submit and the task packet's output_path. "
                        "The frozen generation executor accepts at most 100 text files and "
                        "8,000,000 total UTF-8 source bytes. Use permitted installed backends; "
                        "respect the packet's network and generative-model restrictions.")
    else:
        sections.append("Edit only the declared public inputs under their registered paths. A "
                        "used source video, mask or reference is a binary dependency even if your "
                        "editing code is entirely procedural. Respect the selected method, offline "
                        "and auxiliary-model policies, temporal constraints and audio policy. Honor "
                        "task-specific timing and any additional file required by output_spec, "
                        "including solution.json when specified. The editing contract binds the "
                        "submit action and output path from task data; if you include either field "
                        "it must match. The runner will not correct the answer.")
    return "\n\n".join(sections)
