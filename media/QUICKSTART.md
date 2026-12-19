# 0.4.2 视频统一修复

见 [统一视频技术修复](docs/UNIFORM_VIDEO_REPAIR.md)。新入口为 `vcbench video-repair --help`。

# 在新 Linux 机器上开始

本完整发行包面向 **Linux x86_64、Python 3.10**。自带执行器 wheel、离线 Python 依赖、题目输入和渲染镜像。使用其他 Python 版本时可安装源码，但不能直接复用这里的 CPython 3.10 二进制依赖。

## 1. 系统准备

需要可用的 Docker Engine、约 20 GB 可用磁盘（运行产物另计），至少能为一个视频容器提供 8 CPU / 16 GiB。Ubuntu 22.04 可先安装系统组件：

```sh
sudo apt-get update
sudo apt-get install python3.10 python3.10-venv ffmpeg nodejs bubblewrap tesseract-ocr \
  libseccomp2 libcairo2 libegl1 libgl1 libx11-6 libxi6 libxrender1 libxfixes3 libxkbcommon0
docker info
```

Docker 按系统官方方法安装，并确保当前账号有使用权限。图片渲染需要允许用户命名空间；若 bubblewrap 被系统策略禁止，doctor / 首题验收会报告隔离启动失败，执行器不会降级成无隔离执行。

## 2. 安装和自检

在下载完整的仓库目录执行：

```sh
python3.10 scripts/setup_bundle.py --destination ./workspace --mode all
. ./workspace/env.sh
vcbench smoke --config workspace/model.toml
vcbench doctor --config workspace/model.toml --verify-inputs
```

安装器逐一校验归档、wheel 和镜像 ID；安装不调用模型、不跑真实评分。依赖来自包内 wheelhouse，不需要访问 pip 或 npm。Docker 镜像已包含视频渲染依赖，Blender 也随包提供。可以用 --mode video 或 --mode image 仅安装相应资源；core 只安装执行器和最小自检样例。

doctor 的模型未配置、CLI 未安装、专用裁判缺失各自报告，不影响核对题集是否完整。完整题集应显示 image=539、video-generation=1260、video-editing=500，输入校验 errors=[]。

可进一步用确定性测试源码验证三类真实输入和执行器，**这不是模型成绩**：

```sh
python tests/execution_engines.py image workspace/model.toml
VCBENCH_API_MODEL=deterministic-fixture python tests/execution_engines.py video-generation workspace/model.toml
VCBENCH_API_MODEL=deterministic-fixture python tests/execution_engines.py video-editing workspace/model.toml
```

## 3. 配置模型并答题

编辑 workspace/model.toml，按服务协议设置 wire 和输出上限。API、Codex CLI、Claude Code 都从自己的本地配置读取模型，没有固定 GLM。接口凭据由环境变量提供，勿写入公开文件。

```sh
export VCBENCH_ENDPOINT='你的完整 API 请求地址'
export VCBENCH_API_MODEL='你的模型 ID'
read -rsp 'API key: ' VCBENCH_API_KEY; echo
export VCBENCH_API_KEY
vcbench run --module video-editing --split tiny --limit 1 \
  --mode single-turn --client api --config workspace/model.toml \
  --run-id demo --stage answer --workers 1
vcbench render --config workspace/model.toml --run demo --workers 1
vcbench report --config workspace/model.toml --run demo
```

答题完成后才执行渲染。每题一次 API 生成、零模型工具；渲染读原回复，不调用模型、不改命令。默认 --stage all 会依次完成两个阶段。输入视频的固定观察在请求前生成，不向模型回传其作品执行结果。

模型必须返回符合提交协议的完整文本文件和命令；API 成功不保证模型代码能渲染。JSON 围栏、缺少附件、代码错误等如实记录，不自动修复或重发。

所有视频运行统一使用随包镜像。工具辅助答题允许按题目权限使用素材和执行工具；单轮答题没有工具。工具辅助生成的素材工具需要宿主机可访问 Wikimedia Commons，渲染容器仍断网。Codex / Claude Code 需自行安装并登录，支持方式见 docs/CLIENTS.md。

## 4. 评分与交付

不加 --score 就只答题和渲染。每个运行产生 predictions.jsonl，可交给独立评分操作者。只重算分数时使用 vcbench score --run demo；外部作品使用 --predictions。

包内提供评分适配程序和接入契约，**没有承诺全部来源评分开箱即用**：部分来源需要裁判 API、官方权重、GPU 或私有参考；视频编辑若只有评分说明则仍需要外接实现。具体名单见 docs/SCORERS.md。缺项报告 unavailable，不填 0，也不合成跨来源总分。

分档：图片 539；视频生成 small=200 / medium=300 / large=760（互斥）；视频编辑 tiny=100 / small=300 / large=500（嵌套）。full 去重 2299，reference 为 1039。编辑只存一份 large.zip，按UID 和素材哈希服务三个分档，避免重复下载。

## 可复现边界

- 题目和执行器文件校验保持不变；资源归档清单见 manifests/。
- 公开包不会带入个人密钥、端点配置、私有实验成绩或模型历史答案。
- 已发或发送状态未知的请求不因续跑自动重发；主动重跑需新 run ID 并另记尝试。
- 新机器仍需系统依赖与自己的模型权限。没有 API 凭据也能安装、自检、枚举全题和运行确定性渲染测试。
