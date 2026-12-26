"""传感器外参（local → site 像素系）。设计：docs/02-tech-design/fusion.md §9。

与 sim.msim 的 SENSOR_EXTRINSICS 常量同值（云侧独立副本，避免 cloud→sim
跨域 import）；契约测试 tests/test_msim.py / test_fusion_m2.py 断言两侧
互逆变换往返恒等 —— 数值漂移在测试层拦截。
公式：p_s = R(−θ)·(p_l − c − [dx, dy]) + c，c = FRAME_CENTER。
"""

from __future__ import annotations

import math

# 外参表（site → local 由 sim.msim 施加；本表用于 local → site 还原）
SENSOR_EXTRINSICS: dict[str, dict[str, float]] = {
    "radar-01": {"dx": 60.0, "dy": -40.0, "rot_deg": 8.0},
    "acoustic-01": {"dx": -120.0, "dy": 90.0, "rot_deg": -12.0},
}

FRAME_CENTER = (960.0, 540.0)  # 1920×1080 画面中心（fusion.md §9）


def local_to_site(p: tuple[float, float], ext: dict[str, float],
                  center: tuple[float, float] = FRAME_CENTER) -> tuple[float, float]:
    """local → site：p_s = R(−θ)·(p_l − c − [dx, dy]) + c。

    R(−θ) 为 sim.msim site_to_local 旋转 R(θ) 的逆。v0.2 修复：此前角度
    取了 −rot_deg 且套用 (c·dx − s·dy) 公式，实际与 site_to_local 同向
    （往返 = R(2θ)，radar 8° → ~130px、acoustic 12° → ~220px 偏差，
    量测落关联门外 → 航迹碎片化）。契约测试现直测 cloud 侧函数。
    """
    a = math.radians(ext["rot_deg"])
    c, s = math.cos(a), math.sin(a)
    cx, cy = center
    dx, dy = p[0] - cx - ext["dx"], p[1] - cy - ext["dy"]
    return (c * dx - s * dy + cx, s * dx + c * dy + cy)


def to_site(p: tuple[float, float], sensor_id: str,
            frame: str) -> tuple[float, float]:
    """按消息的 frame 字段归一化到 site 系（site 直接透传；local 查表变换）。"""
    if frame != "local" or sensor_id not in SENSOR_EXTRINSICS:
        return p
    return local_to_site(p, SENSOR_EXTRINSICS[sensor_id])


__all__ = ["SENSOR_EXTRINSICS", "FRAME_CENTER", "local_to_site", "to_site"]
