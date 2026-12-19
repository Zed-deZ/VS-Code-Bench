# 当前正式版本：0.4.3

# Visual Coding Bench 0.4.3

视频协议 v2：原始作答一次 + 最多三轮有效技术修复，通过即停。
执行失败（含超时、OOM、资源/环境执行失败）携带上一版完整答案及真实日志进入下一轮，直到通过或三轮耗尽。
默认扫描baseline所有失败题，可用UID清单限定子集；成功题不调用修复。
失败归因独立保留；用户主动停止仍暂停；临时上游失败不消耗有效轮次。
固定反馈提示词、图片输入、模型参数、解析器、校验器及执行镜像与0.4.2一致。
原始作答/执行由baseline阶段产生，video-repair接续失败题，不把修复调用误称原始作答。
复用已发布0.4.2的执行镜像分卷，不更改生产评测或既有结果。

运行说明见 docs/UNIFORM_VIDEO_REPAIR.md。

---

# Bench 0.4.2：正式视频统一技术修复

新增 `vcbench video-repair`，提示词、最多三轮、通过即停、上游冷却/续跑和技术校验与当前实验保持一致。
安装当前release的wheel，详见 [完整协议与运行步骤](docs/UNIFORM_VIDEO_REPAIR.md)。
新版源码/安装包在公开仓库 `releases/0.4.2`，历史资源与旧版本保留。
图像协议及原单轮接口继续保留；修复结果单独作为technical-repair轨道统计。

下面是原bench使用说明。旧版本号/旧下载地址描述的是历史发布，不能替代本页的新协议入口。

> This is the isolated 0.4.1 repair source. Read [repair and migration notes](REPAIR_NOTES.zh-CN.md) before starting a new run. Earlier ModelScope download links below describe the preserved 0.4.0 base bundle; they do not download this new repair. Original results and frozen runs must not be overwritten or resumed under a different version.

# Visual Coding Bench

统一的视觉编程测评工具。选择题集、模型和答题方式，即可生成图片或视频，导出作品清单，并按题目来源执行评分。

完整 Linux 发行包包含执行器、题目与公开输入素材、渲染环境、配置模板和离线 Python 依赖。模型由你的本地配置选择，不绑定具体服务商。

## 下载完整包

