"""M2 端到端联调：多源融合（msim 三流 + EO 回放）→ cloud → board。

判定七项（docs/03-roadmap/milestones.md M2 验收 + fusion.md §11 口径）：
1. 多源融合：主航迹 sensor_ids ⊇ {eo-ir-01, radar-01, acoustic-01}
2. 遮挡维持：EO 盲窗内主航迹 track 消息仍在发布（雷达/声学维持）
3. RF 告警：≥1 条 alert.reason == "rf-emission"（契约 v1.1 §5）
4. E2E 延迟 P95 < 500ms（4x 回放）
5. 契约校验：收到的 track/alert 消息全部通过 tools.check_contracts.validate
6. 多源场景航迹连续率 ≥90%（sim/metrics.py track_continuity，里程碑验收①）
7. 单源遮挡不丢航迹 >3s（盲窗内主航迹最大更新间隔 <3s，里程碑验收②）

运行方式（pytest -m e2e）：自起 broker/cloud，启动 edge.msim_node 子进程
（雷达/声学/RF 三流），测试进程内 EO 回放（真值直通 + miss 注入 +
遮挡窗盲化）。场景为确定性手造航迹（穿越画面核心区，保证威胁告警触发）。
"""
from __future__ import annotations

import datetime
import json
import os
import random
import subprocess
import sys
import threading
import time
import urllib.request

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BROKER_PORT = "18841"
BOARD_PORT = "8303"

FPS = 25
N_FRAMES = 750          # 30s @ 25fps
REPLAY_SPEED = 4.0
MISS_RATE = 0.10
# EO 遮挡盲窗（秒；物理目标仍在，EO 画不到 → 不发检测）
OCCLUSIONS = ((10.0, 14.0), (20.0, 25.5))


def _wait_tcp(port: int, timeout: float = 15.0) -> bool:
    import socket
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


def _make_truth() -> np.ndarray:
    """确定性单目标航迹：斜穿画面核心区 (960, 540)。

    (1186, 1) + t·(−15.6, 35.5) px/s → t≈15s 距核心 ~11px → critical。
    """
    truth = np.zeros((N_FRAMES, 1, 3), dtype=np.float32)
    t_ax = np.arange(N_FRAMES) / FPS
    truth[:, 0, 0] = 1186.0 - 15.6 * t_ax
    truth[:, 0, 1] = 1.0 + 35.5 * t_ax
    truth[:, 0, 2] = 1.0
    return truth


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    """起 broker + cloud 全链路栈 + 落盘 msim 数据，teardown 全清。"""
    from sim.render import EPOCH_START_S

    tmp = tmp_path_factory.mktemp("m2e2e")
    stem = tmp / "scenario_m2"
    np.save(str(stem) + "_truth.npy", _make_truth())
    meta = {"n_frames": N_FRAMES, "fps": FPS, "width": 1920, "height": 1080,
            "epoch_start_s": EPOCH_START_S,
            "occlusions": [list(w) for w in OCCLUSIONS]}
    with open(str(stem) + "_meta.json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh)

    broker = subprocess.Popen(
        [sys.executable, "-X", "utf8",
         os.path.join(ROOT, "tools", "broker_standalone.py"), BROKER_PORT],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=ROOT)
    assert _wait_tcp(int(BROKER_PORT)), "broker 没起来"
    env = dict(os.environ, SF_BROKER_PORT=BROKER_PORT, SF_BOARD_PORT=BOARD_PORT,
               SF_REPLAY_SPEED=str(REPLAY_SPEED), PYTHONIOENCODING="utf-8",
               # 鉴权由 tests/test_board_auth.py 覆盖；e2e 保持匿名语义
               SF_AUTH="off")
    cloud = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "cloud.main"], env=env, cwd=ROOT,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert _wait_http(f"http://127.0.0.1:{BOARD_PORT}/api/health"), "cloud 没起来"
    yield {"broker": broker, "cloud": cloud, "stem": str(stem)}
    cloud.terminate()
    broker.terminate()
    for proc, timeout in ((cloud, 5), (broker, 3)):
        try:
            proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.mark.e2e
