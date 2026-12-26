# 云巢 cloud

| 子模块 | 职责 | 设计文档 |
|---|---|---|
| `bridge/` | 云端 MQTT 统一收发（订阅 detect / 发布 track+alert+heartbeat） | architecture-overview §2.1 |
| `fusion/` | Stone Soup 融合跟踪（Kalman+NN，M2→JPDA） | fusion.md |
| `threat/` | 威胁分级规则 v1（只产建议，永不产执行指令） | threat-assessment.md |
| `board/` | 空情大屏（FastAPI+WS+Canvas） | board.md |

M0：包骨架可 import，无第三方依赖。M1：接入 paho-mqtt / stonesoup / fastapi。
