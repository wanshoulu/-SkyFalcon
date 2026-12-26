"""离线复现 M2 e2e 的融合碎片化（确定性，无 MQTT/墙钟）。

复用 test_e2e_m2 的场景构造（truth/miss/遮挡 + msim 三流），
把全部事件按 frame_ts 合并后直接喂 FusionEngine，
输出每条航迹的生命周期与关联统计，定位碎片化根因。
仅调试用，不进测试。
"""
from __future__ import annotations

import datetime
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, r"D:\model-builder\skyfalcon")

FPS = 25
N_FRAMES = 750
MISS_RATE = 0.10
OCCLUSIONS = ((10.0, 14.0), (20.0, 25.5))

import random  # noqa: E402

from cloud.fusion.engine import FusionEngine  # noqa: E402
from sim.msim import acoustic_stream, radar_stream, rf_stream  # noqa: E402
from sim.render import EPOCH_START_S, iso_utc  # noqa: E402


def make_truth() -> np.ndarray:
    truth = np.zeros((N_FRAMES, 1, 3), dtype=np.float32)
    t_ax = np.arange(N_FRAMES) / FPS
    truth[:, 0, 0] = 1186.0 - 15.6 * t_ax
    truth[:, 0, 1] = 1.0 + 35.5 * t_ax
    truth[:, 0, 2] = 1.0
    return truth


def eo_events(truth: np.ndarray) -> list[dict]:
    rng = random.Random(7)
    out = []
    for fi in range(N_FRAMES):
        t = fi / FPS
        x, y = float(truth[fi, 0, 0]), float(truth[fi, 0, 1])
        dets = []
        eo_blind = any(w0 <= t < w1 for w0, w1 in OCCLUSIONS)
        if not eo_blind and rng.random() > MISS_RATE:
            dets = [{"track_id": "1", "bbox": [x - 5, y - 5, 10, 10],
                     "cls": "uav", "conf": 0.9,
                     "tracker_status": "confirmed"}]
        out.append({"type": "detect", "source": "eo-ir-01",
                    "data": {"frame": "site", "detections": dets,
                             "frame_ts": iso_utc(EPOCH_START_S + t)}})
    return out


def msim_events(truth: np.ndarray) -> list[dict]:
    out = []
    epoch_dt = datetime.datetime.fromtimestamp(
        EPOCH_START_S, tz=datetime.UTC)
    for sid, stream in (("radar-01", radar_stream(truth, FPS, EPOCH_START_S)),
                        ("acoustic-01", acoustic_stream(truth, FPS, EPOCH_START_S)),
                        ("rf-01", rf_stream(truth, FPS, EPOCH_START_S))):
        for msg in stream:
            t = (datetime.datetime.strptime(
                msg["frame_ts"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(
                    tzinfo=datetime.UTC) - epoch_dt).total_seconds()
            data = dict(msg)
            data["frame_ts"] = msg["frame_ts"]
            out.append({"t": t, "source": sid, "data": data})
    out.sort(key=lambda e: e["t"])
    # rf-01 的 detections 空但 triggers 有值——feed_detect 只看 detections，
    # rf 事件对融合无贡献，保留以对齐真实流（main.py 同样直接喂）
    return [{"type": "detect", "source": e["source"], "data": e["data"]}
            for e in out]


def main() -> None:
    truth = make_truth()
    events: list[tuple[float, str, dict]] = []
    for m in eo_events(truth):
        t = (datetime.datetime.fromisoformat(
            m["data"]["frame_ts"].replace("Z", "+00:00")).timestamp()
            - EPOCH_START_S)
        events.append((t, m["source"], m))
    for m in msim_events(truth):
        t = (datetime.datetime.fromisoformat(
            m["data"]["frame_ts"].replace("Z", "+00:00")).timestamp()
            - EPOCH_START_S)
        events.append((t, m["source"], m))
    events.sort(key=lambda e: (e[0], e[1]))
    print(f"总事件 {len(events)} 条")

    eng = FusionEngine()
    creations: list[tuple[float, str, str, float]] = []  # t, tid, sensor, best_d
    tid_span: dict[str, list] = defaultdict(lambda: [1e9, -1e9, 0,
                                                     set(), defaultdict(int)])
    for t, sid, msg in events:
        before = set(eng._meta)  # noqa: SLF001
        eng.feed_detect(msg)
        after = set(eng._meta)  # noqa: SLF001
        for tid in after - before:
            creations.append((t, tid, sid, -1.0))
        for tid in eng._meta:  # noqa: SLF001
            m = eng._meta[tid]  # noqa: SLF001
            s = tid_span[tid]
            s[0] = min(s[0], (m.last_update - datetime.datetime.fromtimestamp(
                EPOCH_START_S, tz=datetime.UTC)).total_seconds())
            s[1] = max(s[1], (m.last_update - datetime.datetime.fromtimestamp(
                EPOCH_START_S, tz=datetime.UTC)).total_seconds())
            s[2] = m.hits
            s[3] = m.sensor_ids

    print("\n== 航迹生命周期（offline）==")
    for tid in sorted(tid_span, key=lambda x: int(x[1:])):
        t0, t1, hits, sids, _ = tid_span[tid]
        print(f"  {tid}: t=[{t0:7.2f},{t1:7.2f}] hits={hits:4d} "
              f"sensors={sorted(sids)}")
    print("\n== 创建时刻 ==")
    for t, tid, sid, _ in creations:
        print(f"  t={t:6.2f} {tid} <- {sid}")

    # 连续率（与 e2e 同口径）
    from sim.metrics import track_continuity  # noqa: PLC0415
    # 重新喂一遍记录发布态（2Hz 采样轨道上插值太复杂，直接对每事件记 active）
    eng = FusionEngine()
    hist: dict[str, list] = defaultdict(list)
    for t, _sid, msg in events:
        for tr in eng.feed_detect(msg):
            hist[tr.track_id].append((t, tr.x, tr.y))
    resample_step = max(1, int(round(FPS / 2)))
    truth_2hz = [[(float(truth[fi, 0, 0]), float(truth[fi, 0, 1]))]
                 for fi in range(0, N_FRAMES, resample_step)]
    out_tracks = []
    for tid, pts in hist.items():
        pts.sort()
        samples = []
        for gi, _positions in enumerate(truth_2hz):
            t_s = gi * resample_step / FPS
            lo, hi = 0, len(pts) - 1
            if t_s < pts[0][0] or t_s > pts[-1][0]:
                continue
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
            samples.append((gi, ix, iy))
        out_tracks.append({"track_id": tid, "samples": samples})
    cont = track_continuity(truth_2hz, out_tracks)
    print(f"\noffline continuity = {cont['overall']:.2%} "
          f"(per_truth={cont['per_truth']})")


if __name__ == "__main__":
    main()