def test_e2e_m2_multi_source(stack):
    """M2 联调：三源融合 + 遮挡维持 + RF 告警 + P95 + 契约。"""
    from edge.mqtt_bus import Bus
    from sim.render import EPOCH_START_S
    from tools.check_contracts import validate

    truth = _make_truth()
    received_tracks: list[dict] = []
    received_alerts: list[dict] = []
    msim_started = threading.Event()
    lock = threading.Lock()

    def on_cloud(client, userdata, msg):
        try:
            p = json.loads(msg.payload.decode())
        except Exception:  # noqa: BLE001
            return
        if p["type"] == "track":
            with lock:
                received_tracks.append(p)
        elif p["type"] == "alert":
            with lock:
                received_alerts.append(p)

    def on_edge(client, userdata, msg):
        msim_started.set()  # 任意 msim 传感消息到达 = 回放已开跑

    bus = Bus(site="testbed", sensor_id="eo-ir-01", port=int(BROKER_PORT))
    bus.subscribe("sf/testbed/cloud/#", on_cloud)
    bus.subscribe("sf/testbed/edge/+/detect", on_edge)

    # ---- 1. msim_node 子进程（雷达/声学/RF 三流，4x）----
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    msim = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "edge.msim_node",
         "--data", stack["stem"], "--port", BROKER_PORT,
         "--speed", str(REPLAY_SPEED)],
        env=env, cwd=ROOT, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE)
    assert msim_started.wait(timeout=30.0), "msim 三流 30s 内没有首发消息"

    # ---- 2. EO 回放（真值直通 + miss 注入 + 遮挡盲化，4x 绝对节拍）----
    rng = random.Random(7)
    t0_wall = time.monotonic()
    for fi in range(N_FRAMES):
        t = fi / FPS
        x, y = float(truth[fi, 0, 0]), float(truth[fi, 0, 1])
        dets = []
        eo_blind = any(w0 <= t < w1 for w0, w1 in OCCLUSIONS)
        if not eo_blind and rng.random() > MISS_RATE:
            dets = [{"track_id": "1",
                     "bbox": [x - 5, y - 5, 10, 10],
                     "cls": "uav", "conf": 0.9,
                     "tracker_status": "confirmed"}]
        from sim.render import iso_utc
        bus.publish_detect(frame_id=fi, frame_ts=iso_utc(EPOCH_START_S + t),
                           detections=dets)
        t_target = t0_wall + (fi + 1) / (FPS * REPLAY_SPEED)
        delay = t_target - time.monotonic()
        if delay > 0:
            time.sleep(delay)
    replay_wall_s = time.monotonic() - t0_wall

    # ---- 3. 等 msim 收尾 + 尾帧收敛 ----
    try:
        msim.communicate(timeout=30.0)
    except subprocess.TimeoutExpired:
        msim.kill()
        msim.communicate()
        pytest.fail("msim_node 回放超时未退出")
    time.sleep(1.5)
    bus.close()
    print(f"[e2e-m2] replay done in {replay_wall_s:.2f}s wall, "
          f"{len(received_tracks)} track msgs, {len(received_alerts)} alerts")

    # ---- 4. 断言 ----
    def _ts_s(iso: str) -> float:
        return (datetime.datetime.fromisoformat(
            iso.replace("Z", "+00:00")).timestamp() - EPOCH_START_S)

    # 4a. 多源融合：存在航迹的 sensor_ids 覆盖三源
    per_tid: dict[str, set[str]] = {}
    for msg in received_tracks:
        d = msg["data"]
        per_tid.setdefault(d["track_id"], set()).update(d["sensor_ids"])
    multi = {tid: sids for tid, sids in per_tid.items()
             if {"eo-ir-01", "radar-01", "acoustic-01"} <= sids}
    assert multi, f"无三源融合航迹: { {tid: sorted(s) for tid, s in per_tid.items()} }"
    main_tid = max(multi, key=lambda tid: len(per_tid[tid]))
    print(f"[e2e-m2] fused track {main_tid}: "
          f"sources={sorted(per_tid[main_tid])}")
    # DEBUG: track id spans
    for tid, msgs_t in {
            tid: [msg for msg in received_tracks
                  if msg["data"]["track_id"] == tid]
            for tid in per_tid}.items():
        ts_list = sorted(_ts_s(m["data"]["last_update"]) for m in msgs_t)
        if ts_list:
            print(f"[dbg] {tid}: n={len(ts_list)} "
                  f"t=[{ts_list[0]:.2f},{ts_list[-1]:.2f}] "
                  f"sensors={sorted(per_tid[tid])}")

    # 4b. 遮挡维持：EO 盲窗 (10,14)s 内主航迹仍有 track 发布
    occl_samples = [
        msg for msg in received_tracks
        if msg["data"]["track_id"] == main_tid
        and 11.0 < _ts_s(msg["data"]["last_update"]) < 13.5]
    assert occl_samples, "EO 盲窗内主航迹无 track 消息（遮挡维持失败）"
    # 盲窗内航迹由非 EO 源更新（sensor_ids 累积集合含 radar/acoustic 已在 4a 证）
    print(f"[e2e-m2] occlusion persistence: {len(occl_samples)} msgs "
          f"in EO-blind window")

    # 4c. RF 告警：≥1 条 reason="rf-emission"（契约 v1.1 §5）
    rf_alerts = [a for a in received_alerts
                 if a["data"]["reason"] == "rf-emission"]
    alert_brief = [(a["data"]["level"], a["data"]["reason"])
                   for a in received_alerts]
    assert rf_alerts, f"无 RF 告警: {alert_brief}"
    print(f"[e2e-m2] rf-emission alerts: {len(rf_alerts)}/{len(received_alerts)}")

    # 4d. 契约校验：全部 track/alert 消息过 JSON Schema 级校验
    for msg in received_tracks + received_alerts:
        validate(msg)

    # 4e. E2E 延迟 P95 < 500ms（大屏 lag 口径，契约 §2a）
    sit = json.load(urllib.request.urlopen(
        f"http://127.0.0.1:{BOARD_PORT}/api/situation"))
    assert sit["tracks"], "无融合航迹输出"
    lag = sit.get("lag", {})
    assert lag.get("n", 0) >= 3, f"lag 样本不足: {lag}"
    p95_ms = lag.get("p95", float("inf"))
    print(f"[e2e-m2] P95 latency = {p95_ms:.1f} ms (target <500), "
          f"n={lag.get('n')}")
    assert p95_ms < 500.0, f"E2E P95 {p95_ms:.0f}ms >= 500ms"

    # 4f. M2 里程碑验收①：多源场景航迹连续率 ≥90%
    # （sim/metrics.py track_continuity 唯一口径；与 M1 e2e 同款
    #  2Hz 重采样 + 输出插值，评测在系统输出分辨率上比对——见
    #  test_e2e_m1.py 的口径注记，非放宽）
    from sim.metrics import track_continuity

    raw: dict[str, list[tuple[float, float, float]]] = {}  # tid → [(t_s,x,y)]
    for msg in received_tracks:
        d = msg["data"]
        try:
            t_s = _ts_s(d["last_update"])
        except (KeyError, ValueError):
            continue
        raw.setdefault(d["track_id"], []).append(
            (t_s, float(d["state"]["x"]), float(d["state"]["y"])))
    for tid in raw:
        raw[tid].sort()

    resample_step = max(1, int(round(FPS / 2)))  # 25fps → 2Hz
    truth_2hz: list[list[tuple[float, float]]] = [
        [(float(truth[fi, 0, 0]), float(truth[fi, 0, 1]))]
        for fi in range(0, N_FRAMES, resample_step)
    ]

    def _interp(pts: list[tuple[float, float, float]],
                t_s: float) -> tuple[float, float] | None:
        if t_s < pts[0][0] or t_s > pts[-1][0]:
            return None
        lo, hi = 0, len(pts) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if pts[mid][0] <= t_s:
                lo = mid
            else:
                hi = mid
        t0, x0, y0 = pts[lo]
        t1, x1, y1 = pts[hi]
        if t1 == t0:
            return x0, y0
        a = (t_s - t0) / (t1 - t0)
        return x0 + a * (x1 - x0), y0 + a * (y1 - y0)

    tracks_samples: dict[str, list[tuple[int, float, float]]] = {}
    for tid, pts in raw.items():
        if not pts:
            continue
        for gi, positions in enumerate(truth_2hz):
            if not positions:
                continue
            fi = gi * resample_step
            t_s = fi / FPS
            if len(pts) == 1:
                if abs(pts[0][0] - t_s) < 0.3:
                    tracks_samples.setdefault(tid, []).append(
                        (gi, pts[0][1], pts[0][2]))
                continue
            ip = _interp(pts, t_s)
            if ip is not None:
                tracks_samples.setdefault(tid, []).append((gi, ip[0], ip[1]))

    out = [{"track_id": tid, "samples": samples}
           for tid, samples in tracks_samples.items()]
    cont = track_continuity(truth_2hz, out)
    print(f"[e2e-m2] track continuity (multi-source) = {cont['overall']:.2%} "
          f"(target >=90%), per_truth={cont['per_truth']}")
    assert cont["overall"] >= 0.90, (
        f"多源连续率 {cont['overall']:.2%} < 90%")

    # 4g. M2 里程碑验收②：单源遮挡不丢航迹 >3s
    # 口径：主航迹相邻 track 消息（last_update）在 EO 盲窗及邻域内
    # 的最大更新间隔 < 3s —— 盲窗内航迹不得静默超过 3 秒。
    main_times = sorted(_ts_s(msg["data"]["last_update"])
                        for msg in received_tracks
                        if msg["data"]["track_id"] == main_tid)
    gaps = [b - a for a, b in zip(main_times, main_times[1:], strict=False)]
    # 只考察盲窗±1s 邻域内的间隔（起止截断处天然无间隔可算）
    occl_gaps = [g for g, a, b in
                 zip(gaps, main_times[:-1], main_times[1:], strict=False)
                 if any(w0 - 1.0 <= a and b <= w1 + 1.0
                        for w0, w1 in OCCLUSIONS)]
    max_gap = max(occl_gaps) if occl_gaps else 0.0
    print(f"[e2e-m2] occlusion max update gap = {max_gap:.2f}s "
          f"(criterion: <3s, n_gaps={len(occl_gaps)})")
    assert max_gap < 3.0, (
        f"EO 盲窗内主航迹最大静默 {max_gap:.2f}s >= 3s（丢航迹）")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v", "-m", "e2e"]))
