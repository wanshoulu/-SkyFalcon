"""隼脑消息总线（MQTT 桥）。设计：docs/01-architecture/contracts-v1.md。

M1 职责：连接 broker、发布 detect、订阅 track/alert。
M3 职责：预构造 envelope 直发（journal 冲刷复用）+ seq 预分配。
传输 paho-mqtt（MQTT 3.1.1）；QoS 契约：detect 1、track/alert 1、heartbeat 0。
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

import paho.mqtt.client as mqtt


def utc_now_iso() -> str:
    """UTC ISO-8601 毫秒（契约 §2）。"""
    t = datetime.now(UTC)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


class Bus:
    """MQTT 总线客户端（发布方=边缘，订阅方=云端方向的消息）。"""

    def __init__(self, site: str, sensor_id: str, broker_host: str = "127.0.0.1",
                 port: int = 1883, keepalive: int = 30) -> None:
        self.site = site
        self.sensor_id = sensor_id
        self._seq = 0
        self._cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                client_id=f"sf-edge-{site}-{sensor_id}")
        self._cli.connect(broker_host, port, keepalive)
        self._cli.loop_start()
        time.sleep(0.2)  # 连接建立（M1：无重连风暴控制）

    # ---- envelope -------------------------------------------------------

    def _envelope(self, type_: str, data: dict[str, Any]) -> dict[str, Any]:
        self._seq += 1
        return {"schema": "sf.v1", "type": type_, "site": self.site,
                "source": self.sensor_id, "ts": utc_now_iso(),
                "seq": self._seq, "data": data}

    def _publish(self, topic: str, payload: dict[str, Any], qos: int) -> None:
        self._cli.publish(topic, json.dumps(payload), qos=qos)

    def publish_env(self, topic: str, env: dict[str, Any],
                    qos: int = 1) -> bool:
        """发布预构造 envelope（M3：journal 冲刷/detect 直发共用）。

        返回 publish 是否受理（rc==0）；断链时 False → 调用方落 journal。
        """
        info = self._cli.publish(topic, json.dumps(env, ensure_ascii=False),
                                 qos=qos)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def next_seq(self) -> int:
        """预分配单调递增 seq（供 main 直接构造 envelope 时复用）。"""
        self._seq += 1
        return self._seq

    # ---- detect（边→云，QoS1，每帧） ------------------------------------

    def publish_detect(self, frame_id: int, frame_ts: str,
                       detections: list[dict[str, Any]],
                       extra: dict[str, Any] | None = None) -> None:
        """发布一帧传感器级检测（契约 §3；v1.1 增补字段经 extra 合并进 data）。"""
        data = {
            "frame_id": frame_id,
            "frame_ts": frame_ts,
            "detections": detections,
        }
        if extra:
            data.update(extra)
        env = self._envelope("detect", data)
        self._publish(f"sf/{self.site}/edge/{self.sensor_id}/detect", env, qos=1)

    # ---- 订阅（云→屏方向消息；本类作为边缘侧仍可订阅，用于联调） ------

    def subscribe(self, topic: str, cb: Any) -> None:
        self._cli.on_message = None  # 单回调模式（M1）
        self._cli.message_callback_add(topic, cb)
        self._cli.subscribe(topic, qos=1)

    def close(self) -> None:
        self._cli.loop_stop()
        self._cli.disconnect()


__all__ = ["Bus", "utc_now_iso"]
