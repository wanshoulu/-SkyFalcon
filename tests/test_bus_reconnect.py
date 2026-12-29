"""Bus 断线重连语义（Trae 审查 #2 修复的防降级单测）。

口径：重连成功后 ① 订阅自动恢复（paho clean session 不恢复订阅）
② on_reconnected 回调触发（journal 冲刷钩子）③ 构造期不再
sleep(0.2) 假设连接。
真实 broker 往返在 test_e2e_m3 已覆盖;此处测 Bus 自身状态机
（_on_connect 行为,不起网络）。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from edge.mqtt_bus import Bus  # noqa: E402


class _Cli:  # paho client 桩：记录 subscribe 调用
    def __init__(self):
        self.subscriptions: list[tuple[str, int]] = []
        self.callbacks: dict[str, object] = {}
        self.online = False  # _on_connect 触发时翻 True

    def subscribe(self, topic, qos=1):
        self.subscriptions.append((topic, qos))

    def message_callback_add(self, topic, cb):
        self.callbacks[topic] = cb

    def is_connected(self):
        return self.online


def _bus_with_stub(reconnected_calls: list[int]) -> Bus:
    bus = Bus.__new__(Bus)  # 跳过 __init__ 的网络连接
    bus.site, bus.sensor_id = "testbed", "eo-ir-01"
    bus._seq = 0
    bus._subscriptions = []
    bus._ever_connected = False
    bus._connected = None
    bus._on_reconnected = lambda: reconnected_calls.append(1)
    bus._cli = _Cli()
    return bus


def test_reconnect_resubscribes_all_topics():
    """断线重连 → 全部订阅恢复（此前订阅静默丢失——OTA 通道失效）。"""
    calls: list[int] = []
    bus = _bus_with_stub(calls)
    bus.subscribe("sf/testbed/cloud/ota", lambda c, u, m: None)
    bus.subscribe("sf/testbed/cloud/track", lambda c, u, m: None)
    stub = bus._cli
    stub.subscriptions.clear()  # 模拟断链丢失

    stub.online = True
    bus._on_connect(stub, None, None, 0, None)  # 首连
    assert len(stub.subscriptions) == 2
    assert calls == []  # 首连不触发 journal 冲刷

    stub.subscriptions.clear()  # 断链
    stub.online = True
    bus._on_connect(stub, None, None, 0, None)  # 重连
    assert [t for t, _ in stub.subscriptions] == [
        "sf/testbed/cloud/ota", "sf/testbed/cloud/track"]
    assert calls == [1]  # 重连触发上层回调（journal.drain）


def test_publish_ack_public_api():
    """publish_ack 公开方法替代 bus._envelope 私有调用（Trae #17）。"""
    calls: list[int] = []
    bus = _bus_with_stub(calls)

    class _Pub:  # publish_env 桩
        rc = 0

    sent: list[tuple[str, dict]] = []
    bus.publish_env = lambda topic, env, qos=1: (  # type: ignore[method-assign]
        sent.append((topic, env)) or True)
    ok = bus.publish_ack({"model_version": "m-2", "applied": True})
    assert ok
    topic, env = sent[0]
    assert topic == "sf/testbed/edge/eo-ir-01/ota_ack"
    assert env["type"] == "ota_ack"
    assert env["data"]["applied"] is True
