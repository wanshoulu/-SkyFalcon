"""eval_au410 M4 预演口径守卫：Pd@R 像素分档 + 假目标率。

mini 场景直跑真管线（BlobDetector + IoUTracker，64×64×6 帧毫秒级）：
- clean：移动真目标、无杂波 → ratio=0、近档 Pd@R 全命中（含确认延迟）；
- clutter：静态假亮点 → 出生速度门限（v1.3）拦截，不进确认航迹，ratio 不受污染；
- drift：移动假亮点（无真值）→ 确认成假航迹 → false_track_ratio=0.5（负例守卫）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.eval_au410 import run_pipeline  # noqa: E402


def _mk_scene(tmp_path: Path, mode: str) -> Path:
    """6 帧 64×64 场景：真目标 2px/帧移动；mode 控制杂波形态。"""
    n, fps = 6, 10
    rng = np.random.RandomState(0)
    frames = rng.randint(0, 6, (n, 64, 64)).astype(np.uint8)
    truth = np.zeros((n, 1, 3), dtype=np.float32)
    for i in range(n):
        x, y = 18 + 2 * i, 24  # 2 px/帧 > min_confirm_speed 0.8
        frames[i, y - 2:y + 3, x - 2:x + 3] = 220
        truth[i, 0] = (float(x), float(y), 1.0)
    if mode == "clutter":  # 静态假亮点：速度≈0，出生门限拦下
        for i in range(n):
            frames[i, 8:13, 50:55] = 200
    elif mode == "drift":  # 移动假亮点：会确认 → 假航迹
        for i in range(n):
            fx = 44 + 2 * i
            frames[i, 46:51, fx:fx + 5] = 200

    stem = f"mini_{mode}"
    np.save(tmp_path / f"{stem}_c0.npy", frames)
    np.save(tmp_path / f"{stem}_truth.npy", truth)
    (tmp_path / f"{stem}_meta.json").write_text(
        json.dumps({"n_frames": n, "fps": fps, "segment": stem}), encoding="utf-8")
    return tmp_path / stem


def test_clean_scene_zero_false_ratio(tmp_path: Path) -> None:
    r = run_pipeline(_mk_scene(tmp_path, "clean"), min_confirm_speed_px=0.8)
    assert r["n_out_tracks"] == 1
    assert r["false_tracks"] == 0
    assert r["false_track_ratio"] == 0.0
    # 目标距中心 (32,32) 约 8.9~16.1px，r_max≈45.25 → 落 near(<15.08)/mid 档
    assert r["pd_at_r_bins"]["near"]["n_truth"] >= 4
    assert r["pd_at_r_bins"]["near"]["pd"] > 0.5  # 含 3 帧确认延迟的帧级命中
    assert r["pd_at_r_bins"]["far"]["n_truth"] == 0
    assert r["pd_at_r_bins"]["far"]["pd"] is None  # 无样本档 → None 而非 0


def test_static_clutter_blocked_by_speed_gate(tmp_path: Path) -> None:
    r = run_pipeline(_mk_scene(tmp_path, "clutter"), min_confirm_speed_px=0.8)
    assert r["false_tracks"] == 0  # 静态假亮点未进确认航迹
    assert r["false_track_ratio"] == 0.0


def test_drifting_clutter_counts_as_false_track(tmp_path: Path) -> None:
    r = run_pipeline(_mk_scene(tmp_path, "drift"), min_confirm_speed_px=0.8)
    # 移动假亮点过速度门限被确认，但 tol 内从未命中真值 → 假航迹
    assert r["false_tracks"] == 1
    assert r["n_out_tracks"] == 2
    assert r["false_track_ratio"] == 0.5
    assert r["pd_at_r_bins"]["near"]["n_truth"] >= 4  # 真目标分档不受假航迹影响
