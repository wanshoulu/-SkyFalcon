"""威胁评估几何口径测试（Trae 审查 #1 修复的防降级单测）。

口径（threat-assessment.md §2 + cloud/main.py 场地约定）：
距离轴分母 = 视场半径，必须由构造方传入——此前 assess.py 硬编码
400（M1 640×480 残留），sim 1920×1080 下 dist_ratio 放大 2.75 倍。
v2 增补：运动学方向性判据 / 徘徊轴 / 触发轴标注 / 状态防泄漏。
"""
from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cloud.main import CORE_POINTS, VIEW_RADIUS, build_assessor  # noqa: E402
from cloud.threat.assess import (  # noqa: E402
    ADVICE_TEMPLATES,
    DIST_CRITICAL,
    FORBIDDEN_ADVICE_KEYWORDS,
    ThreatAssessor,
    ThreatLevel,
    advice_for,
)


class _T:  # 最小航迹桩（assess 只读 x/y/vx/vy/track_id）
    def __init__(self, x, y, vx=0.0, vy=0.0, tid="T1"):
        self.x, self.y, self.vx, self.vy, self.track_id = x, y, vx, vy, tid


class _T3D(_T):  # stereo 3D 轨桩：额外带 u（相对站点高度，米）
    def __init__(self, x, y, vx=0.0, vy=0.0, tid="S1", u=None):
        super().__init__(x, y, vx, vy, tid)
        self.u = u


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
    # v2：触发轴标注（威胁文档 §2「reason 标注触发轴」）
    assert "距离" in a.axis_reason["T1"]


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
    """运动学阈值可参数化（分辨率耦合——au410 低分辨率下同速度更显著）。

    v2 方向性语义：high 档需朝核心（夹角 < 30° 且闭合速度达阈值）；
    横穿/远离封顶 medium（业界对齐：approach directionality 判据，
    v1 纯速度大小分档已废弃）。位置 (960,1250) dist_ratio≈0.645
    → 距离轴 low，纯运动学轴判读。
    """
    a = ThreatAssessor(core_points=[(960, 540)], view_radius=1100.0,
                       speed_high_px=60.0, speed_medium_px=20.0)
    # 朝核心高速（核心在上方，vy 负向）→ high
    assert a.assess(_T(960, 1250, vy=-65, tid="T1")) == ThreatLevel.HIGH
    # 中速 → medium（速度档）
    assert a.assess(_T(960, 1250, vy=-25, tid="T2")) == ThreatLevel.MEDIUM
    # 同速横穿 → 封顶 medium（v1 对照：纯速度分档下为 high）
    assert a.assess(_T(960, 1250, vx=65, tid="T3")) == ThreatLevel.MEDIUM


def test_kinematic_axis_directionality():
    """v2 方向性判据守卫：同速度下「朝核心逼近」与「横穿/远离」分档差异。"""
    a = ThreatAssessor(core_points=[(960, 540)], view_radius=1100.0,
                       speed_high_px=80.0, speed_medium_px=30.0)
    # 朝核心高速 → high，axis_reason 标注「接近」
    assert a.assess(_T(960, 1250, vy=-95, tid="K1")) == ThreatLevel.HIGH
    assert "接近" in a.axis_reason["K1"]
    # 同速横穿 / 远离 → medium，标注「偏离」
    assert a.assess(_T(960, 1250, vx=95, tid="K2")) == ThreatLevel.MEDIUM
    assert "偏离" in a.axis_reason["K2"]
    assert a.assess(_T(960, 1250, vy=95, tid="K3")) == ThreatLevel.MEDIUM
    # 中速朝核心（闭合 50 < 80）→ medium（速度档，不到 high）
    assert a.assess(_T(960, 1250, vy=-50, tid="K4")) == ThreatLevel.MEDIUM


def test_loiter_axis_triggers(monkeypatch):
    """徘徊轴：低速 + 位置漂移 < 半径持续 ≥10s → 至少 medium（悬停侦察）。"""
    a = ThreatAssessor(core_points=[(960, 540)], view_radius=1100.0)
    t0 = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: t0[0])
    trk = _T(960, 1250, vx=1.0, vy=-1.0, tid="L1")  # speed≈1.4 < 15
    assert a.assess(trk) == ThreatLevel.LOW
    for i in range(1, 12):
        t0[0] = 100.0 + i
        trk.x += 1.0  # 微抖：10s 累计漂移 ~11px < 40 半径
        lvl = a.assess(trk)
        assert lvl == (ThreatLevel.MEDIUM if i >= 10 else ThreatLevel.LOW)
    assert "徘徊" in a.axis_reason["L1"]


