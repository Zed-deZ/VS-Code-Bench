# 视频统一技术修复协议（0.4.3）

这是当前六模型实验的正式修复入口：`vcbench video-repair`。协议 ID 为
`uniform-video-technical-repair-v2`，独立于原始单轮和旧工具辅助轨道。
现有0.4.0/0.4.1的JSON submission格式不会被悄悄转换：本入口接收当前实验的
`### 文件名` + fenced code + `### Run` 格式，以及该答案对应的原始请求和执行证据。

完整流程是原始作答（第0轮）→执行→失败则反馈→第1至3轮修复。原始答复与执行由baseline阶段产生，本入口默认接续其所有失败题；原始成功题直接进入最终结果。

## 固定规则

- 每题保留原始任务、原始图片和原始请求参数。每次使用新的独立请求，在同一个user消息最后追加反馈。
- 反馈只含上一版完整答案、真实执行/校验日志、环境事实；没有人工建议、视觉质量反馈或评分器反馈。
- 最多3次有效技术修复；初始作答不计入。首次技术通过即停止，不强制跑满三轮。
- Sol/Astra/GLM各4并发，DeepSeek/MiMo/MiniMax各6；同模型不同批次必须共用slot目录。
- 请求体本地上限：Sol/Astra各256MiB，GLM50MiB，DeepSeek/MiMo/MiniMax不额外设置本地字节上限；上游自身输入限制仍保留。
- high、零工具；Sol/Astra/GLM/DeepSeek输出预算131072，MiMo/MiniMax128000。
- 先获得单题完整回执，再恢复并发。HTTP200本身不代表完整答复。回执模型身份必须与原始请求匹配；WorkBuddy聊天网关还须返回X-VCBench-Single-Turn: enforced-v1，未核验不视为完整答案。
- 临时上游失败、断流、未知回执独立归档并校验哈希；至少等待600秒并遵守更长的Retry-After，重新探测。
  这些请求不消耗有效技术轮次。明确内容过滤、输入上限和协议拒绝不循环重试。
- 原始作答执行未通过即进入第1轮修复；每次修复执行未通过继续下一轮，最多3轮修复，总计最多4份有效完整作答。
- 超时、OOM、资源或环境执行失败同样携带真实日志进入下一轮；原归因保留，不一概记为模型代码错误。
- 用户主动停止仍暂停；上游未获得完整答复先按传输重试规则处理，不消耗技术轮次。
- 修复答案独立保存，不覆盖原始单轮结果；技术通过不等于质量评分。
- 执行上限12，单题16CPU/64GiB/断网/3600秒；验证在独立只读CPU容器完成，完整解码并检查媒体规格。
  本独立执行入口保守地独占空闲A10卡，不动外部任务；因此实际并行可能少于12。
  它不接管实验服务器正在使用的共享GPU调度器，不能把两套执行器同时指向相同生产队列。

## 环境与输入

Linux、Python>=3.10、Docker与A10/NVIDIA驱动为前提。当前实验执行镜像的完整ID在
`vcbench/repair/profile.json`，此版本必须使用该镜像；旧仓库的Blender4.5.14环境不等价。
镜像单独发布，不能把wheel误认为已经包含23GB容器环境。按发布清单校验并`docker load`。
宿主驱动库目录必须含lib64、egl、vulkan目录，nvoptix.bin必须与宿主驱动匹配，二者只读挂载。
环境事实随包冻结，不能通过修改反馈谎称安装了其它版本。

输入目录为当前实验的冻结输入：`prepared/<uid>/prepared.json`及其原始素材，
`config/verification-policy.json`与包内版本相等。原始case至少包含
`answer/request.json`、`answer/answer.txt`、`execution-status.json`，以及执行日志和contract。
缺失日志会按原实验反馈函数表示为空；不能自行编造日志。数据集资源和既有baseline需另行提供。

## 使用

创建runtime.json，填入本机路径（不要写入API密钥）：

