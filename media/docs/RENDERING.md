# 渲染环境

视频使用一个固定镜像，所有客户端和答题方式共享。镜像完整 SHA-256 与文件系统身份保存在 runtime.json；安装时校验归档，运行时核对 Docker 身份。使用者不需要选择历史环境或自行补装库。

| 视频组件 | 版本 |
|---|---|
| Python | 3.10.12 |
| Pillow / NumPy | 12.3.0 / 2.2.6 |
| Node.js | 22.22.0 |
| Remotion / CLI / Renderer | 4.0.532 |
| React / React DOM | 19.2.0 |
| Chromium | 148.0.7778.96 |
| Three.js | 0.180.0 |
| Remotion Three / React Three Fiber | 4.0.532 / 9.8.2 |
| HyperFrames / GSAP | 0.8.114 / 3.13.0 |
| Blender | 4.5.14 LTS |
| OpenCV | 5.0.0.93 |
| FFmpeg / ffprobe | 4.4.2 |
| Puppeteer Core | 25.11.0 |
| p5 / p5.brush | 2.3.3 / 2.2.3 |

每个视频容器配置 8 CPU、16 GiB、最多512进程，使用非 root 用户并断网。模型代码在题目工作目录执行；共享资源只读。API和渲染并发由操作者按服务容量和机器资源设置。

图片使用隔离执行的 SVG、Pillow 和 Blender 后端。SVG使用 Node.js与 resvg 2.6.2；Blender为4.5.14。Python依赖由 wheelhouse.lock.json 固定。Linux 需要 bubblewrap、libseccomp 和可用的用户命名空间，不会降级为无隔离执行。

## 网络和素材

渲染容器始终断网。工具辅助视频生成的素材搜索/下载由外部受控工具执行，再将登记素材提供给容器；使用者需要允许宿主机访问 Wikimedia Commons。单轮模式不给模型素材搜索工具。视频编辑绑定题目公开的源视频、遮罩或参考输入。

## 运行说明

所有模型都会看到相同的已安装软件清单和命令路径：

- Remotion明确指定已安装的 Chromium，避免尝试下载浏览器。
- H.264 / yuv420p 输出使用 PNG 中间帧参数，避免 JPEG 中间帧导致色彩格式不符。
- Python使用3.10支持的API；模型需提交所需的全部文本配置文件。
- Three.js已安装，可使用登记的 Chromium 无头 WebGL2 参数。
- 执行器不会替模型补依赖、改命令或重新编码修复结果。

单轮答题的渲染阶段不读取模型凭据、不发模型请求。工具辅助模式按题目协议向模型返回执行和预览结果；两者共享同一个运行环境，但答题规则不同，成绩应分开报告。

依赖逐项核查、系统条件及尚缺的评分资源见[DEPENDENCIES.md](DEPENDENCIES.md)。