公开仓库：[jhZHou06/visual-coding-bench](https://www.modelscope.cn/datasets/jhZHou06/visual-coding-bench)。请下载完整目录，渲染镜像和输入素材不能省略。

也可使用 ModelScope 官方下载工具：

```sh
python3 -m pip install modelscope-hub
python3 -c "from modelscope_hub import HubApi; HubApi().download_repo('jhZHou06/visual-coding-bench', 'dataset', local_dir='./visual-coding-bench')"
cd visual-coding-bench
```

## 安装与第一题

先按 [安装指南](QUICKSTART.md) 准备 Linux 系统组件，再执行：

```sh
python3.10 scripts/setup_bundle.py --destination ./workspace --mode all
. ./workspace/env.sh
vcbench smoke --config workspace/model.toml
vcbench doctor --config workspace/model.toml --verify-inputs
```

在 workspace/model.toml 配置 API 协议、模型和输出上限；凭据通过环境变量提供。运行一道题：

```sh
vcbench run --module video-editing --split tiny --limit 1 \
  --mode single-turn --client api --config workspace/model.toml --run-id demo
vcbench report --config workspace/model.toml --run demo
```

不加 --score 就只答题和渲染。模型回复、实际请求、素材哈希、技术结果和作品路径会保存在该运行目录。

## 两种答题方式

| 答题方式 | 模型如何作答 | 客户端 |
|---|---|---|
| 单轮答题 single-turn | 每题独立空会话，只生成一次；没有工具、执行反馈或修改机会，回复后才执行作品 | API |
| 工具辅助答题 tool-assisted | 模型按题目权限调用工具，获得执行和预览反馈后继续作答 | API、Codex CLI、Claude Code |

视频单轮答题可以分开收集回复和渲染：

```sh
vcbench run --module video-generation --split small \
  --mode single-turn --client api --config workspace/model.toml \
  --run-id videos --stage answer --workers 4
vcbench render --config workspace/model.toml --run videos --workers 4
```

默认 --stage all 先收齐本批答复再渲染。--workers 控制 API 并发，--render-workers 控制随后渲染的并发。渲染阶段只读取保存的回复，不调用模型、不改代码或命令。图片单轮在收到该题回复后执行。

工具辅助答题示例：

```sh
vcbench run --module video-generation --split small --limit 1 \
  --mode tool-assisted --client codex --config workspace/model.toml --run-id assisted
```

图片每轮最多三次技术纠错，首次有效作品冻结。视频按题目工具协议预览和提交，以最后一次正式提交并完成结束操作为准。评分参考和分数不会提供给答题模型。

## 渲染环境

**所有视频题、答题方式和客户端共用一个视频渲染镜像。** Python、Node.js、Remotion、HyperFrames、Blender、OpenCV、Chromium、Three.js、FFmpeg 等已经安装，单容器 8 CPU / 16 GiB，渲染容器断网。无需选择基础镜像或依赖补丁版本。

图片提供 SVG、Pillow、Blender 三个后端，使用隔离执行。完整软件版本、命令和资源要求见 [渲染环境](docs/RENDERING.md)。

工具辅助的视频生成允许通过受控工具搜索和下载素材；视频编辑使用题目给定的输入。素材工具在容器外工作，所有实际渲染仍使用同一离线环境。单轮答题不向模型提供搜索或其他工具。

## 题集与批量执行

| 模块 | 分档 |
|---|---|
| 图片 | 539 题 |
| 视频生成 | small 200、medium 300、large 760，三个互斥分档 |
| 视频编辑 | tiny 100、small 300、large 500，三个嵌套分档 |

--suite full 共 2,299 个唯一 UID；--suite reference 为 539 图片＋200 生成＋300 编辑，共 1,039 题。可用 --uid 选单题，或 --uid-list selection.json 提供按顺序排列的 UID 数组。

```sh
vcbench list --suite full
vcbench run --uid-list selection.json --mode single-turn --client api \
  --config workspace/model.toml --run-id selected --stage answer --workers 4
```

同一运行续跑会跳过已领取任务；已发或发送状态未知的请求不会自动重发。输入、配置、程序和运行环境必须与开始时一致。报告区分未开始、答题中、待渲染、渲染中、完成及各类失败。

## 评分与作品交付

每个运行输出 predictions.jsonl，可交给独立评分者。评分可以单独执行：

```sh
vcbench score --config workspace/model.toml --run demo
vcbench score --config workspace/model.toml --predictions predictions.jsonl --out evaluated
```

外部作品每行提供 uid、artifact 和 sha256；题目要求的附加文件放在 attachments。外部作品可以评分，但没有答题轨迹时不能认证单轮规则。

各来源使用自己的指标，不将不同量纲混成一个总分。部分评分需要裁判 API、权重、GPU、私有参考或另行配置的程序；缺项报告不可评，不填零。详见 [评分支持表](docs/SCORERS.md)。

## 文档与可复现记录

- [安装和首题](QUICKSTART.md)
- [模型与客户端](docs/CLIENTS.md)
- [视频答题规则](docs/VIDEO_GENERATION.md)
- [渲染软件与资源](docs/RENDERING.md)
- [验收结果](docs/VALIDATION.md)

完整发行包支持 Linux x86_64 / Python 3.10。所有资源与依赖有文件哈希，运行记录保存实际环境和模型配置。CLI 自带系统指令与上下文管理会影响结果，应与答题模式和模型配置一起报告。

新执行器代码采用 Apache-2.0；第三方软件、题目和素材的条款见 THIRD_PARTY.md。

答题、渲染和评分依赖的逐项核查见[依赖清单](docs/DEPENDENCIES.md)。
