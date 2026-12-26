# 天隼 SkyFalcon · 架构总览

> 版本 v0.1（M0）。本文是系统架构的唯一真理源（SSOT），组件契约见 `contracts-v1.md`。

## 1. 定位

端云协同的反无人机 AI 系统研究/开发平台。当前目标：**M1 桌面级端到端 POC** —— 数据集回放 → 边缘检测+跟踪 → MQTT(EMQX) → 云端 Stone Soup 融合 → Web 空情大屏，`docker compose up -d` 一键起。

三条铁律（继承自调研结论）：
1. 感知做实，反制只留接口；
2. 野外鲁棒优先于受控精度；
3. 端云三闭环（联合推理 / 增量学习 / 断网自治）。

## 2. 逻辑架构

```
┌─────────────────────────────────────────────────────────────────────────┐
│                            云巢 Cloud                                   │
│  ┌───────────────┐   ┌──────────────────┐   ┌──────────────────────┐  │
│  │ fusion-engine │   │ threat-assess    │   │ situation-board      │  │
│  │ Stone Soup    │──▶│ 威胁分级 (规则v1)  │──▶│ 大屏 API + WS 推送    │  │
│  │ 多目标融合跟踪 │   │ 威胁→建议(无执行)   │   │ (FastAPI + 静态页)    │  │
│  └───────▲───────┘   └────────▲─────────┘   └──────────▲───────────┘  │
│          │  sf/{site}/cloud/track|alert              │                │
│          │ (发布)                                  HTTP/WS           │
│  ┌───────┴───────────────────────────────────────────┴───────────┐    │
│  │                    mqtt-bridge (统一收发)                     │    │
│  └───────▲───────────────────────────────────────────────────────┘    │
│          │ 订阅 sf/{site}/edge/+/detect                               │
└──────────┼────────────────────────────────────────────────────────────┘
           │ MQTT 5.0 over EMQX  (skyfalcon/testbed)
           │
┌──────────┴────────────────────────────────────────────────────────────┐
│  隼眼+隼脑 Edge (sensor hub → inference → tracker → mqtt publisher)    │
│  ┌────────────┐    ┌──────────────┐    ┌──────────┐    ┌──────────┐  │
│  │ replay-src │──▶│ detector     │──▶│ tracker  │──▶│ publisher │  │
│  │ 数据集回放  │    │ YOLOv8n/11n  │    │ ByteTrack│    │ MQTT 发布 │  │
│  └────────────┘    │ (回放离线推理) │    │ IoU关联   │    └──────────┘  │
│                    └──────────────┘    └──────────┘                   │
└───────────────────────────────────────────────────────────────────────┘
```

### 2.1 组件职责（M1 版）

| 组件 | 目录 | 职责 | 输入 | 输出 |
|---|---|---|---|--- |
| replay-src | `edge/source/` | 数据集帧回放（时间对齐） | Anti-UAV IR 视频帧 | 帧序列+时间戳 |
| detector | `edge/detect/` | 目标检测（回放离线推理） | 帧 | bbox+cls+conf |
| tracker | `edge/track/` | 多目标跟踪（IoU/ByteTrack 级） | 检测序列 | 边缘航迹 |
| publisher | `edge/publish/` | MQTT 发布、断网缓存 | 边缘航迹 | detect 主题消息 |
| fusion-engine | `cloud/fusion/` | Stone Soup 融合跟踪 | detect 消息 | 融合航迹 |
| threat-assess | `cloud/threat/` | 威胁分级（规则 v1：运动学+场地） | 融合航迹 | 威胁标签+建议 |
| situation-board | `cloud/board/` | 大屏 API + WebSocket 推送 | track/alert | HTTP/WS |
| mqtt-bridge | `cloud/bridge/` | 云端统一 MQTT 收发 | detect 主题 | track/alert 主题 |

## 3. 物理部署（M1）

单机 Docker Compose，4 服务 + 1 大屏端口：

| 服务 | 镜像 | 端口 |
|---|---|---|
| emqx | emqx/emqx:5.x | 1883 (MQTT), 8083 (WS), 18083 (Dashboard) |
| edge-node | skyfalcon/edge (build) | — |
| cloud-fusion | skyfalcon/cloud (build) | — |
| skyboard | skyfalcon/board (build) | 3000 (HTTP/WS) |

数据流：`edge-node --detect--> emqx --> cloud-fusion --track/alert--> emqx --> skyboard`。

## 3a. 数据湖与回放（M1 范围）

M1 明确**不含**数据湖/回放库；回放 = 磁盘上的数据集文件直接由 `edge/source/replay.py` 按时间戳对齐输出。数据湖（加封写入、查询、断网同步）列入 M2+ 技术设计 `docs/02-tech-design/data-lake.md`（占位）。

## 4. 主题与消息契约（摘要）

| 主题 | 方向 | 内容 |
|---|---|--- |
| `sf/{site}/edge/{sensor_id}/detect` | 边缘→云 | 传感器级检测/跟踪帧 |
| `sf/{site}/cloud/track` | 云→大屏 | 航迹点：融合航迹的当前点+平滑 |
| `sf/…/cloud/alert` | 云→大屏 | 威胁告警（创建/升级/降级/解除） |
| `sf/…/cloud/heartbeat` | 云→大屏 | 心跳 |

完整字段契约（JSON Schema）见 `contracts-v1.md`。规则：先改契约文档 → 再改代码 → 再补契约测试（`tools/check_contracts.py`）。

## 5. 失效模式与降级

| 失效 | M1 对策 |
|---|--- |
| MQTT broker 掉线 | 边缘本地环形缓冲，恢复后按序重发（断网自治雏形） |
| 检测器漏检 | Stone Soup 融合预测跨过短间隙（OOSM 处理） |
| 云端过载 | M1 不做水平扩展，fusion 单进程 + 队列缓冲 |

## 6. 非目标（M1）

- 不做真实传感器接入（RF/雷达/声学接入是 M2+）；
- 不做模型训练与 OTA（M3+）；
- 不做多站点联邦（M4+）；
- 不做反制执行（永远不做，只留接口与建议）。

## 7. 技术选型决策（ADR 索引）

| 决策 | 结论 | 详见 |
|---|---|---|
| 消息骨干 | EMQX (MQTT 5.0)，备选 Zenoh | `adr/ADR-001-broker.md` |
| 边缘检测器 | YOLOv8n/YOLOv11n + TensorRT（POC 用 CPU/GPU 通用路径） | `adr/ADR-002-detector.md` |
| 边缘跟踪 | ByteTrack 级 IoU 关联（自实现，避免 AGPL 依赖） | `adr/ADR-003-tracker.md` |
| 云端融合 | Stone Soup（MIT 许可，工业级多目标融合跟踪） | `adr/ADR-004-fusion.md` |
| 大屏 | 自研轻量 FastAPI + WebSocket + Canvas，不引入 ThingsBoard | `adr/ADR-005-board.md` |

> ADR 均为占位骨架，M1 实现前逐个充实。
