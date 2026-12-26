"""云端 MQTT 桥：订阅 sf/{site}/edge/+/detect，发布 cloud/* 主题。M1 实现。"""

from __future__ import annotations

# 契约常量（contracts-v1 §1）
SUB_DETECT = "sf/{site}/edge/+/detect"
PUB_TRACK = "sf/{site}/cloud/track"
PUB_ALERT = "sf/{site}/cloud/alert"
PUB_HEARTBEAT = "sf/{site}/cloud/heartbeat"
