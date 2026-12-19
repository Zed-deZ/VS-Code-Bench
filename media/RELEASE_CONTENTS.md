# 发布文件清单

Visual Coding Bench 0.4.0，Linux x86_64 / Python3.10完整测评包。目标仓库jhZHou06/visual-coding-bench，公开发行版本0.4.0。

| 文件/目录 | 内容 |
|---|---|
| vcbench/、dist/ | 统一执行器源码和安装wheel |
| examples/ | API、Messages、CLI配置与统一视频runtime.json |
| scripts/setup_bundle.py | 校验、安全解包、离线安装和环境配置 |
| resources/image-package.tar.gz | 图片模块程序、539题、公开输入和配套评分资源 |
| resources/generation-package.tar.gz | 视频生成程序、1260题、提示、提交规则、评分来源接口 |
| resources/editing-support.tar.gz、editing-large.zip | 编辑协议及500题输入，支持100/300/500三个嵌套分档 |
| resources/video-renderer.tar.gz | 单一视频渲染镜像，包含Python、Node、Remotion、HyperFrames、Blender、OpenCV、Chromium、Three.js、FFmpeg |
| resources/blender-4.5.14-linux-x64.tar.xz | 图片Blender后端 |
| resources/three-0.180.0.tgz | Three.js发行源码及其许可，镜像中已安装 |
| wheelhouse/ | 60个离线Python依赖wheel |
| tests/、docs/ | 协议/执行/安装测试、客户端说明、评分支持和验收 |
| manifests/、各lock.json、release-manifest.json | 逐文件清单、来源、大小、版本和SHA-256 |
| README.md、QUICKSTART.md | 安装、首题、两种答题模式、批量和结果交付 |
| LICENSE、NOTICE、THIRD_PARTY.md | 新代码Apache-2.0及第三方条款 |

两种答题方式为单轮single-turn和工具辅助tool-assisted。视频共用一个环境；差别在是否给模型工具和执行反馈。单轮视频可先收集所有回复，再集中渲染。

full有2299个唯一UID，reference有1039。使用者提供自己的模型接口或CLI登录；部分来源评分需额外程序、权重或参考，缺项明确列出。

私人配置、凭据、实验答卷、成绩和后台监督程序不在发布目录。完整技术验收及文件数量以docs/release-validation.json和release-manifest.json为准。

答题、渲染和评分依赖的逐项核查见[依赖清单](docs/DEPENDENCIES.md)。