```json
{
  "image_id": "sha256:a4ea240e7df8d38e94243e03dc756bb244eb041fd59b8bd43a68190ed0ff1294",
  "execution_timeout_seconds": 3600,
  "gpu_lock_directory": "/absolute/shared/gpu-locks",
  "gpu_driver_library_directory": "/absolute/nvidia",
  "nvoptix_path": "/absolute/nvidia/nvoptix.bin"
}
```

默认扫描baseline中该模型所有已终态但未技术通过的原始答案；通过题不发送修复请求。可选UID清单用于限定子集，例如`["video-generation:example"]`。准备计划：

```sh
vcbench video-repair make-plan --family mimo --baseline-run /absolute/baseline-run \
  --inputs /absolute/frozen --runtime /absolute/runtime.json --slots /absolute/shared/slots \
  --wire chat --output plan.json
vcbench video-repair init --run /absolute/repair-run --plan plan.json
vcbench video-repair preflight --run /absolute/repair-run
```

preflight核验原始哈希、环境绑定并生成请求预览，不发请求。原始模型名和所有wire参数保持不变。
Sol/Astra使用responses；GLM使用messages；其余使用chat。
endpoint变量是完整API URL。凭据仅从环境读取；Sol/Astra实验使用sub2api p100组，包中不包含该组key。
messages默认bearer，必要时make-plan增加`--auth x-api-key`。

```sh
# 在本机安全设置VCBENCH_REPAIR_ENDPOINT和VCBENCH_REPAIR_KEY后：
vcbench video-repair run --run /absolute/repair-run
# 另一个进程执行已完成的答案；多个模型可追加多个--also-run：
vcbench video-repair execute --run /absolute/repair-run --also-run /absolute/other-model-run
```

run可重复执行以续跑，不重复发送已经完整的答复。孤立请求先标未知、冷却、归档，绝不直接重发。
执行中断保留原结果与归因，不自动重放可能仍存活的容器；获得执行失败终态后按剩余次数修复。创建run目录下的STOP可停止派发，已经发送的请求允许封存。
删除STOP并重用同一个run入口续跑；不要重建计划或清空轮次。

```sh
vcbench video-repair report --run /absolute/repair-run
vcbench video-repair export --run /absolute/repair-run --output final-manifest.json
```

只有终态run可导出。清单每UID只选一份最终完整答案；成功提前停止则选成功轮，否则选最后完整轮，
并保留未通过/停止标记及原始执行归因。清单引用本地答案和执行状态；它不是包含所有媒体的自包含交付包。
与原单轮成功题按模型+UID合并后用于最终协议评分，不将中间答案作为独立样本。
临时上游失败和缺失用量仍保存在本地审计记录，不因最终成功而抹除。

## 与当前实验一致性的证据

feedback函数AST、文件解析器AST及完整视频校验器哈希写入`protocol-parity.json`。
测试还将带长日志的实际反馈文本与冻结的实验函数逐字比较。日志截取规则保持前12000字节、
后18000字节，中间省略标记不变。当前实验新增128/9/last3/MiMo19均使用同一反馈函数。
本发布不改写已有实验、答案、轮次或生产程序，不自动发起新模型请求。

## 固定反馈提示词

```text
This is a technical repair attempt for the original task above. The previous solution failed execution or technical validation.
Fix the technical problems using the original task, environment, previous solution, and diagnostic evidence below.
Preserve the intended solution and all task requirements. Do not bypass validation or replace the requested result with a placeholder.
Use only the available software and local assets. Internet access is unavailable.
Return the complete revised solution, including every required file, using the original file-heading and fenced-code-block format. End with the complete command under ### Run.
No tools are available during this conversation. Your response will be executed after you finish responding.
No visual quality feedback is provided. Only technical execution and output validity are evaluated here.
```

其后依次追加`## Previous solution`、`## Execution diagnostics`、`## Relevant environment facts`，内容由保存证据生成。
