"""像素系 → WGS84 地理坐标（v1.1 track.geo）。设计：fusion.md §10。

标定（SITE_CALIB）：M2 合成场景的地面标定假设——
- 视场中心 (960, 540) 对应站点 (lat0, lon0)，海拔 alt0_m；
- m_per_px：米/像素（合成场景假定 0.05，即 1920px ≈ 96m 视场宽）；
- 纵轴向下（图像系）→ 北向为负 y。
换算：east = (x−cx)·mpp；north = −(y−cy)·mpp；
lat = lat0 + north/111320；lon = lon0 + east/(111320·cos lat0)。
"""

from __future__ import annotations

import math

SITE_CALIB = {
    "lat0": 39.9042,        # 站点纬度（度）
    "lon0": 116.4074,       # 站点经度（度）
    "m_per_px": 0.05,       # 米/像素
    "alt0_m": 50.0,         # 站点海拔（米）
    "center_px": (960.0, 540.0),
}

_M_PER_DEG_LAT = 111320.0


def pixel_to_geo(x: float, y: float,
                 calib: dict | None = None) -> dict[str, float]:
    """site 像素坐标 → {lat, lon, alt_m}（WGS84，契约 §4a geo 字段）。"""
    c = calib or SITE_CALIB
    cx, cy = c["center_px"]
    east = (x - cx) * c["m_per_px"]
    north = -(y - cy) * c["m_per_px"]
    lat = c["lat0"] + north / _M_PER_DEG_LAT
    lon = c["lon0"] + east / (_M_PER_DEG_LAT * math.cos(math.radians(c["lat0"])))
    return {"lat": round(lat, 6), "lon": round(lon, 6), "alt_m": c["alt0_m"]}


__all__ = ["SITE_CALIB", "pixel_to_geo"]
