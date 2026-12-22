# VS-Code Bench 评测指南

[论文 · arXiv:2612.34255](https://arxiv.org/abs/2612.34255) · [Hugging Face 数据集](https://huggingface.co/datasets/galaxyKr/VS-Code-Bench) · [英文说明](README.md) · [CV 评分流程](cv/README.md) · [图像和视频评分器](media/docs/SCORERS.md)

论文共 1,373 题，包括图像生成 275 题、图像编辑 248 题、视频生成 200 题、视频编辑 300 题，以及七类像素级 CV 任务各 50 题。HF 提供题面、输入角色与哈希、来源及抽样清单、评分协议和论文结果表。使用第三方素材前请核对各自的使用条件。

## 核对题集

在仓库根目录运行以下命令。前四条只读取题目和结果表，无需模型服务。

```bash
python -m pip install huggingface_hub
hf download galaxyKr/VS-Code-Bench --repo-type dataset --revision 369956743783793bec0ba8afdc31c9228c03ed83 --local-dir data
python bench.py check
python bench.py macro
python bench.py inputs --track image
python bench.py inputs --track video
```

最后两条从项目的 [ModelScope 发行包](https://www.modelscope.cn/datasets/jhZHou06/visual-coding-bench) 获取约 201 MB 和 3.30 GB 的压缩包，并按题面顺序所需的路径提取 248 个图像文件、462 个视频相关文件。模型只接收当前题面和允许使用的素材。

## 运行评测

* 图像和视频使用 Linux 环境。按[英文说明](README.md)安装 0.4.3 执行器。渲染需要完整运行包及隔离环境。请用 `--uid-list data/selection-media.json` 或分方向的 UID 清单限定论文题集。原版目录有 2,299 个候选项。
* 评分时，按来源配置裁判、权重、第三方评分程序和参考数据。缺少依赖时程序会报告缺项。先核查覆盖率，按各来源规则汇总，最后对同一方向的来源等权平均。
* CV 使用单独的 Python 环境，在 `cv/` 下执行 `python evaluate.py prepare` 和 `python evaluate.py export`。按题独立作答，将输出放到 `predictions/<任务名>/test-001.npy` 等对应位置，再运行 `python evaluate.py score`。边缘检测需要额外编译 BSDS 评分器，详见 [CV 说明](cv/README.md)。
* CV 默认覆盖 350 题。复现论文四方共有的 349 题时加 `--subset paper`，仅排除 DeepSeek 缺失的双目视差样本 M2006-Baby3。各类按原指标单独报告。

## 引用

如使用 VS-Code Bench，请引用[论文](https://arxiv.org/abs/2612.34255)和所用任务的原始来源。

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
