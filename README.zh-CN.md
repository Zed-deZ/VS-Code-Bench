<p align="center">
  <a href="https://arxiv.org/abs/2612.34255"><img src="assets/vs-code-bench.png" width="100%" alt="VS-Code Bench — 图像 523 题、视频 500 题、像素级视觉 350 题"></a>
</p>

<p align="center"><strong>Evaluating Coding Agents as General-Purpose Visual Problem Solvers</strong></p>

<p align="center">
  Lai Wei<sup>*</sup>, Yatai Li<sup>*</sup>, Junhao Zhou<sup>*</sup>, Xing Wang, Jin Wang, Xiaoyu Chen, Xuerui Qiu,<br>
  Xiangyu Zou, Jun Lan, Huijia Zhu, Weiqiang Wang, Yue Wang, Linghe Kong, Weiran Huang<sup>†</sup><br>
  <sub>* 共同第一作者　† 通讯作者</sub>
</p>

<p align="center">
  <a href="https://arxiv.org/abs/2612.34255"><strong>论文</strong></a> &nbsp;·&nbsp;
  <a href="https://huggingface.co/datasets/galaxyKr/VS-Code-Bench"><strong>数据集</strong></a> &nbsp;·&nbsp;
  <a href="#论文结果">论文结果</a> &nbsp;·&nbsp;
  <a href="#快速开始">快速开始</a> &nbsp;·&nbsp;
  <a href="#引用">引用</a> &nbsp;·&nbsp;
  <a href="README.md">English</a>
</p>

**同一个编程智能体，能画出三角形的中线、生成星系旋转的视频，还能估计画面中每个像素的运动吗？** 在 VS-Code Bench 中，智能体都通过编写和运行程序来作答。我们根据每道题的要求，评测程序输出的图像、视频或数值数组。

题集共 **1,373 题**，包括图像生成 275 题、图像编辑 248 题、视频生成 200 题、视频编辑 300 题，以及七类像素级视觉任务各 50 题。[Hugging Face 数据集](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench) 提供题面、输入清单和论文成绩，本仓库提供评测代码。

## 补上细胞核里的核仁，图上的文字会变吗？

