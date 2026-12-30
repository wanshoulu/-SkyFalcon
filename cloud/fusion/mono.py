"""单目几何估计（v1.5 §4b est 字段）。依据：docs/00-research/3d-localization-survey.md R1。

针孔模型 + 尺寸先验测距（survey §2 单目几何路线，IEEE 9322358 同型）：
- 距离：Z = f_px · size_prior_m / h_px（目标实际高度 / 像素高度）；
- 方位/俯仰：az = atan((u−cx)/f)，el = atan((cy−v)/f)（相机系，el 上为正）；
- 不确定度：σ_Z/Z ≈ σ_h/h_px（相对误差传播），σ_h 为 bbox 边缘噪声。

精度声明（契约 §4b）：**示意级**——au410 无焦距元数据与 3D GT（survey §4
实测），单目远小目标深度是公开难题；可验证 3D 路线是 stereo.py（§4c）。
标定假设与 fusion/geo.py SITE_CALIB 同源：1920px 视场 ≈ 90° 水平 FOV
→ f_px = 960。
"""

from __future__ import annotations

import math

# 相机假设（合成/au410 站点标定级；真实部署须实测焦距后覆盖）
MONO_CAM = {
    "f_px": 960.0,           # 焦距（像素）：1920px 视场、水平 FOV≈90°
    "center_px": (960.0, 540.0),  # 主点（1920×1080 画面中心）
    "size_prior_m": 0.35,    # 目标尺寸先验（典型消费级四轴翼展，米）
    "sigma_h_px": 1.5,       # bbox 高度边缘噪声（像素）
    "sigma_range_floor_m": 2.0,   # σ_Z 下限（米）
    "alt0_m": 50.0,          # 站点海拔（geo.py SITE_CALIB 同值）
}

# 契约 §4b 保留字段（method 固定 mono-geometry）
_METHOD = "mono-geometry"


def estimate(x: float, y: float, h_px: float,
             cam: dict | None = None) -> dict | None:
    """融合航迹像素位置 + 最近 EO bbox 高 → est payload（契约 §4b）。

    h_px ≤ 0 或非 EO bbox（point 量测足迹）时返回 None（不产出弱估计）。
    """
    c = cam or MONO_CAM
    if h_px is None or h_px <= 0:
        return None
    f = c["f_px"]
    cx, cy = c["center_px"]
    prior = c["size_prior_m"]
    z_m = f * prior / h_px
    sigma = max(c["sigma_range_floor_m"], z_m * c["sigma_h_px"] / h_px)
    az = math.degrees(math.atan((x - cx) / f))
    el = math.degrees(math.atan((cy - y) / f))
    return {
        "method": _METHOD,
        "range_m": round(z_m, 2),
        "range_sigma_m": round(sigma, 2),
        "az_deg": round(az, 2),
        "el_deg": round(el, 2),
        "size_prior_m": prior,
    }


def altitude_offset(est: dict | None) -> float:
    """est → 相对站点海拔的高度偏移（米）：Δh = Z·sin(el)。

    契约 §4a v1.5：geo.alt_m = 站点海拔 + Δh（有 est 时）。
    """
    if est is None:
        return 0.0
    return est["range_m"] * math.sin(math.radians(est["el_deg"]))


__all__ = ["MONO_CAM", "estimate", "altitude_offset"]
