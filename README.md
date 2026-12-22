<p align="center">
  <a href="https://arxiv.org/abs/2612.34255"><img src="assets/vs-code-bench.png" width="100%" alt="VS-Code Bench — 523 image tasks, 500 video tasks and 350 pixel-level vision tasks"></a>
</p>

<p align="center"><strong>Evaluating Coding Agents as General-Purpose Visual Problem Solvers</strong></p>

<p align="center">
  Lai Wei<sup>*</sup>, Yatai Li<sup>*</sup>, Junhao Zhou<sup>*</sup>, Xing Wang, Jin Wang, Xiaoyu Chen, Xuerui Qiu,<br>
  Xiangyu Zou, Jun Lan, Huijia Zhu, Weiqiang Wang, Yue Wang, Linghe Kong, Weiran Huang<sup>†</sup><br>
  <sub>* Equal contribution &nbsp; † Corresponding author</sub>
</p>

<p align="center">
  <a href="https://arxiv.org/abs/2612.34255"><strong>Paper</strong></a> &nbsp;·&nbsp;
  <a href="https://huggingface.co/datasets/galaxyKr/VS-Code-Bench"><strong>Dataset</strong></a> &nbsp;·&nbsp;
  <a href="#results">Results</a> &nbsp;·&nbsp;
  <a href="#quickstart">Quickstart</a> &nbsp;·&nbsp;
  <a href="#citation">Citation</a> &nbsp;·&nbsp;
  <a href="README.zh-CN.md">中文</a>
</p>

**Can a coding agent draw a triangle’s median, animate a spiral galaxy and estimate the motion of every pixel?** VS-Code Bench tests all three through the same interface. Agents write and run programs to produce images, videos or numerical arrays. We score each output using the criteria for its task.

The **1,373 tasks** cover image generation (275) and editing (248), video generation (200) and editing (300), and seven pixel-level vision tasks (50 each). The [dataset](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench) provides the prompts, input manifests and reference scores. This repository provides the evaluation code.

## One edit, two outcomes

A biology prompt asks the model to add the missing nucleolus to a plant cell diagram. What happens to the surrounding labels?

