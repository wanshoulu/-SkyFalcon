"""近邻航迹合并（检测分裂治理）语义单测。

背景（M4 路线① au410 实测）：碎轨 gap 为负（同帧多轨并存），成因是
blob 一分为二后两轨并行抢检测。合并条件 = 距离 < merge_dist_px 且
速度差 < 1.5 px/帧；默认关（merge_dist_px=0）。
"""

from edge.detect.detector import Detection
from edge.track.tracker import IoUTracker


def _det(cx: float, cy: float) -> Detection:
    return Detection(bbox=(cx - 4.0, cy - 4.0, 8.0, 8.0), conf=0.9, cls="uav")


def test_merge_default_off() -> None:
    """默认（merge_dist_px=0）：两近轨并行共存，存量行为不变。"""
    trk = IoUTracker()
    tracks = []
    for i in range(6):
        tracks = trk.update([_det(100.0 + 2 * i, 100.0), _det(112.0 + 2 * i, 100.0)])
    assert len(tracks) == 2


def test_split_tracks_merge_when_enabled() -> None:
    """同向同速近轨（分裂形态）→ 合并为单轨。"""
    trk = IoUTracker(merge_dist_px=20.0)
    tracks = []
    for i in range(8):
        tracks = trk.update([_det(100.0 + 2 * i, 100.0), _det(112.0 + 2 * i, 100.0)])
    assert len(tracks) == 1  # 速度同为 2px/帧，Δv≈0 → 吸收


def test_velocity_gate_blocks_merge() -> None:
    """近距离但速度差大（真轨 2px/帧 vs 静态热斑 0）→ 不合并。

    回归背景：无速度门版本在 au410 上把真轨喂给更稳定可见的热斑
    假轨，continuity 92%→34%。
    """
    trk = IoUTracker(merge_dist_px=20.0)
    tracks = []
    for i in range(8):
        tracks = trk.update([_det(100.0 + 2 * i, 100.0), _det(112.0, 100.0)])
    assert len(tracks) == 2  # Δv=2 > 1.5 → 门限拦下
