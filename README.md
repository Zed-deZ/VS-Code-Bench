# VS-Code Bench

**Evaluating Coding Agents as General-Purpose Visual Problem Solvers**

[Paper · arXiv:2612.34255](https://arxiv.org/abs/2612.34255) · [Dataset on Hugging Face](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench) · [CV evaluation](cv/README.md) · [Media scorers](media/docs/SCORERS.md) · [中文说明](README.zh-CN.md)

VS-Code Bench evaluates programs that generate and edit visual media or predict pixel-level arrays. This repository contains the evaluation tools. The [paper split](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/tree/main) fixes the task IDs, instructions, input hashes, and reference tables.

| Track | Generation | Editing | Pixel-level prediction | Total |
| --- | ---: | ---: | ---: | ---: |
| Image | 275 | 248 | | 523 |
| Video | 200 | 300 | | 500 |
| Computer vision | | | 7 × 50 | 350 |
| **Total** | **475** | **548** | **350** | **1,373** |

## Start with the paper split

Use Python 3.10 or newer. The following steps download only the task records, manifests and reported scores. They require no model API, GPU or rendering backend.

```bash
git clone https://github.com/Zed-deZ/VS-Code-Bench.git
cd VS-Code-Bench
python -m pip install huggingface_hub
hf download galaxyKr/VS-Code-Bench --repo-type dataset --revision 369956743783793bec0ba8afdc31c9228c03ed83 --local-dir data
python bench.py check
python bench.py macro
```

The check verifies file hashes, prompts, all 1,023 media assignments against the executor catalog, and the 350 CV assignments. The last command recomputes each direction's macro average from the rounded per-source scores. The last decimal may differ from the paper by 0.01.

## Get the model inputs

Review the [source notices](media/THIRD_PARTY.md) and applicable dataset terms first. The original media release is hosted on [ModelScope](https://www.modelscope.cn/datasets/jhZHou06/visual-coding-bench). The commands below download approximately 201 MB and 3.30 GB respectively. Each copies only the requested public input members and checks every SHA-256 digest.

```bash
python bench.py inputs --track image
python bench.py inputs --track video
```

Use `workspace/inputs/<track>/<inputs[i].path>` in the order and roles specified by each HF record. There are 248 image inputs and 462 video inputs. Generation tasks have no supplied input file. You can reuse already downloaded archives via `--cache /path/to/resources`.

For the other 350 assignments, [prepare CV inputs and evaluate predictions](cv/README.md). The CV recipe verifies the actual contents of all 600 NumPy array members and the shared bank of 209 normal images. Only pass the current example's prompt and authorized observations to the model. Keep operator data, private references, API credentials and other examples outside the model workspace.

## Evaluate images and videos

The [media executor](media/) is version 0.4.3. Its upstream catalog includes 2,299 candidates. Use the HF UID lists to select the **paper subset**. From the repository root on Linux:

```bash
python3.10 -m venv .venv-media
. .venv-media/bin/activate
python -m pip install './media[video]'
vcbench list --uid-list data/selection-media.json
vcbench list --uid-list data/selection-video-editing.json
```

For rendering, use Linux x86-64, Docker and the [full runtime bundle](https://www.modelscope.cn/datasets/jhZHou06/visual-coding-bench). Follow the [bundle setup steps](media/QUICKSTART.md) **inside the full download**, where the lock files, offline wheels and renderer archives live. Then use the 0.4.3 CLI installed above with the resulting operator configuration. Set `CONFIG` to the absolute path of that `model.toml` and configure the specific model and judges before running paid services.

```bash
vcbench doctor --config "$CONFIG" --verify-inputs
vcbench run --config "$CONFIG" --uid-list data/selection-image-generation.json \
  --mode single-turn --client api --run-id image-gen
vcbench score --config "$CONFIG" --run image-gen
```

To score existing outputs, place a JSONL manifest next to the artifacts and run `vcbench score --config "$CONFIG" --predictions predictions.jsonl`. Each record needs a selected `uid`, relative `artifact` path and its `sha256`. Include required sidecars, or an explicit missing record for an assigned failure. The external manifest selects the IDs to score. Check coverage against the HF list.

* [Technical repair](media/docs/UNIFORM_VIDEO_REPAIR.md) records up to three repair rounds after the original video attempt. Keep run budgets and authoring modes distinct.
* [Scoring adapters](media/docs/SCORERS.md) expose native metrics and missing dependencies. Some sources require an external judge, source-specific implementation, GPU, weights or references. The CLI records unavailable evaluations separately. Inspect these before computing paper-style scores.
* For the paper protocol, retain fixed denominators for applicable assigned failures, respect structural exclusions and native aggregation, then average sources equally within each direction. See the [video contract](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/protocol-video.json). To aggregate your own source scores, use `python bench.py macro --scores my-scores.csv` with columns `model,task,source,score`, one row per complete source on a 0–100 scale. This step expects native aggregation to have already been performed.

## Provenance and tests

The media source is the published 0.4.3 source archive (SHA-256 `689afd8af7f02a76944471293fcba3a60eec905eb24fde1396e6b30f918ecc10`). Its [license](media/LICENSE) and [notice](media/NOTICE) cover the executor as described there. Upstream datasets and scoring packages retain their own terms. The CV code preserves the study's source selection and metric implementations, with a standalone CLI, explicit integer sizes and configurable storage. No bundled model credentials, model answers or private scoring targets are needed to inspect the task split.

Run `python -m pytest -q tests` from `media/` in its Linux environment and `python -m unittest discover -s tests` from `cv/` in its separate environment. A complete scoring run also needs the external resources listed above.

## Citation

Please cite [VS-Code Bench](https://arxiv.org/abs/2612.34255) and the original sources listed in the dataset's [media bibliography](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/references-benchmark_references.bib) and [CV bibliography](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/references-cv_sources.bib).

```bibtex
@misc{wei2026vscodebenchevaluatingcoding,
      title={VS-Code Bench: Evaluating Coding Agents as General-Purpose Visual Problem Solvers},
      author={Lai Wei and Yatai Li and Junhao Zhou and Xing Wang and Jin Wang and Xiaoyu Chen and Xuerui Qiu and Xiangyu Zou and Jun Lan and Huijia Zhu and Weiqiang Wang and Yue Wang and Linghe Kong and Weiran Huang},
      year={2026},
      eprint={2612.34255},
      archivePrefix={arXiv},
      primaryClass={cs.CV},
      url={https://arxiv.org/abs/2612.34255},
}
```
