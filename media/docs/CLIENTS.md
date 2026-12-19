# 模型与客户端配置

公开执行器不绑定模型。API、Codex CLI和Claude Code均从本地TOML或明确指定的环境变量读取模型。

| 答题方式 | API | Codex CLI | Claude Code |
|---|---|---|---|
| single-turn 单轮 | 支持 | 不用于单轮认证 | 不用于单轮认证 |
| tool-assisted 工具辅助 | 支持 | 支持 | 支持 |

普通CLI事件流不能证明底层只有一次生成、零工具。单轮实验请使用API；调用一次CLI不等于单轮实验。

API支持Chat Completions、Responses和Messages，配置wire分别为chat、responses、messages。endpoint_env指向完整请求地址，key_env指向凭据变量，model或model_env指定模型。输出上限、推理强度和超时由本地配置明确设置，并应满足所选服务的能力。

```sh
vcbench run --suite sample --mode single-turn --client api --config model.toml --run-id api-sample
vcbench run --suite sample --mode tool-assisted --client codex --config model.toml --run-id codex-sample
vcbench run --suite sample --mode tool-assisted --client claude --config model.toml --run-id claude-sample
```

CLI需自行安装并登录；binary可指定路径。视频工具辅助模式只向CLI开放本题的私有MCP工具，屏蔽其额外shell、网页搜索等入口。模型看到的题目工具和环境说明由测评程序统一提供。

examples/one-model-three-clients.toml演示用同一模型连接三个客户端。若服务仅提供Chat Completions，可使用显式配置的协议桥接；必须记录中转边界。客户端能够证明发往所配置端点的请求次数，不能证明不透明中转内部的请求次数。

环境中已有的CLI兼容性验证包括Codex CLI 0.162.1与Claude Code 2.1.150。更新CLI可能影响参数、系统指令或上下文管理，应重新运行对应技术夹具并记录版本。配置和记录里只保存凭据变量名，不保存密钥值。
