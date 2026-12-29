"""威胁评估几何口径测试（Trae 审查 #1 修复的防降级单测）。

口径（threat-assessment.md §2 + cloud/main.py 场地约定）：
距离轴分母 = 视场半径，必须由构造方传入——此前 assess.py 硬编码
400（M1 640×480 残留），sim 1920×1080 下 dist_ratio 放大 2.75 倍。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cloud.main import CORE_POINTS, VIEW_RADIUS, build_assessor  # noqa: E402
from cloud.threat.assess import (  # noqa: E402
    DIST_CRITICAL,
    ThreatAssessor,
    ThreatLevel,
)


class _T:  # 最小航迹桩（assess 只读 x/y/vx/vy/track_id）
    def __init__(self, x, y, vx=0.0, vy=0.0, tid="T1"):
        self.x, self.y, self.vx, self.vy, self.track_id = x, y, vx, vy, tid


def test_view_radius_is_required_not_defaulted():
    """view_radius 必传：不传直接 TypeError（防「定义了但没传」复发）。"""
    try:
        ThreatAssessor(core_points=[(960, 540)])  # type: ignore[call-arg]
    except TypeError:
        return
    raise AssertionError("view_radius 必须是必传参数")


def test_sim_geometry_distance_axis():
    """sim 1920×1080：临界距离 = 0.15 × 1100 ≈ 165px 处恰为 critical。"""
    a = ThreatAssessor(core_points=CORE_POINTS, view_radius=VIEW_RADIUS)
    # 核心正 160px（< 0.15×1100=165）→ critical
    assert a.assess(_T(960, 540 + 160)) == ThreatLevel.CRITICAL
    # 核心正 200px（0.15R < d < 0.35R）→ high（速度 0 走纯距离轴）
    assert a.assess(_T(960, 540 + 200, tid="T2")) == ThreatLevel.HIGH
    # 修复前口径对照：硬编码 400 时 200px → dist_ratio=0.5 → medium
    # （距离轴系统性失真——本测试钉住修复后口径）
    assert DIST_CRITICAL * VIEW_RADIUS == 165.0


def test_build_assessor_env_override():
    """非 sim 分辨率（au410 640×512）经环境变量覆盖几何。"""
    os.environ["SF_CORE_POINTS"] = "[[320,256]]"
    os.environ["SF_VIEW_RADIUS"] = "410.0"
    try:
        a = build_assessor()
        assert a.core_points == [(320.0, 256.0)]
        assert a.view_radius == 410.0
        # au410 目标 (288,332) 距核心 √(32²+76²) ≈ 82.5px
        # dist_ratio ≈ 0.20 → high（0.15 < r < 0.35）
        assert a.assess(_T(288, 332)) == ThreatLevel.HIGH
    finally:
        os.environ.pop("SF_CORE_POINTS", None)
        os.environ.pop("SF_VIEW_RADIUS", None)


def test_speed_thresholds_parameterizable():
    """运动学阈值可参数化（分辨率耦合——au410 低分辨率下同速度更显著）。"""
    a = ThreatAssessor(core_points=[(960, 540)], view_radius=1100.0,
                       speed_high_px=60.0, speed_medium_px=20.0)
    # 目标放在远处（纯速度轴主导）：960,1050 → 距核心 510px，
    # dist_ratio≈0.46（low 段），等级取决于速度轴
    assert a.assess(_T(960, 1050, vy=65, tid="T1")) == ThreatLevel.HIGH
    assert a.assess(_T(960, 1050, vy=25, tid="T2")) == ThreatLevel.MEDIUM