def test_loiter_resets_on_drift_and_speed(monkeypatch):
    """徘徊重置：漂移超半径或速度超阈值 → 重新计时；速度中低速直行不徘徊。"""
    a = ThreatAssessor(core_points=[(960, 540)], view_radius=1100.0)
    t0 = [200.0]
    monkeypatch.setattr(time, "monotonic", lambda: t0[0])
    # ① 漂移重置
    trk = _T(960, 1250, tid="L2")
    a.assess(trk)                      # t=200 记起点
    t0[0] = 206.0
    trk.x += 100.0                     # 漂移 100px ≥ 40 → 起点重置
    assert a.assess(trk) == ThreatLevel.LOW
    t0[0] = 212.0                      # 重置后仅 6s < 10s
    assert a.assess(trk) == ThreatLevel.LOW
    t0[0] = 217.0                      # 重置后 11s → 触发
    assert a.assess(trk) == ThreatLevel.MEDIUM
    # ② 速度重置：中低速（25px/s）直行 → 清除徘徊，走速度档（<medium 阈值）
    t0[0] = 220.0
    trk.vx = 25.0
    assert a.assess(trk) == ThreatLevel.LOW
    trk.vx = 0.0                        # 再悬停：从清除时刻重新计时
    t0[0] = 230.0                       # 首次悬停：记起点（不触发）
    assert a.assess(trk) == ThreatLevel.LOW
    t0[0] = 240.0                       # 悬停 10s：10 ≥ 10 → 触发
    assert a.assess(trk) == ThreatLevel.MEDIUM


def test_prune_dead_tracks():
    """状态防泄漏：prune 裁剪去消亡航迹的去抖/徘徊/轴标注（7×24 守卫）。"""
    a = ThreatAssessor(core_points=[(960, 540)], view_radius=1100.0)
    for tid in ("P1", "P2", "P3"):
        a.assess(_T(960, 1250, tid=tid))
    assert len(a._state) == 3
    a.prune({"P2"})
    assert set(a._state) == {"P2"}
    assert set(a.axis_reason) == {"P2"}
    assert set(a._loiter) == {"P2"}
    assert set(a.axis_kind) == {"P2"}


def test_low_altitude_axis():
    """低空轴（v2.1）：3D 轨 u < 50m → 至少 medium；2D 轨无 u 不参与。"""
    a = ThreatAssessor(core_points=[(960, 540)], view_radius=1100.0)
    # 远场（距离轴 low）+ 低空 30m → medium，axis_reason 标注「低空」
    assert a.assess(_T3D(960, 1250, tid="S1", u=30.0)) == ThreatLevel.MEDIUM
    assert "低空" in a.axis_reason["S1"]
    assert a.axis_kind["S1"] == "low-alt"
    # 同位置高空 100m → 不触发
    assert a.assess(_T3D(960, 1250, tid="S2", u=100.0)) == ThreatLevel.LOW
    # 2D 轨无 u（FusedTrack 接口）→ 回归守卫：不受低空轴影响
    assert a.assess(_T(960, 1250, tid="S3")) == ThreatLevel.LOW
    # 低空 + 朝核心高速：主轴 approach（逼近优先于低空），等级取大 high
    t = _T3D(960, 1250, vy=-95, tid="S4", u=30.0)
    assert a.assess(t) == ThreatLevel.HIGH
    assert a.axis_kind["S4"] == "approach"
    # 阈值可参数化（au410 等低空标准收紧场景）
    b = ThreatAssessor(core_points=[(960, 540)], view_radius=1100.0,
                       low_alt_m=20.0)
    assert b.assess(_T3D(960, 1250, tid="S5", u=30.0)) == ThreatLevel.LOW


def test_advice_for_compliance_and_scenarios():
    """M5 反制建议 v1：轴感知文案合规守卫 + 场景化断言。

    合规红线（risk-register R01）：建议只描述人工/授权动作，永不产
    执行指令（黑名单关键词）；payload 语义不在此测（_alert_payload 断言）。
    """
    # 全部组合（轴 × 级别）非空且不踩执行指令黑名单
    for kind in (None, "approach", "loiter", "low-alt", "speed", "distance"):
        for lv in ThreatLevel:
            text = advice_for(lv, kind)
            assert text, f"empty advice: {kind}/{lv}"
            assert not any(kw in text for kw in FORBIDDEN_ADVICE_KEYWORDS), (
                f"forbidden kw in advice ({kind}/{lv}): {text}")
    # 场景化：主轴文案区别于 M1 固定模板，且描述正确的人工动作
    assert "逼近" in advice_for(ThreatLevel.HIGH, "approach")
    assert "安保值班" in advice_for(ThreatLevel.HIGH, "approach")
    assert "徘徊" in advice_for(ThreatLevel.MEDIUM, "loiter")
    assert "低空" in advice_for(ThreatLevel.MEDIUM, "low-alt")
    assert "授权处置机构" in advice_for(ThreatLevel.CRITICAL, "approach")
    # 距离/速度主轴与未知轴 → M1 固定模板（口径不变）
    assert advice_for(ThreatLevel.HIGH, None) == ADVICE_TEMPLATES[ThreatLevel.HIGH]
    assert advice_for(ThreatLevel.HIGH, "distance") == ADVICE_TEMPLATES[ThreatLevel.HIGH]
    assert advice_for(ThreatLevel.LOW, "approach") == ADVICE_TEMPLATES[ThreatLevel.LOW]
