# 隼脑 · 消息总线（MQTT 桥）

M1 阶段 `Bus` 只做三件事：连接 broker、订阅、发布。不做 QoS 协商、
不做持久化、不做重连风暴控制（见 docs/04-quality/milestones.md 的 M1 边界）。

## 设计

- 传输：`paho-mqtt`（MQTT 3.1.1，与 EMQX 兼容）。amqtt 留作本地回环 broker 的
  备选（见 tests/test_e2e_m1.py 的 fixture 说明）。
- 主题契约见 docs/01-architecture/contracts-v1.md：
  - 发布：`sf/{site}/edge/{sensor_id}/detect`
  - 订阅：`sf/{site}/cloud/track`、`sf/{site}/cloud/alert`
- 消息为 JSON；`payload_m` 字段用于契约测试的 schema 校验。
- 回放模式下速率不受 broker 限制（edge agent 本地节拍）。

## 使用

```python
from edge.mqtt_bus import Bus

bus = Bus(site="testbed", sensor_id="eo-01", broker_host="127.0.0.1")
bus.publish_detect(...)  # see contracts-v1.md for payload fields
bus.subscribe_tracks(cb)  # cloud tracks
```

## 注意

- `publish_detect` 的 conf 字段是检测置信度（0.3–1.0 区间）。
- 本模块不感知反制（761 号令红线）。
