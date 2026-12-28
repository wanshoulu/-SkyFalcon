"""M1.5 端到端验收：Anti-UAV410 真实 IR 数据集回放全链路。

判定四项（docs/03-roadmap/milestones.md M1.5 验收口径）：
1. 全链路可起：broker + cloud + edge，数据集 = 转换后的 Anti-UAV410 val 段
   （tools/dataset_convert.py 产物，非合成场景）；
2. 真实管线检测：edge.main 用 BlobDetector 跑真实 IR 帧（非真值直通）；
3. 航迹连续率 ≥ 80%（sim/metrics.py track_continuity，容差 20px）；
4. E2E 延迟 P95 < 500ms（board lag 口径，含 REPLAY_SPEED 修正）。

数据获取：data/external/hf/fetch_segs.py（HTTP Range 分段拉取，
工具说明见 docs/00-research/datasets.md §2 Anti-UAV410 条目）。
场景不存在时本测试 skip（数据未下载不算失败——离线环境可跑其余测试）。
"""
from __future__ import annotations

import datetime
import json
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

BROKER_PORT = "18861"
BOARD_PORT = "8306"
REPLAY_SPEED = "2.0"  # 2x：预算 20ms/帧 > 管线实测 11ms/帧（M1 同口径先例：
                      # 按管线能力选回放速率；4x 时 pacing 追不上预算，lag 线性
                      # 累积 → P95 826ms 是吞吐压测口径而非链路延迟口径）

# 首选段：20190926_144550_1_10（val, 174 帧, 3MB 压缩量——Range 拉取 ~20min）。
# 备选段：20190925_200320_1_8（39 帧,最小段,拉取 ~5min）——CI 冒烟。
CANDIDATE_SEGMENTS = ("20190926_144550_1_10", "20190925_200320_1_8")


def _find_scenario() -> str | None:
    for seg in CANDIDATE_SEGMENTS:
        prefix = os.path.join(ROOT, "data", f"scenario_au410_{seg}")
        if os.path.exists(prefix + "_meta.json"):
            return prefix
    return None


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
    """起 broker + cloud（SF_DATA_PREFIX 指向真实数据集场景）。"""
    prefix = _find_scenario()
    if prefix is None:
        pytest.skip("Anti-UAV410 场景未下载（tools/dataset_convert.py 未跑过）")
    broker = subprocess.Popen(
        [sys.executable, "-X", "utf8",
         os.path.join(ROOT, "tools", "broker_standalone.py"), BROKER_PORT],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=ROOT)
    assert _wait_tcp(int(BROKER_PORT)), "broker 没起来"
    env = dict(os.environ, SF_BROKER_PORT=BROKER_PORT, SF_BOARD_PORT=BOARD_PORT,
               SF_REPLAY_SPEED=REPLAY_SPEED, PYTHONIOENCODING="utf-8",
               SF_AUTH="off", SF_OTA_HARD_MIN="999",  # M1.5 不触发 OTA
               SF_DATA_PREFIX=prefix)
    cloud = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "cloud.main"], env=env, cwd=ROOT,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert _wait_http(f"http://127.0.0.1:{BOARD_PORT}/api/health"), "cloud 没起来"
    yield {"broker": broker, "cloud": cloud, "prefix": prefix}
    cloud.terminate()
    broker.terminate()
    for proc, timeout in ((cloud, 5), (broker, 3)):
        try:
            proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()


