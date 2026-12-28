"""detect envelope 构造（契约 §2/§3）。发布本体在 edge.mqtt_bus.Bus。

设计：docs/02-tech-design/edge-pipeline.md §2.4。
M3 演进：发布合并到 Bus（单 MQTT 客户端——同 client_id 双连接会被
broker 互踢）；本模块保留纯函数 build_detect_envelope 供 main 构造
envelope 后走 Bus.publish_env（含 journal 冲刷路径）。
"""

from __future__ import annotations

from typing import Any

# 契约常量（contracts-v1 §1/§3）
TOPIC_TEMPLATE = "sf/{site}/edge/{sensor_id}/detect"
SCHEMA = "sf.v1"


def build_detect_envelope(site: str, sensor_id: str, ts: str, seq: int,
                           data: dict[str, Any]) -> dict[str, Any]:
    """构造 detect 消息 envelope（contracts-v1 §2/§3）。纯函数。

    ts 用数据集时间轴（frame.ts）——契约 §3 口径，供大屏/评测反推帧索引。
    """
    return {
        "schema": SCHEMA,
        "type": "detect",
        "site": site,
        "source": sensor_id,
        "ts": ts,
        "seq": seq,
        "data": data,
    }
