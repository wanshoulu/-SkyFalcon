"""速度门限语义单测：净位移平均速度（非 EMA 瞬时速度）。

回归背景：EMA 版门限在 144550 段把 e2e continuity 从 80% 打到 73%
（断链重开后 EMA 从 0 收敛，慢速相持续不确认）。净位移平均版：
- 匀速目标第 1 帧起平均速度即等于真实速度（无收敛滞后）；
- iid 质心抖动自抵消（σ/√n 衰减），静态杂波永不确认。
"""

import random

from edge.detect.detector import Detection
from edge.track.tracker import IoUTracker, TrackStatus


def _det(cx: float, cy: float) -> Detection:
    """以中心坐标造一个 8×8 检测。"""
    return Detection(bbox=(cx - 4.0, cy - 4.0, 8.0, 8.0), conf=0.9,
                     cls="uav")


def _statuses(tracker: IoUTracker, dets: list[Detection]) -> list[TrackStatus]:
    out = tracker.update(dets)
    return [t.status for t in out]


def test_static_jitter_never_confirms() -> None:
    """静态热斑 + iid 抖动（σ≈1px）：任意多帧都不确认。"""
    rng = random.Random(42)
    tracker = IoUTracker(min_confirm_speed_px=0.8)
    for _ in range(60):
        jx = rng.gauss(0.0, 1.0)
        jy = rng.gauss(0.0, 1.0)
        statuses = _statuses(tracker, [_det(100.0 + jx, 100.0 + jy)])
        assert TrackStatus.CONFIRMED not in statuses


def test_constant_velocity_confirms_without_lag() -> None:
    """1 px/帧匀速目标：hits=confirm_frames 当帧即确认（EMA 版需 1-2
    帧收敛）。"""
    tracker = IoUTracker(min_confirm_speed_px=0.8)
    confirmed_at: int | None = None
    for i in range(10):
        statuses = _statuses(tracker, [_det(50.0 + i * 1.0, 60.0)])
        if TrackStatus.CONFIRMED in statuses:
            confirmed_at = i
            break
    assert confirmed_at == 2  # 第 3 帧（i=2，hits=3）即确认


def test_gate_zero_static_confirms() -> None:
    """门限 0（合成场景默认）：静态目标 3 帧即确认——口径不变。"""
    tracker = IoUTracker(min_confirm_speed_px=0.0)
    confirmed_at: int | None = None
    for i in range(6):
        statuses = _statuses(tracker, [_det(100.0, 100.0)])
        if TrackStatus.CONFIRMED in statuses:
            confirmed_at = i
            break
    assert confirmed_at == 2


def test_slow_phase_recovers_after_rebirth() -> None:
    """断链重开（新 tentative 轨）后进入慢速相 0.9 px/帧：
    平均速度语义下数帧内确认（EMA 版收敛到 0.9 需要更多帧且初始
    窗口内低于门限）。"""
    tracker = IoUTracker(min_confirm_speed_px=0.8)
    # 先跑一段正常速度让原始轨确认
    for i in range(5):
        _statuses(tracker, [_det(50.0 + i * 2.0, 60.0)])
    # 轨迹跳变 30px → 关联失败 → 旧轨 coast、检测开新 tentative 轨
    confirmed_at: int | None = None
    for i in range(12):
        statuses = _statuses(tracker, [_det(80.0 + i * 0.9, 60.0)])
        news = [s for s in statuses if s == TrackStatus.CONFIRMED]
        if news:
            confirmed_at = i
            break
    assert confirmed_at is not None and confirmed_at <= 4
