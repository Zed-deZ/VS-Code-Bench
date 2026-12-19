# 来源指标与评分支持

评分在答题之后独立执行。每份作品绑定模块、UID、文件和SHA-256；题目要求的附加文件也校验哈希。评分参考和分数不提供给答题模型。

| 模块 | 来源 | 支持与依赖 |
|---|---|---|
| 图片 | PaintBench | 随包评分程序和参考素材；已用真实输入的固定技术作品验证调用链 |
| 图片 | arena_t2i_hard、genexam、genpuzzle、grade、mmgr_image、risebench | 来源适配器与评分批处理程序；需要配置[ judge ]裁判接口，裁判模型按该评分协议设置 |
| 图片 | geneval2、genai_bench、qwen_image_bench | 专用评分接口；分别需要对应官方程序、模型权重/元数据或Q-Judger服务 |
| 视频生成 | avgen、compbench、conclvd、evalcrafter、mmmc、oscbench、phygenbench、scivbench、tcbench、vbench、vbench2、vmbench | 提供来源绑定、适配器与评分调度；在[scoring].generation_config配置各来源程序、权重和设备 |
| 视频编辑 | Agentic-VBench | 支持绑定题目专属judge.py，Assembly/Sequencing需要提交solution.json；其他类别配置对应实现 |
| 视频编辑 | AVE-Compass、BeyondMasks、CoVEBench、FiVE-Bench、IVEBench、OmniEdit-Bench、OpenVE-Bench、VACE-Benchmark、ViTeX-Bench | 提供逐来源评分协议与统一接入接口；需配置可执行评分实现及相应参考/权重 |

此表区分已提供接口和已具备的评分条件，**不代表所有来源已经安装齐全**。运行vcbench doctor查看本地缺项。

## 注册评分程序

```toml
[scorers."video-editing/FiVE-Bench"]
program = "/opt/evaluators/five_wrapper.py"
sha256 = "该程序的实际64位SHA256"
timeout = 1800
```

程序由评分操作者安装，答题模型无法替换。它接收一个请求JSON路径参数，字段包含uid、source、artifact、sha256、attachments与题集资源根目录package。成功时向标准输出写：

```json
{"uid":"请求UID","sha256":"请求作品SHA256","status":"scored","metrics":{"来源指标名":0.75}}
```

缺少参考或权重时返回相同绑定以及status=unavailable、reason=具体缺项；程序异常记failed。只有评分器实际给出0才记零分。

包装脚本需固定其调用的评分源码版本、权重和适用指标。[scoring].metric_manifest可提供每题应有指标路径，用于计算指标覆盖率；未提供时不虚构指标分母。

## 报告口径

逐来源列应评数、实评数、无作品、失败和依赖缺失。保留来源定义的分项和聚合，数据集统计与单题结果分列，不把不同量纲平均成总分。

外部作品用vcbench score --predictions导入，与运行内作品走同一评分入口。没有答题轨迹的作品不认证为单轮答题。

题目与评分协议来源记录保留在资源目录和THIRD_PARTY.md中。程序、权重或私有参考缺失时，本执行器不会从评分说明推造一个替代指标。
