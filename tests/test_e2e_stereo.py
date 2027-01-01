"""M4 R2 端到端验收：双站 EO 三角化 → MQTT → cloud 双引擎 → 3D 航迹发布。

判定五项（R2 验收口径，docs/00-research/3d-localization-survey.md §4 R2 行；
单元/回放级精度已在 tests/test_stereo.py 覆盖，本文件补真实链路级）：
1. 全链路可起：broker + cloud.main（双引擎分流 eo-a/eo-b）+ edge.stereo_node
   子进程（合并时间轴 + 墙钟 pacing 发布）；
2. D 前缀 3D 航迹唯一：单目标场景 → 恰 1 条确认航迹，无杂波假轨；
3. 3D 精度：track.pos_3d 对 sim truth3d P95 < 5m（回放级 3m + MQTT 链路
   2Hz 发布采样时刻与量测时刻差值余量）；
4. E2E 延迟 P95 < 500ms（board /api/situation lag 口径，REPLAY_SPEED 修正）；
5. 契约校验：全部 track 消息过 tools.check_contracts.validate（v1.5 §4c）。

回放速率 4x：stereo_node 无检测器（纯模型生成 + 发布），事件预算 5ms/事件
（50 events/s ÷ 4），paho 发布 ~1ms 余量充足（对照 m15 的 2x：真实检测
管线 11ms/帧预算 20ms/帧）。seed 77 = test_stereo.py 同场景（回放级
P50=0.61m/P95=2.13m），链路级阈值取 5m 防采样时刻错位。
"""
from __future__ import annotations

import datetime
import json
import math
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BROKER_PORT = "18871"
BOARD_PORT = "8308"
REPLAY_SPEED = "4.0"
FPS = 25
DURATION_S = 30.0  # StereoParams 默认（seed 77 同 test_stereo.py）
EPOCH_S = 1767225600.0  # sim.render.EPOCH_START_S 同值


def _wait_tcp(port: int, timeout: float = 15.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=1)
            s.close()
            return True
        except OSError:
            time.sleep(0.2)
    return False


