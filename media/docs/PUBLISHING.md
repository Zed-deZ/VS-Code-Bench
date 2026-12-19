# 完整发行包

公开版本0.4.0。包内提供统一执行器、三类题集、公开输入、运行环境、模型配置模板、验证工具和评分接口。

- 命令使用 --mode single-turn（单轮答题）或 --mode tool-assisted（工具辅助答题）。
- 所有视频模式和客户端共用一个固定渲染镜像，随包提供 runtime.json。
- 图片支持 SVG、Pillow、Blender，按隔离执行规则运行。
- API选择Chat Completions、Responses或Messages；工具辅助答题还可选择Codex CLI或Claude Code。
- 单轮视频答题和渲染解耦；评分单独执行。
- 所有题目、程序、输入与依赖有文件哈希和版本记录。

新执行器代码采用Apache-2.0。第三方软件、题目及素材的条款与归属在THIRD_PARTY.md和资源清单中保留，不作为用户选择答题模式的步骤。

不发布个人密钥、配置、历史答卷、实验成绩或后台监督程序。专用评分权重和私有参考由评分操作者准备；各来源缺项如实报告。

完整安装见QUICKSTART.md，当前验收见VALIDATION.md。经用户确认上传后，还需从ModelScope独立下载核对发布清单。