[![植物细胞图编辑对比。左图为输入，中图误改了原有文字，右图用代码补上核仁并保留了原标注。](assets/cell-edit.png)](https://arxiv.org/html/2612.34255v1#S0.F1)

在这道 [GRADE 生物题](https://arxiv.org/html/2612.34255v1#S0.F1) 中，LongCat-Image-Edit 把原图的 “Cell Wall” 改成了 “Call Wall”。编程智能体在细胞核内画了一个椭圆，保留了周围的标注。查看程序就能找到这次局部编辑对应的绘图操作。

## 论文结果

### 图像与视频 · 400 道共同评测题

在[允许使用工具的对比实验](https://arxiv.org/html/2612.34255v1#S4.T3)中，GPT-6.3 Astra 搭配 Codex 在四个方向上的平均分均领先，差距最大的是图像编辑。各方向满分为 100 分，同一方向内对各来源等权平均。

| 任务 | 题数 | Astra + Codex | 生成模型最高分 | 对比模型 |
| --- | ---: | ---: | ---: | --- |
| 图像生成 | 103 | **83.81** | 61.10 | HunyuanImage-3.0-Instruct |
| 图像编辑 | 97 | **78.40** | 28.80 | HunyuanImage-3.0-Instruct |
| 视频生成 | 100 | **76.51** | 54.34 | MiniMax-H3 |
| 视频编辑 | 100 | **78.30** | 48.15 | MiniMax-H3 Ref2VA |

这组实验取自 1,023 道图像和视频题中的 **400 道**。[完整题集的评测成绩](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/results-media.csv) 来自另一组实验，运行设置见[论文表 1 和表 2](https://arxiv.org/html/2612.34255v1#S3.T1)。在部分画面真实感和运动自然度指标上，视觉生成模型仍有优势。

### 像素级视觉 · 349 道共同有效题

GPT-6.3 Astra 搭配 Codex 在七项任务中有五项领先对应的专项模型，异常检测持平，超分辨率落后。双目匹配和光流估计的每一对图像上，智能体的端点误差都更低。去噪的结果则对单个样本很敏感。去掉一张被完全复原的图像后，平均 PSNR 从领先 1.72 dB 变为落后 0.07 dB，详见[逐例分析](https://arxiv.org/html/2612.34255v1#S5.SS6)。

| 任务 | 题数 | 主要指标 | Astra + Codex | 专项模型得分 | 对比模型 |
| --- | ---: | --- | ---: | ---: | --- |
| 去噪 | 50 | PSNR ↑ | **30.9410** | 29.2252 | DnCNN-B |
| 超分辨率 ×2 | 50 | Y-PSNR ↑ | 29.8802 | **30.0895** | CARN-M |
| 边缘检测 | 50 | ODS ↑ | **0.8182** | 0.7803 | PiDiNet |
| 双目匹配 | 49 | EPE ↓ | **0.4292** | 2.8487 | MobileStereoNet-2D |
| 光流估计 | 50 | EPE ↓ | **0.4640** | 1.4900 | RAFT-Small |
| 语义分割 | 50 | mIoU ↑ | **0.8610** | 0.7305 | SAM 3 (fusion) |
| 异常检测 | 50 | Image AUROC ↑ | 1.0000 | 1.0000 | PatchCore ResNet-18 |

↑ 表示越高越好，↓ 表示越低越好。PSNR 的单位为 dB，EPE 的单位为像素。发布的 CV 题集包含 **350 题**，[论文表 4](https://arxiv.org/html/2612.34255v1#S4.T4) 只统计四种方法均有有效预测的 349 题。[查看全部 CV 指标](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/results-cv.csv)

## 快速开始

使用 Python 3.10 或更高版本。以下命令下载论文所用的题面、清单和结果表，核对题集并复算图像与视频的分项平均分。无需 GPU、模型 API 或渲染器。

```bash
git clone https://github.com/Zed-deZ/VS-Code-Bench.git
cd VS-Code-Bench
python -m pip install huggingface_hub
hf download galaxyKr/VS-Code-Bench --repo-type dataset --revision 369956743783793bec0ba8afdc31c9228c03ed83 --local-dir data
python bench.py check
python bench.py macro
```

核验通过后会显示

```text
1373 unique tasks. 1023 media, 350 CV, 349 in paper comparison.
```

检查项包括文件哈希、题面、题目分配及执行器目录。来源得分已保留两位小数，复算均分与论文可能相差 0.01 分。

## 运行评测

| 任务 | 准备输入 | 执行与评分 |
| --- | --- | --- |
| 图像与视频 | [来源和许可](media/THIRD_PARTY.md) · [完整运行包](https://www.modelscope.cn/datasets/jhZHou06/visual-coding-bench) | [执行器安装](media/QUICKSTART.md) · [评分器](media/docs/SCORERS.md) |
| 像素级视觉 | [上游数据集](cv/README.md) · [样本清单](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/selection-cv.csv) | [环境、导出与评分](cv/README.md) |

智能体每次只能接触当前题面和允许使用的输入。请将参考答案、评测配置、密钥和其他样本放在作答环境之外。

<details>
<summary><strong>图像与视频 · 获取 710 个输入文件</strong></summary>

请先核对各来源的使用条款。在仓库根目录运行以下命令，分别下载约 201 MB 和 3.30 GB 的压缩包，提取并校验 248 个图像输入文件和 462 个视频相关输入文件。

```bash
python bench.py inputs --track image
python bench.py inputs --track video
```

生成题没有附带输入文件。编辑题按数据记录中的角色和顺序读取 `workspace/inputs/<track>/<inputs[i].path>`。已有压缩包可用 `--cache /path/to/resources` 指定缓存目录。

</details>

<details>
<summary><strong>图像与视频 · 生成和评分</strong></summary>

在 Linux 下按[英文指南](README.md#run-an-evaluation)安装 0.4.3 执行器。原始目录有 2,299 个候选任务，请用 `--uid-list data/selection-media.json` 或分方向的 UID 清单限定论文题集。渲染需要完整运行包和 Docker。调用付费服务前，请检查模型及裁判配置。

评分前按来源配置外部裁判、权重、评分程序和参考数据。先核查缺失依赖和预测覆盖率，再按各来源规则处理失败及结构性排除，最后对同一方向内各来源等权平均。已有生成结果可按[英文说明](README.md#run-an-evaluation)提交预测清单。视频修复轮次见[修复协议](media/docs/UNIFORM_VIDEO_REPAIR.md)。

</details>

<details>
<summary><strong>像素级视觉 · 以去噪为例</strong></summary>

按 [CV 指南](cv/README.md) 在单独的 Python 3.10 环境安装依赖，进入 `cv/` 后运行以下命令。

```bash
python evaluate.py prepare --task denoising
python evaluate.py export --task denoising
```

每道题分别在新工作目录中作答，只提供导出的 `prompt.txt` 和 `input.npz`。将首题输出的 `prediction.npy` 保存为 `../predictions/denoising/test-001.npy`，其余依次编号。集齐 50 题后运行以下命令。

```bash
python evaluate.py verify --task denoising
python evaluate.py score --task denoising
```

七项任务合计 350 题，边缘检测需要额外编译 BSDS 评分器。复现论文四方共有的 349 题时加 `--subset paper`，仅排除 DeepSeek 缺失的双目视差样本 `stereo:test-020`（M2006-Baby3）。评测新方法时请单独报告实际覆盖率。

</details>

代码来源、许可与测试方法见[英文指南](README.md#run-an-evaluation)。第三方任务和素材仍遵循各自的使用条款。

## 引用

如使用 VS-Code Bench，请引用[论文](https://arxiv.org/abs/2612.34255)及对应的[图像和视频来源](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/references-benchmark_references.bib)与 [CV 来源](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench/blob/main/references-cv_sources.bib)。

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
