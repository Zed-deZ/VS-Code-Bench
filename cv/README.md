# Pixel-level evaluation

Use a separate Python 3.10 environment. Run these commands from `cv/` after downloading the [paper split](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench) to `../data` as described in the [root README](../README.md). The local `datasets` package implements source preparation. Install Hugging Face Datasets in a separate environment for exploring the JSONL files.

```bash
python3.10 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests
python evaluate.py prepare --task denoising
python evaluate.py export --task denoising
```

The preparation step uses curl and upstream downloads. Review source terms first. Omit `--task` for all seven families. Archive caches, raw targets and paired arrays go under `../.cv_coding_bench_private` by default. Set `CVBENCH_HOME` to an absolute directory to change this. Keep this directory separate from the model sandbox.

**Example layout.** For `denoising:test-001`, pass only `../workspace/cv/denoising/test-001/prompt.txt` and `input.npz` from that folder. Give anomaly tasks read-only access to `../workspace/cv/anomaly_detection/public_data` as `public_data/`. Start a fresh workspace for each assignment. The prompt specifies the array names, shapes and dtypes. Store the resulting `prediction.npy` as `../predictions/denoising/test-001.npy`. The evaluator reads numerical arrays with pickle disabled. It does not execute submitted code.

```bash
python evaluate.py verify --task denoising
python evaluate.py score --task denoising
python evaluate.py score --task denoising --allow-partial
```

By default each task requires 50 predictions. The diagnostic flag reports missing cases and scores only available predictions. Invalid shapes, dtypes, NaNs and out-of-range outputs still fail. AUROC requires both normal and defective examples. Use `--subset paper` to reproduce the original 349-case comparison membership. Only `stereo:test-020` (M2006-Baby3) is excluded. For a new comparison report each method's actual coverage and align on common valid cases.

## Tasks and metrics

| Task | Source | Main metric | Secondary |
| --- | --- | --- | --- |
| `denoising` | [BSD68](https://www.visinf.tu-darmstadt.de/research_vi/foe_main.en.jsp), Gaussian noise σ = 25 | PSNR ↑ | SSIM |
| `super_resolution` | [Urban100 ×2](https://github.com/jbhuang0604/SelfExSR/tree/8f6dd8c1d20cb7e8792a7177b4f6fd677633f598/data/Urban100/image_SRF_2) | Y-channel PSNR ↑ | Y-channel SSIM |
| `edge_detection` | [BSDS500 test](https://www2.eecs.berkeley.edu/Research/Projects/CS/vision/grouping/resources.html) | ODS ↑ | OIS |
| `stereo` | [Middlebury](https://vision.middlebury.edu/stereo/data/) | EPE ↓ | Bad2All, Bad2Noc |
| `optical_flow` | [MPI Sintel clean](https://sintel.is.tue.mpg.de/) | EPE ↓ | — |
| `segmentation` | [VOC 2012 val](https://www.robots.ox.ac.uk/~vgg/projects/pascal/VOC/voc2012/) | mIoU ↑ | Pixel accuracy |
| `anomaly_detection` | [MVTec AD bottle](https://www.mvtec.com/research-teaching/datasets/mvtec-ad) | Image AUROC ↑ | AUPRO |

For BSDS500 also install Python development headers and a C++ compiler on Linux. Run the following in the CV environment to download, checksum and build the pinned pixel correspondence implementation.

```bash
python -m pip install 'setuptools==69.5.1' 'Cython==0.29.37'
python -m scripts.prepare_upstream_assets
python evaluate.py score --task edge_detection
```

The [scorer](evaluators/upstream.py) uses all available boundary annotations and 99 thresholds. Super-resolution crops two pixels before luminance scoring. Disparity and flow are in pixels on the test grid. VOC ignores class 255 and accumulates a single confusion matrix. Anomaly detection uses the image maximum and the same confidence scale across samples. No mean across families is defined.

Each family retains ten earlier inputs and adds forty. Selection is deterministic. The download helpers use published archives or public mirrors and the frozen Sintel index. To reuse resources, put files in the locations used by [prepare](evaluate.py) before running it. A changed archive or image decoder can change inputs. Verify the reconstructed arrays against `selection-cv-arrays.json`. This checks every uncompressed NPY payload, so ZIP platform flags and compression differences do not change the result. The original full NPZ hashes are recorded separately.