[![A plant cell before editing, after a generative edit that changes Cell Wall to Call Wall, and after a localized code edit that preserves the labels.](assets/cell-edit.png)](https://arxiv.org/html/2612.34255v1#S0.F1)

In this [GRADE example](https://arxiv.org/html/2612.34255v1#S0.F1), LongCat-Image-Edit changes “Cell Wall” to “Call Wall”. The coding agent draws an ellipse inside the nucleus and leaves the labels intact. The program shows exactly which pixels the edit targets.

## Results

### Image and video · 400 matched tasks

GPT-6.3 Astra with Codex scored highest in all four directions in this [tool-assisted comparison](https://arxiv.org/html/2612.34255v1#S4.T3). The largest difference was in image editing. Scores range from 0 to 100 and weight each source equally within a direction.

| Task | Cases | Astra + Codex | Best visual score | Visual model |
| --- | ---: | ---: | ---: | --- |
| Image generation | 103 | **83.81** | 61.10 | HunyuanImage-3.0-Instruct |
| Image editing | 97 | **78.40** | 28.80 | HunyuanImage-3.0-Instruct |
| Video generation | 100 | **76.51** | 54.34 | MiniMax-H3 |
| Video editing | 100 | **78.30** | 48.15 | MiniMax-H3 Ref2VA |

This comparison uses **400 of the 1,023 media tasks**. The [full image and video results](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/results-media.csv) use separate runs and settings ([Tables 1–2](https://arxiv.org/html/2612.34255v1#S3.T1)). Visual generators still lead on some appearance and motion metrics.

### Pixel-level vision · 349 common cases

GPT-6.3 Astra with Codex led the specialist on five of seven tasks, tied on anomaly detection and trailed on super-resolution. It had lower endpoint error on **every stereo pair and every optical-flow pair**. The denoising result was less robust. Removing one exact reconstruction turned a 1.72 dB lead into a 0.07 dB deficit ([case analysis](https://arxiv.org/html/2612.34255v1#S5.SS6)).

| Task | Cases | Primary metric | Astra + Codex | Specialist | Specialist model |
| --- | ---: | --- | ---: | ---: | --- |
| Denoising | 50 | PSNR ↑ | **30.9410** | 29.2252 | DnCNN-B |
| Super-resolution ×2 | 50 | Y-PSNR ↑ | 29.8802 | **30.0895** | CARN-M |
| Edge detection | 50 | ODS ↑ | **0.8182** | 0.7803 | PiDiNet |
| Stereo matching | 49 | EPE ↓ | **0.4292** | 2.8487 | MobileStereoNet-2D |
| Optical flow | 50 | EPE ↓ | **0.4640** | 1.4900 | RAFT-Small |
| Segmentation | 50 | mIoU ↑ | **0.8610** | 0.7305 | SAM 3 (fusion) |
| Anomaly detection | 50 | Image AUROC ↑ | 1.0000 | 1.0000 | PatchCore ResNet-18 |

Arrows show the better direction. PSNR is in dB and EPE is in pixels. The [four-method comparison](https://arxiv.org/html/2612.34255v1#S4.T4) uses the 349 cases with valid predictions from every method. The released split has **350**. See [all CV metrics](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/results-cv.csv).

## Quickstart

Use Python 3.10 or newer. These commands verify the paper split and recompute the media averages from the published source scores. They require no GPU, API key or renderer.

```bash
git clone https://github.com/Zed-deZ/VS-Code-Bench.git
cd VS-Code-Bench
python -m pip install huggingface_hub
hf download galaxyKr/VS-Code-Bench --repo-type dataset --revision 369956743783793bec0ba8afdc31c9228c03ed83 --local-dir data
python bench.py check
python bench.py macro
```

Expected check output

```text
1373 unique tasks. 1023 media, 350 CV, 349 in paper comparison.
```

The check covers file hashes, prompts, task assignments and the media executor catalog. The source scores are rounded, so a recomputed average can differ by 0.01.

## Run an evaluation

| Track | Get the inputs | Run and score |
| --- | --- | --- |
| Image and video | [Source terms](media/THIRD_PARTY.md) · [Runtime bundle](https://www.modelscope.cn/datasets/jhZHou06/visual-coding-bench) | [Executor setup](media/QUICKSTART.md) · [Scorers](media/docs/SCORERS.md) |
| Pixel-level vision | [Source datasets](cv/README.md) · [Selection](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/selection-cv.csv) | [Prepare, export and score](cv/README.md) |

Give the agent only the current prompt and permitted observations. Keep operator files, targets, credentials and other examples outside its workspace.

<details>
<summary><strong>Image and video · Fetch 710 input files</strong></summary>

Review the [source notices](media/THIRD_PARTY.md) and applicable dataset terms first. The media release is hosted on [ModelScope](https://www.modelscope.cn/datasets/jhZHou06/visual-coding-bench). The commands below download approximately 201 MB and 3.30 GB respectively. Each copies only the requested public input members and checks every SHA-256 digest.

```bash
python bench.py inputs --track image
python bench.py inputs --track video
```

Use `workspace/inputs/<track>/<inputs[i].path>` in the order and roles specified by each HF record. There are 248 image inputs and 462 video inputs. Generation tasks have no supplied input file. You can reuse already downloaded archives via `--cache /path/to/resources`.

</details>

<details>
<summary><strong>Image and video · Generate, score or evaluate existing outputs</strong></summary>

The [media executor](media/) is version 0.4.3. Its upstream catalog includes 2,299 candidates. Use the HF UID lists to select the **paper subset**. Run these commands from the repository root on Linux.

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

</details>

<details>
<summary><strong>Pixel-level vision · Run a denoising evaluation</strong></summary>

In a separate Python 3.10 environment, follow the [CV setup](cv/README.md). After installing the requirements, run the following from `cv/`.

```bash
python evaluate.py prepare --task denoising
python evaluate.py export --task denoising
```

For each of the 50 cases, give the agent the exported `prompt.txt` and `input.npz` in a fresh workspace. Save the returned `prediction.npy` at `../predictions/denoising/test-001.npy` for the first case, and so on.

```bash
python evaluate.py verify --task denoising
python evaluate.py score --task denoising
```

Across all seven tasks, preparation verifies 600 NumPy array members and the shared bank of 209 normal images. The full evaluation expects 350 predictions. Use `--subset paper` only to reproduce the original 349-case comparison, which excludes `stereo:test-020`. Report actual coverage for new methods.

</details>

<details>
<summary><strong>Provenance, third-party licenses and tests</strong></summary>

The media source is the published 0.4.3 source archive (SHA-256 `689afd8af7f02a76944471293fcba3a60eec905eb24fde1396e6b30f918ecc10`). Its [license](media/LICENSE) and [notice](media/NOTICE) cover the executor as described there. Upstream datasets and scoring packages retain their own terms. The CV code preserves the study's source selection and metric implementations, with a standalone CLI, explicit integer sizes and configurable storage. No bundled model credentials, model answers or private scoring targets are needed to inspect the task split.

Run `python -m pytest -q tests` from `media/` in its Linux environment and `python -m unittest discover -s tests` from `cv/` in its separate environment. A complete scoring run also needs the external resources listed above.

</details>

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
