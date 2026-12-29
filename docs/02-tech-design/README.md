# 技术设计（TDD）目录

> 分域技术设计。每份文档回答：输入输出、算法/流程、关键参数、失效模式、与契约的关系。
> 索引按里程碑顺序维护；实现偏离设计时必须回改本文档（文档是 SSOT，不是事后补丁）。

| 文档 | 域 | 里程碑 | 状态 |
|---|---|---|---|
| [edge-pipeline.md](edge-pipeline.md) | 隼脑：回放→检测→跟踪→发布 | M1 | v0.1 |
| [fusion.md](fusion.md) | 云巢：Stone Soup 融合跟踪 | M1 | v0.1 |
| [msim.md](msim.md) | 仿真：雷达/声学/RF 多源传感器模型与 EO 遮挡 | M2 | v0.1 |
| [edge-cloud-loop.md](edge-cloud-loop.md) | 边云闭环：难例回传 + OTA + 断网自治 | M3 | v0.1 |
| [threat-assessment.md](threat-assessment.md) | 云巢：威胁分级规则 v1 | M1 | v0.1 |
| [board.md](board.md) | 大屏：FastAPI+WS+Canvas+三维态势（Cesium 离线） | M1/M1.5 | v0.2 |
| [data-lake.md](data-lake.md) | 数据湖与回放库 | M2+ | 占位 |

架构层面的问题先看 [../01-architecture/architecture-overview.md](../01-architecture/architecture-overview.md)；消息字段看 [../01-architecture/contracts-v1.md](../01-architecture/contracts-v1.md)。
