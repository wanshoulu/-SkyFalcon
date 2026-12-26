"""MQTT 发布（paho-mqtt，M1 接入）。设计：docs/02-tech-design/edge-pipeline.md §2.4。"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import paho.mqtt.client as mqtt

# 契约常量（contracts-v1 §1/§3）
TOPIC_TEMPLATE = "sf/{site}/edge/{sensor_id}/detect"
SCHEMA = "sf.v1"

log = logging.getLogger(__name__)


def build_detect_envelope(site: str, sensor_id: str, ts: str, seq: int,
                           data: dict[str, Any]) -> dict[str, Any]:
    """构造 detect 消息 envelope（contracts-v1 §2/§3）。纯函数，M1 发布器复用。"""
    return {
        "schema": SCHEMA,
        "type": "detect",
        "site": site,
        "source": sensor_id,
        "ts": ts,
        "seq": seq,
        "data": data,
    }


class MqttPublisher:
    """QoS1 发布器：seq 单调递增；断网环形缓冲接口预留（M3 激活）。

    M1 实现注：paho-mqtt import 延迟到 __init__ 运行时（M0 骨架 import 本模块零依赖）。
    """

    def __init__(self, host: str = "localhost", port: int = 1883,
                 site: str = "testbed", sensor_id: str = "eo-ir-01") -> None:
        self.host = host
        self.port = port
        self.site = site
        self.sensor_id = sensor_id
        self._seq = 0
        self._cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                client_id=f"sf-edge-{site}-{sensor_id}")
        self._cli.connect(host, port, keepalive=30)
        self._cli.loop_start()
        time.sleep(0.2)  # 连接建立

    def publish_frame(self, ts: str, frame_id: int,
                      detections: list[dict[str, Any]]) -> int:
        """发布一帧 detect 消息（QoS1），返回 seq。"""
        self._seq += 1
        env = build_detect_envelope(self.site, self.sensor_id, ts,
                                    self._seq, {
            "frame_id": frame_id,
            "frame_ts": ts,  # 契约 §3：数据集时间轴
            "detections": detections,
        })
        topic = TOPIC_TEMPLATE.format(site=self.site, sensor_id=self.sensor_id)
        info = self._cli.publish(topic, json.dumps(env), qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            log.warning("publish rc=%s topic=%s", info.rc, topic)
        return self._seq

    def close(self) -> None:
        self._cli.loop_stop()
        self._cli.disconnect()
