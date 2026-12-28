"""云端 MQTT 桥：订阅 edge→cloud 上行主题，发布 cloud/* 主题。

M1：detect 消费 + track/alert/heartbeat 发布。
M3 增补：订阅 hard（难例回传）与 ota_ack（回执）；publish_ota 下发。
上行数据统一进同一 inbox 队列，由 cloud 主循环按 type 分发。
"""

from __future__ import annotations

import json
import queue
import threading
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.client import CallbackAPIVersion

# 契约常量（contracts-v1 §1）
SUB_DETECT = "sf/{site}/edge/+/detect"
SUB_HARD = "sf/{site}/edge/+/hard"
SUB_OTA_ACK = "sf/{site}/edge/+/ota_ack"
PUB_TRACK = "sf/{site}/cloud/track"
PUB_ALERT = "sf/{site}/cloud/alert"
PUB_HEARTBEAT = "sf/{site}/cloud/heartbeat"
PUB_OTA = "sf/{site}/cloud/ota"


class CloudBus:
    """paho 同步客户端 + 回调线程 → 内部 queue 喂云端主循环。

    publish_* 方法线程安全（paho 线程安全），供主循环调用。
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 1883,
                 site: str = "testbed") -> None:
        self.site = site
        self._seq = 0
        self._lock = threading.Lock()
        self.inbox: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1000)
        self._client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=f"cloud-{site}")
        self._client.on_message = self._on_message
        self._client.on_connect = self._on_connect
        self._host, self._port = host, port

    # ---- 生命周期 -------------------------------------------------------

    def start(self) -> None:
        self._client.connect(self._host, self._port)
        self._client.loop_start()

    def stop(self) -> None:
        self._client.loop_stop()
        self._client.disconnect()

    def _on_connect(self, client: mqtt.Client, userdata: Any,
                    flags: Any, reason_code: Any, properties: Any = None) -> None:
        site = self.site
        topics = [
            (SUB_DETECT.format(site=site), 1),
            (SUB_HARD.format(site=site), 1),
            (SUB_OTA_ACK.format(site=site), 1),
        ]
        client.subscribe(topics)
        print(f"[cloud-bus] connected, subscribed {[t for t, _ in topics]}")

    def _on_message(self, client: mqtt.Client, userdata: Any,
                    msg: mqtt.MQTTMessage) -> None:
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return  # 非 JSON 直接丢（契约外消息）
        try:
            self.inbox.put_nowait(payload)
        except queue.Full:
            print("[cloud-bus] inbox full, dropping (consumer too slow)")

    # ---- 发布（契约 envelope）-------------------------------------------

    def _next_seq(self) -> int:
        with self._lock:
            self._seq += 1
            return self._seq

    def publish_track(self, track_payloads: list[dict[str, Any]],
                      ts: str) -> None:
        for payload in track_payloads:
            envelope = {
                "schema": "sf.v1", "type": "track", "site": self.site,
                "source": "fusion-01", "ts": ts, "seq": self._next_seq(),
                "data": payload,
            }
            self._publish(PUB_TRACK.format(site=self.site), envelope)

    def publish_alert(self, alert_payload: dict[str, Any], ts: str) -> None:
        envelope = {
            "schema": "sf.v1", "type": "alert", "site": self.site,
            "source": "fusion-01", "ts": ts, "seq": self._next_seq(),
            "data": alert_payload,
        }
        self._publish(PUB_ALERT.format(site=self.site), envelope)

    def publish_heartbeat(self, lag_ms: float, fps: float, ts: str) -> None:
        envelope = {
            "schema": "sf.v1", "type": "heartbeat", "site": self.site,
            "source": "fusion-01", "ts": ts, "seq": self._next_seq(),
            "data": {"lag_ms": round(lag_ms, 1), "fps": round(fps, 1)},
        }
        self._publish(PUB_HEARTBEAT.format(site=self.site), envelope)

    def publish_ota(self, ota_payload: dict[str, Any], ts: str) -> None:
        envelope = {
            "schema": "sf.v1", "type": "ota", "site": self.site,
            "source": "fusion-01", "ts": ts, "seq": self._next_seq(),
            "data": ota_payload,
        }
        self._publish(PUB_OTA.format(site=self.site), envelope)

    def _publish(self, topic: str, envelope: dict[str, Any]) -> None:
        self._client.publish(topic, json.dumps(envelope, ensure_ascii=False),
                             qos=1)
