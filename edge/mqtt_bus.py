"""隼脑消息总线（MQTT 桥）。设计：docs/01-architecture/contracts-v1.md。

M1 职责：连接 broker、发布 detect、订阅 track/alert。
M3 职责：预构造 envelope 直发（journal 冲刷复用）+ seq 预分配。
M3.1 修复（Trae 审查 #2）：on_connect 回调重订阅（断线重连后
OTA 订阅静默丢失——paho clean session 默认不恢复订阅）+ 重连退避
+ 事件驱动连接（去掉构造期 sleep 假设）。
传输 paho-mqtt（MQTT 3.1.1）；QoS 契约：detect 1、track/alert 1、heartbeat 0。
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from typing import Any

import paho.mqtt.client as mqtt

log = logging.getLogger(__name__)

# 构造期等待连接建立的上限（秒）。超时不报错——publish 未连上时
# rc=MQTT_ERR_NO_CONN 会走 journal 兜底,subscribe 走 _on_connect 补挂。
_CONNECT_TIMEOUT_S = 5.0


def utc_now_iso() -> str:
    """UTC ISO-8601 毫秒（契约 §2）。"""
    t = datetime.now(UTC)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


class Bus:
    """MQTT 总线客户端（发布方=边缘，订阅方=云端方向的消息）。"""

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        """连接/重连成功回调：恢复全部订阅（v2 API 签名）。"""
        if reason_code == 0:
            log.info("MQTT connected (reconnect=%s)", self._ever_connected)
            for topic, cb, qos in self._subscriptions:
                client.subscribe(topic, qos=qos)
                client.message_callback_add(topic, cb)
            if self._on_reconnected and self._ever_connected:
                # 重连（非首连）：通知上层冲刷 journal（Trae #2 连带项）
                try:
                    self._on_reconnected()
                except Exception:  # noqa: BLE001  (上层回调不能拖死网络线程)
                    log.exception("on_reconnected 回调异常")
            self._ever_connected = True
            if self._connected:
                self._connected.set()
        else:
            log.warning("MQTT 连接失败: %s", reason_code)

    def __init__(self, site: str, sensor_id: str, broker_host: str = "127.0.0.1",
                 port: int = 1883, keepalive: int = 30,
                 on_reconnected: Any = None) -> None:
        # on_reconnected：重连成功回调（main 层触发 journal.drain）
        self.site = site
        self.sensor_id = sensor_id
        self._seq = 0
        self._subscriptions: list[tuple[str, Any, int]] = []
        self._on_reconnected = on_reconnected
        self._ever_connected = False
        self._cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                 client_id=f"sf-edge-{site}-{sensor_id}")
        self._cli.on_connect = self._on_connect
        # 断线重连风暴控制（Trae #2）：1s 起退避，最大 30s
        self._cli.reconnect_delay_set(1, 30)
        self._connected = threading.Event()
        self._cli.connect(broker_host, port, keepalive)
        self._cli.loop_start()
        # 事件驱动替代 M1 的 time.sleep(0.2) 连接假设（Trae #2）：
        # 等待 on_connect 信号（最多 _CONNECT_TIMEOUT_S）。超时则
        # publish/journal 语义兜底——与 M1 断链行为一致。
        self._connected.wait(_CONNECT_TIMEOUT_S)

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
        """订阅一个主题（幂等，断线重连后由 _on_connect 自动恢复）。"""
        self._subscriptions.append((topic, cb, 1))
        if self._cli.is_connected():
            self._cli.message_callback_add(topic, cb)
            self._cli.subscribe(topic, qos=1)

    def publish_ack(self, data: dict[str, Any], sensor_id: str | None = None) -> bool:
        """发布 ota_ack（公开方法，替代 main 直接调 _envelope——Trae #17）。"""
        env = self._envelope("ota_ack", data)
        topic = f"sf/{self.site}/edge/{sensor_id or self.sensor_id}/ota_ack"
        return self.publish_env(topic, env, qos=1)

    def connect_done(self) -> bool:
        """连接是否已建立（供测试/上层判断）。"""
        return self._cli.is_connected()

    def on_reconnected(self) -> None:
        """手动触发重连回调（仅测试用——正常由 _on_connect 驱动）。"""
        if self._on_reconnected:
            self._on_reconnected()

    def close(self) -> None:
        self._cli.loop_stop()
        self._cli.disconnect()


__all__ = ["Bus", "utc_now_iso"]