def _wait_http(url: str, timeout: float = 15.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            urllib.request.urlopen(url, timeout=1)
            return True
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    return False


@pytest.fixture(scope="module")
def stack():
    """起 broker + cloud（双引擎分流，OTA 关闭——R2 无难例语义）。"""
    broker = subprocess.Popen(
        [sys.executable, "-X", "utf8",
         os.path.join(ROOT, "tools", "broker_standalone.py"), BROKER_PORT],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=ROOT)
    assert _wait_tcp(int(BROKER_PORT)), "broker 没起来"
    env = dict(os.environ, SF_BROKER_PORT=BROKER_PORT, SF_BOARD_PORT=BOARD_PORT,
               SF_REPLAY_SPEED=REPLAY_SPEED, PYTHONIOENCODING="utf-8",
               SF_AUTH="off", SF_OTA_HARD_MIN="999")  # R2 不触发 OTA
    cloud = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-u", "-m", "cloud.main"], env=env, cwd=ROOT,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert _wait_http(f"http://127.0.0.1:{BOARD_PORT}/api/health"), "cloud 没起来"
    yield {"broker": broker, "cloud": cloud}
    cloud.terminate()
    broker.terminate()
    for proc, timeout in ((cloud, 5), (broker, 3)):
        try:
            proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()


@pytest.mark.e2e
def test_e2e_stereo_r2(stack):
    """R2 验收：双站 3D 航迹全链路（唯一 D 航迹 + P95<5m + lag<500ms + 契约）。"""
    from edge.mqtt_bus import Bus
    from sim.stereo import truth3d
    from tools.check_contracts import validate

    truth = truth3d()  # (750, 4) [e, n, u, present], seed 77

    received_tracks: list[dict] = []
    received_alerts: list[dict] = []
    lock = threading.Lock()

    def on_msg(client, userdata, msg):
        try:
            p = json.loads(msg.payload.decode())
        except Exception:  # noqa: BLE001
            return
        if p.get("type") == "track":
            with lock:
                received_tracks.append(p)
        elif p.get("type") == "alert":
            with lock:
                received_alerts.append(p)

    bus = Bus(site="testbed", sensor_id="probe-r2", port=int(BROKER_PORT))
    bus.subscribe("sf/testbed/cloud/track", on_msg)
    bus.subscribe("sf/testbed/cloud/alert", on_msg)

    # ---- 1. edge.stereo_node 子进程：双站合并时间轴回放 ----
    edge = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "edge.stereo_node",
         "--port", BROKER_PORT, "--speed", REPLAY_SPEED],
        env=dict(os.environ, PYTHONIOENCODING="utf-8"), cwd=ROOT,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        # 30s/4x = 7.5s 回放 + 物化 ~2s + 启动 import ~2s + 尾部余量
        edge.communicate(timeout=DURATION_S / float(REPLAY_SPEED) + 60.0)
    except subprocess.TimeoutExpired:
        edge.kill()
        edge.communicate()
        pytest.fail("edge.stereo_node 回放超时未退出")
    time.sleep(1.0)  # 尾部消息落地
    bus.close()

    with lock:
        tracks = list(received_tracks)
    assert tracks, "无 3D 融合航迹输出（stereo 引擎未收到双站观测）"
    print(f"[e2e-r2] track msgs: {len(tracks)} alert msgs: {len(received_alerts)}")

    # ---- 2. 契约校验（验收 ⑤）----
    for msg in tracks:
        validate(msg)

    # ---- 3. D 前缀唯一航迹（验收 ②）----
    track_ids = {msg["data"]["track_id"] for msg in tracks}
    assert len(track_ids) == 1, f"单目标场景应恰 1 条航迹: {sorted(track_ids)}"
    tid = next(iter(track_ids))
    assert tid.startswith("D"), f"双站航迹应 D 前缀（契约 §4c）: {tid}"

    # ---- 4. 3D 精度 + 时间跨度（验收 ③）----
    def _iso_to_epoch(ts: str) -> float:
        return datetime.datetime.fromisoformat(
            ts.replace("Z", "+00:00")).timestamp()

    samples: list[tuple[float, float, float, float]] = []  # (t_s, e, n, u)
    for msg in tracks:
        d = msg["data"]
        if d["track_id"] != tid:
            continue
        p3 = d.get("pos_3d")
        assert p3 is not None, "stereo track 缺 pos_3d（契约 §4c）"
        assert p3["method"] == "stereo"
        t_s = _iso_to_epoch(d["last_update"]) - EPOCH_S
        samples.append((t_s, float(p3["e"]), float(p3["n"]), float(p3["u"])))
    samples.sort()
    assert len(samples) >= 40, f"2Hz×30s 至少 40 样本, got {len(samples)}"

    span = samples[-1][0] - samples[0][0]
    assert span >= DURATION_S * 0.8, f"航迹跨度 {span:.1f}s < 80% 场景"
    print(f"[e2e-r2] track {tid}: {len(samples)} pts, span {span:.1f}s")

    errs: list[float] = []
    for t_s, e, n, u in samples:
        fi = int(round(t_s * FPS))
        if not (0 <= fi < truth.shape[0]) or not truth[fi][3]:
            continue
        errs.append(math.dist((e, n, u), tuple(map(float, truth[fi][:3]))))
    assert len(errs) >= 30, f"可对真值样本不足: {len(errs)}"
    errs.sort()
    p50 = errs[len(errs) // 2]
    p95 = errs[int(len(errs) * 0.95)]
    print(f"[e2e-r2] 3D err: P50={p50:.3f}m P95={p95:.3f}m "
          f"max={errs[-1]:.3f}m (n={len(errs)})")
    assert p95 < 5.0, f"P95 3D 误差 {p95:.3f}m >= 5m"

    # ---- 5. E2E 延迟（验收 ④）----
    sit = json.load(urllib.request.urlopen(
        f"http://127.0.0.1:{BOARD_PORT}/api/situation"))
    lag = sit.get("lag", {})
    assert lag.get("n", 0) >= 3, f"lag 样本不足: {lag}"
    p95_ms = lag.get("p95", float("inf"))
    print(f"[e2e-r2] P95 latency = {p95_ms:.1f} ms (target <500)")
    assert p95_ms < 500.0, f"E2E P95 {p95_ms:.0f}ms >= 500ms"


@pytest.mark.e2e
def test_e2e_multistatic(stack):
    """R3 验收：三站组网（--sites eo-a,eo-b,eo-c）全链路。

    判定四项（对照 R2 五项，e2e 级新增组员覆盖断言）：
    1. 单 D 轨 + sensor_ids 三站齐（eo-c 参与配对，契约 §4c 站组语义）；
    2. 3D 精度 P95 < 5m（回放级 3 站 1.66m，链路级余量同 R2 口径）；
    3. E2E 延迟 P95 < 500ms（三站事件预算 3×5ms/事件，余量同量级）；
    4. 契约校验（v1.5 §4c，method=stereo）。
    """
    from edge.mqtt_bus import Bus
    from sim.stereo import truth3d
    from tools.check_contracts import validate

    truth = truth3d()

    received_tracks: list[dict] = []
    lock = threading.Lock()

    def on_msg(client, userdata, msg):
        try:
            p = json.loads(msg.payload.decode())
        except Exception:  # noqa: BLE001
            return
        if p.get("type") == "track":
            with lock:
                received_tracks.append(p)

    bus = Bus(site="testbed", sensor_id="probe-r3", port=int(BROKER_PORT))
    bus.subscribe("sf/testbed/cloud/track", on_msg)

    edge = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "edge.stereo_node",
         "--port", BROKER_PORT, "--speed", REPLAY_SPEED,
         "--sites", "eo-a,eo-b,eo-c"],
        env=dict(os.environ, PYTHONIOENCODING="utf-8"), cwd=ROOT,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        edge.communicate(timeout=DURATION_S / float(REPLAY_SPEED) + 60.0)
    except subprocess.TimeoutExpired:
        edge.kill()
        edge.communicate()
        pytest.fail("edge.stereo_node 三站回放超时未退出")
    time.sleep(1.0)
    bus.close()

    with lock:
        tracks = list(received_tracks)
    assert tracks, "无 3D 融合航迹输出（stereo 引擎未收到三站观测）"

    for msg in tracks:
        validate(msg)

    track_ids = {msg["data"]["track_id"] for msg in tracks}
    assert len(track_ids) == 1, f"单目标场景应恰 1 条航迹: {sorted(track_ids)}"
    tid = next(iter(track_ids))
    assert tid.startswith("D"), f"多站航迹应 D 前缀（契约 §4c）: {tid}"

    def _iso_to_epoch(ts: str) -> float:
        return datetime.datetime.fromisoformat(
            ts.replace("Z", "+00:00")).timestamp()

    samples: list[tuple[float, float, float, float]] = []
    sensor_union: set[str] = set()
    for msg in tracks:
        d = msg["data"]
        if d["track_id"] != tid:
            continue
        p3 = d.get("pos_3d")
        assert p3 is not None and p3["method"] == "stereo"
        sensor_union.update(d.get("sensor_ids", []))
        t_s = _iso_to_epoch(d["last_update"]) - EPOCH_S
        samples.append((t_s, float(p3["e"]), float(p3["n"]), float(p3["u"])))
    samples.sort()
    assert len(samples) >= 40, f"2Hz×30s 至少 40 样本, got {len(samples)}"
    assert sensor_union == {"eo-a", "eo-b", "eo-c"}, \
        f"三站组网 sensor_ids 应全覆盖: {sorted(sensor_union)}"
    print(f"[e2e-r3] track {tid}: {len(samples)} pts, sensors={sorted(sensor_union)}")

    errs: list[float] = []
    for t_s, e, n, u in samples:
        fi = int(round(t_s * FPS))
        if not (0 <= fi < truth.shape[0]) or not truth[fi][3]:
            continue
        errs.append(math.dist((e, n, u), tuple(map(float, truth[fi][:3]))))
    assert len(errs) >= 30, f"可对真值样本不足: {len(errs)}"
    errs.sort()
    p95 = errs[int(len(errs) * 0.95)]
    print(f"[e2e-r3] 3D err: P50={errs[len(errs) // 2]:.3f}m "
          f"P95={p95:.3f}m max={errs[-1]:.3f}m (n={len(errs)})")
    assert p95 < 5.0, f"P95 3D 误差 {p95:.3f}m >= 5m"

    sit = json.load(urllib.request.urlopen(
        f"http://127.0.0.1:{BOARD_PORT}/api/situation"))
    lag = sit.get("lag", {})
    assert lag.get("n", 0) >= 3, f"lag 样本不足: {lag}"
    p95_ms = lag.get("p95", float("inf"))
    print(f"[e2e-r3] P95 latency = {p95_ms:.1f} ms (target <500)")
    assert p95_ms < 500.0, f"E2E P95 {p95_ms:.0f}ms >= 500ms"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v", "-m", "e2e"]))
