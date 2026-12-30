"""R12 关联向量化验证：数值等价 + 性能基准（risk-register R12 / fusion.md §12）。

- _assoc_matrix 与逐对标量 _Kalman.distance 全矩阵 allclose（解析 2×2 逆
  vs np.linalg.inv，差异 ~1e-12 级）；
- dt≤0 航迹（滞后量测）不预测不加 Q——与 ghost.predict 早退口径一致；
- 端到端行为回归：向量化后 feed_detect 输出与碎轨修复语义（1-1 贪心）
  不变（同 test_fusion_m2 同款场景跑通确认航迹）；
- 性能：au410 段负载（11 dets × 25+ tracks，标量实测 51.6ms/帧），
  向量化加速比 ≥5（实测 ~30×+），矩阵单帧 <10ms。
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

import numpy as np

from cloud.fusion.engine import FusionEngine
from sim.render import EPOCH_START_S, iso_utc

_EPOCH = datetime.fromtimestamp(EPOCH_START_S, tz=UTC)


def _detect(sensor_id: str, ts_s: float, dets: list[dict]) -> dict:
    return {"schema": "sf.v1", "type": "detect", "site": "testbed",
            "source": sensor_id, "ts": iso_utc(EPOCH_START_S + ts_s), "seq": 1,
            "data": {"frame_id": int(ts_s * 10),
                     "frame_ts": iso_utc(EPOCH_START_S + ts_s),
                     "detections": dets, "frame": "site"}}


def _bbox_det(x: float, y: float, w: float = 12.0, h: float = 12.0) -> dict:
    return {"track_id": "1", "bbox": [x - w / 2, y - h / 2, w, h], "cls": "uav",
            "conf": 0.9, "tracker_status": "confirmed"}


def _engine_with_tracks(n_tracks: int = 26, frames: int = 8) -> FusionEngine:
    """n_tracks 条已确认航迹的引擎（8 帧养成，hits=8 > confirm_hits=3）。"""
    eng = FusionEngine()
    # 网格布点（互相间距 > 门限影响域），每帧 +1.5px 匀速运动
    pts = [(100.0 + 38.0 * (i % 7), 120.0 + 46.0 * (i // 7))
           for i in range(n_tracks)]
    for fi in range(frames):
        t = fi * 0.04
        dets = [_bbox_det(x + 1.5 * fi, y + 0.8 * fi) for x, y in pts]
        eng.feed_detect(_detect("eo-ir-01", t, dets))
    assert len(eng.active_tracks()) == n_tracks, "场景构造失败"
    return eng


# ---- 数值等价 ----------------------------------------------------------------

def test_assoc_matrix_matches_scalar() -> None:
    """向量化矩阵 vs 逐对 distance()：全矩阵 allclose（等价性核心断言）。"""
    eng = _engine_with_tracks()
    tids = list(eng._tracks.keys())
    # 检测点：部分贴近航迹（门限内）、部分远离（新生航迹域）
    rng = np.random.default_rng(42)
    dets_site = [(float(130.0 + rng.uniform(-25, 25)),
                  float(150.0 + rng.uniform(-25, 25)), (64.0, 64.0), 12.0, 12.0)
                 for _ in range(11)]
    ts = _EPOCH.fromtimestamp(EPOCH_START_S + 8 * 0.04 + 0.04, tz=UTC)
    mat = eng._assoc_matrix(tids, dets_site, ts)
    for ti, tid in enumerate(tids):
        for di, (zx, zy, r_diag, _w, _h) in enumerate(dets_site):
            d_scalar = eng._tracks[tid].distance(zx, zy, ts, r_diag)
            assert mat[ti, di] == np.float64(d_scalar) or \
                abs(mat[ti, di] - d_scalar) < 1e-9 * max(1.0, d_scalar), \
                f"({ti},{di}): vec={mat[ti, di]:.6g} scalar={d_scalar:.6g}"
    # 门限配对集完全一致
    pairs_vec = set((round(d, 6), di, ti) for d, di, ti
                    in eng._assoc_pairs(tids, dets_site, ts))
    pairs_scalar = set()
    for di, (zx, zy, r_diag, _w, _h) in enumerate(dets_site):
        for ti, tid in enumerate(tids):
            d = eng._tracks[tid].distance(zx, zy, ts, r_diag)
            if d < eng.assoc_gate:
                pairs_scalar.add((round(d, 6), di, ti))
    assert pairs_vec == pairs_scalar, (
        f"配对集不一致: vec-only={pairs_vec - pairs_scalar} "
        f"scalar-only={pairs_scalar - pairs_vec}")


def test_assoc_matrix_stale_track_no_predict() -> None:
    """dt≤0 航迹：不预测不加 Q（ghost.predict 早退口径）。

    构造：同一 ts 连续两条消息（不同传感器），第二条计算关联矩阵时
    全部航迹 dt=0 → 矩阵 = 当前（未预测）协方差算出的马氏距离。
    """
    eng = _engine_with_tracks(n_tracks=4)
    tids = list(eng._tracks.keys())
    ts_now = eng._tracks[tids[0]].ts  # 航迹当前时刻（dt=0）
    dets_site = [(140.0, 130.0, (64.0, 64.0), 12.0, 12.0)]
    mat = eng._assoc_matrix(tids, dets_site, ts_now)
    # 标量路径 distance() 内 ghost.predict 对 dt=0 早退 → 等价
    for ti, tid in enumerate(tids):
        d_scalar = eng._tracks[tid].distance(
            dets_site[0][0], dets_site[0][1], ts_now, dets_site[0][2])
        assert abs(mat[ti, 0] - d_scalar) < 1e-9


def test_feed_detect_regression_greedy_11() -> None:
    """向量化后 1-1 贪心语义不变（§11 回归口径）。

    旧「逐检测贪心」缺陷签名：两个检测都命中同一航迹 → 该帧 hits+2、
    只剩 1 条航迹。1-1 语义下：航迹恰吃 1 个检测（hits 6→7），
    第 2 个检测独立新生（hits=1）。等价性已在
    test_assoc_matrix_matches_scalar 全矩阵验证，此处锁行为语义。
    （对照标量路径 tools 级复刻：两路径 x/vx 逐位一致。）
    """
    eng = FusionEngine()
    # 目标航迹：匀速直线 6 帧养成（hits=6）
    for fi in range(6):
        eng.feed_detect(_detect("eo-ir-01", fi * 0.04,
                                [_bbox_det(500.0 + 3.0 * fi, 400.0)]))
    # 第 7 帧双检测：预测位 518 + 更近杂波 519.5（都进门限）
    eng.feed_detect(_detect("eo-ir-01", 6 * 0.04,
                            [_bbox_det(518.0, 400.0),
                             _bbox_det(519.5, 401.0)]))
    assert len(eng._meta) == 2, "两检测应各自归宿：1 更新 + 1 新生"
    t1 = eng._meta["T1"]
    t2 = eng._meta["T2"]
    assert t1.hits == 7, "航迹恰吃 1 个检测（hits=7，双吃=旧缺陷签名）"
    assert t2.hits == 1, "杂波独立新生，未被丢弃也未被合并"


# ---- 性能基准（au410 段负载口径）----------------------------------------------

def test_assoc_perf_au410_load() -> None:
    """26 航迹 × 11 检测：加速比 ≥5 且矩阵 <10ms（标量口径 51.6ms/帧）。"""
    eng = _engine_with_tracks(n_tracks=26)
    tids = list(eng._tracks.keys())
    ts = _EPOCH.fromtimestamp(EPOCH_START_S + 8 * 0.04 + 0.04, tz=UTC)
    rng = np.random.default_rng(7)
    dets_site = [(float(130.0 + rng.uniform(-30, 30)),
                  float(150.0 + rng.uniform(-30, 30)), (64.0, 64.0), 12.0, 12.0)
                 for _ in range(11)]

    # 预热（首次调用含 einsum 分派表构建）
    eng._assoc_matrix(tids, dets_site, ts)

    reps = 10
    t0 = time.perf_counter()
    for _ in range(reps):
        eng._assoc_matrix(tids, dets_site, ts)
    t_vec = (time.perf_counter() - t0) / reps

    t0 = time.perf_counter()
    for _ in range(reps):
        for _di, (zx, zy, r_diag, _w, _h) in enumerate(dets_site):
            for tid in tids:
                eng._tracks[tid].distance(zx, zy, ts, r_diag)
    t_scalar = (time.perf_counter() - t0) / reps

    speedup = t_scalar / t_vec
    print(f"[perf-r12] 26 tracks x 11 dets: vec={t_vec * 1000:.2f}ms "
          f"scalar={t_scalar * 1000:.2f}ms speedup={speedup:.1f}x")
    assert t_vec < 0.010, f"向量化矩阵 {t_vec * 1000:.2f}ms >= 10ms"
    assert speedup >= 5.0, f"加速比 {speedup:.1f}x < 5x"


if __name__ == "__main__":
    raise SystemExit(__import__("pytest").main([__file__, "-v", "-s"]))