@pytest.mark.e2e
def test_e2e_m15_real_dataset(stack, tmp_path):
    """M1.5 验收：真实数据集回放 → 融合航迹 → 连续率≥80% + P95<500ms。"""
    from edge.mqtt_bus import Bus
    from sim.metrics import e2e_latency_p95, track_continuity

    prefix = stack["prefix"]
    meta = json.loads(open(prefix + "_meta.json", encoding="utf-8").read())
    fps = int(meta["fps"])
    n_frames = int(meta["n_frames"])
    truth = __import__("numpy").load(prefix + "_truth.npy")

    received_tracks: list[dict] = []
    lock = threading.Lock()

    def on_msg(client, userdata, msg):
        try:
            p = json.loads(msg.payload.decode())
            if p.get("type") == "track":
                with lock:
                    received_tracks.append(p)
        except Exception:  # noqa: BLE001
            pass

    bus = Bus(site="testbed", sensor_id="probe-m15", port=int(BROKER_PORT))
    bus.subscribe("sf/testbed/cloud/track", on_msg)

    # ---- 1. edge 子进程：真实检测管线回放 ----
    edge_state = tmp_path / "edge_state"
    env = dict(os.environ, SF_BROKER_PORT=BROKER_PORT,
               SF_EDGE_STATE_DIR=str(edge_state),
               # 静态杂波抑制（au410 校准 0.8 px/帧：假轨 -58%,recall 持平）
               SF_MIN_CONFIRM_SPEED_PX="0.8",
               PYTHONIOENCODING="utf-8")
    edge = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "edge.main",
         "--data", prefix, "--port", BROKER_PORT, "--speed", REPLAY_SPEED],
        env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        edge.communicate(timeout=n_frames / fps / float(REPLAY_SPEED) + 60.0)
    except subprocess.TimeoutExpired:
        edge.kill()
        edge.communicate()
        pytest.fail("edge 回放超时未退出")
    time.sleep(1.0)  # 尾部消息落地
    bus.close()

    with lock:
        tracks = list(received_tracks)
    assert tracks, "无融合航迹输出"
    print(f"[e2e-m15] track msgs: {len(tracks)}")

    # ---- 2. 指标：连续率（重采样到 2Hz 输出节拍，与 test_e2e_m1 同口径）----
    from sim.render import EPOCH_START_S

    def _iso_to_epoch(ts: str) -> float:
        return datetime.datetime.fromisoformat(
            ts.replace("Z", "+00:00")).timestamp()

    raw: dict[str, list[tuple[float, float, float]]] = {}
    for msg in tracks:
        tr = msg["data"]
        tid = tr["track_id"]
        st = tr["state"]
        try:
            t_s = _iso_to_epoch(tr["last_update"]) - EPOCH_START_S
        except (KeyError, ValueError):
            continue
        raw.setdefault(tid, []).append((t_s, float(st["x"]), float(st["y"])))
    for tid in raw:
        raw[tid].sort()

    resample_step = max(1, int(round(fps / 2)))
    truth_2hz: list[list[tuple[float, float]]] = [
        ([(float(r[0]), float(r[1]))] if r[2] else [])
        for r in truth[::resample_step, 0, :]
    ]

    tracks_samples: dict[str, list[tuple[int, float, float]]] = {}
    for tid, pts in raw.items():
        for gi, positions in enumerate(truth_2hz):
            if not positions:
                continue
            fi = gi * resample_step
            t_s = fi / fps
            if len(pts) == 1:
                if abs(pts[0][0] - t_s) < 0.3:
                    tracks_samples.setdefault(tid, []).append(
                        (gi, pts[0][1], pts[0][2]))
                continue
            if t_s < pts[0][0] or t_s > pts[-1][0]:
                continue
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
                ix, iy = x0, y0
            else:
                a = (t_s - t0) / (t1 - t0)
                ix, iy = x0 + a * (x1 - x0), y0 + a * (y1 - y0)
            tracks_samples.setdefault(tid, []).append((gi, ix, iy))

    out = [{"track_id": tid, "samples": samples}
           for tid, samples in tracks_samples.items()]
    cont = track_continuity(truth_2hz, out)
    print(f"[e2e-m15] track continuity = {cont['overall']:.2%} "
          f"(target >=80%) ({len(tracks_samples)} out track(s))")

    # ---- 3. 指标：P95 延迟 ----
    sit = json.load(urllib.request.urlopen(
        f"http://127.0.0.1:{BOARD_PORT}/api/situation"))
    lag = sit.get("lag", {})
    assert lag.get("n", 0) >= 3, f"lag 样本不足: {lag}"
    p95_ms = lag.get("p95", float("inf"))
    p95_ms = e2e_latency_p95([p95_ms]) if p95_ms != float("inf") else p95_ms
    print(f"[e2e-m15] P95 latency = {p95_ms:.1f} ms (target <500)")

    # ---- 4. 验收判定 ----
    assert cont["overall"] >= 0.80, f"连续率 {cont['overall']:.2%} < 80%"
    assert p95_ms < 500.0, f"E2E P95 {p95_ms:.0f}ms >= 500ms"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v", "-m", "e2e"]))
