# 架构文档索引

| 文档 | 内容 |
|---|---|
| [architecture-overview.md](architecture-overview.md) | 系统架构总览（SSOT）：逻辑架构、组件职责、部署拓扑、失效模式、非目标 |
| [contracts-v1.md](contracts-v1.md) | 消息契约 v1：MQTT 主题、payload schema、seq/时间约定、演进规则 |
| [adr/](adr/) | 架构决策记录：broker / detector / tracker / fusion / board / board-auth 六个已决项 |

变更纪律：契约变更先改 contracts-v1.md；架构级决策新增 ADR；两者都过 `git log` 可追溯。
