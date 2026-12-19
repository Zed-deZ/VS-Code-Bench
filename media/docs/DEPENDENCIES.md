# 依赖核查与安装范围

本发行包覆盖 539 道图片题、1,260 道视频生成题、500 道视频编辑题，共 2,299 个去重 UID。输入审计逐题检查公开素材和绑定，全部通过。依赖核查按模块协议中的后端、执行边界和评分来源进行；不把所有可能的第三方库当作默认环境。

## 答题与渲染

| 模块／路线 | 随包条件与实测 |
|---|---|
| 图片 SVG | Node.js、resvg 2.6.2、隔离执行；实际 PNG 输出通过 |
| 图片 Pillow | Python、Pillow、NumPy与固定依赖；实际 PNG 输出通过 |
| 图片 Blender | Blender 4.5.14 LTS；隔离环境内 CPU Cycles 输出通过 |
| 视频通用 | FFmpeg/ffprobe、H.264/yuv420p、Pillow、NumPy、OpenCV 5.0.0.93；视频和 AAC 音频全量解码通过 |
| 视频 Remotion／Three | Remotion 4.0.532、React 19.2.0、Three 0.180.0、@remotion/three 4.0.532、@react-three/fiber 9.8.2；断网 ThreeCanvas 导出通过 |
| 视频 HyperFrames | HyperFrames 0.8.114、GSAP 3.13.0、已安装 Chromium；原生断网导出通过 |
| 视频 Blender | Blender 4.5.14 LTS；断网 CPU Cycles 场景渲染通过 |
| 视频任务绑定 | 真实生成题及真实编辑题输入的确定性技术作品通过统一提交、渲染和输出检查；不是模型解题质量测试 |

所有视频路线在同一镜像内。此前环境遗漏的 Blender、HyperFrames、GSAP、OpenCV 以及 Remotion Three 集成已补入；真实软件版本和路径在 runtime.json，npm 解析与完整性记录在 manifests/renderer-addons-package-lock.json。安装后不需要模型临时下载依赖。

视频容器8 CPU、16 GiB、断网；/tmp为2 GiB、共享内存1 GiB。CPU数值库线程上限随容器配置为8。Linux执行说明由所有模型共享，未加载历史Windows运行路径。执行器不修改模型提交，不自动转码补救，不重新调用模型纠错单轮答案。

## 机器和外部服务仍需配置

- Linux x86_64、Python 3.10、Docker、宿主机FFmpeg/ffprobe；图片路线还需Node.js、bubblewrap、libseccomp与可用用户命名空间。QUICKSTART列出安装命令；程序不降级为无隔离执行。
- 模型API凭据由使用者提供。Codex／Claude Code客户端需自行安装并配置，未捆绑账号和令牌。
- 工具辅助视频生成的在线素材工具需要访问Wikimedia Commons。此次服务器直连检查出现TLS握手超时，不能把该服务器的在线素材通道标为就绪；离线渲染和单轮答题不受此网络检查影响。
- 辅助视觉模型默认禁用。SAM等权重没有加入答题容器；这是协议边界，并非漏装。开启其他实验条件须另行固定程序、权重和输入权限。

## 评分端尚未齐备

| 来源 | 尚需配置／提供 |
|---|---|
| 图片 PaintBench | 评分程序与公开参考已随包；真实输入技术样例已评分 |
| 图片 arena_t2i_hard、genexam、genpuzzle、grade、mmgr_image、risebench | 评分协议指定的裁判模型及API凭据；MMGR Sudoku还依赖Tesseract |
| 图片 GenEval2 | 对应官方评分程序及Qwen3-VL-8B-Instruct检查点 |
| 图片 GenAI-Bench | 对应CLIP/Flan-T5权重、缓存和提示元数据 |
| 图片 Qwen-Image-Bench | Q-Judger服务与对应模型环境 |
| 视频生成12来源 | 已有源码/适配器；需逐来源部署解释器、权重、配置和必要的裁判接口，不能仅凭目录存在标为可评分 |
| 视频编辑10来源 | 已有协议和接入接口；仍需可执行来源评分程序、参考/权重绑定。Agentic-VBench须固定题目judge.py、配套环境和附件，校验器要求OpenCV 4.13.x、NumPy<3，使用独立评分环境 |

视频生成的依赖各不相同：CompBench含moviepy==1.0.3及LLaVA环境；VBench/VBench2、EvalCrafter、PhyGenBench、SciVBench、VMBench、ConCLVD等需要其模型资源；MMMC、OSCBench、TCBench等需要对应裁判配置。各自版本记录和部署模板保存在题集的config/evaluators、eval和评分协议中。不要把它们混装进答题容器。

视频编辑随附source_dependencies.json明确有16项外部评分源码依赖未随题包提供，部分只有树哈希或尚待固定版本。不能用Markdown说明替代这些可执行程序，也不能凭说明自行发明指标。

缺程序、参考、权重或接口权限时输出unavailable及具体原因，不填零，不与真正评出的零分混淆。完整逐来源接入说明见SCORERS.md。

## 复查

安装并载入env.sh后，运行：

```bash
vcbench doctor --config model.toml --verify-inputs
```

doctor检查实际渲染依赖与系统隔离，逐题验证输入；不发送模型请求。发布验证只使用确定性技术样例，不消耗真实模型调用，不修改既有实验。
