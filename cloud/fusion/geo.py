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
                 calib: dict | None = None,
                 alt_m: float | None = None) -> dict[str, float]:
    """site 像素坐标 → {lat, lon, alt_m}（WGS84，契约 §4a geo 字段）。

    v1.5：alt_m 可覆盖（单目几何估计高度 = 站点海拔 + est Δh，契约 §4a）；
    缺省仍返回站点海拔（M1/M2 示意值语义）。
    """
    c = calib or SITE_CALIB
    cx, cy = c["center_px"]
    east = (x - cx) * c["m_per_px"]
    north = -(y - cy) * c["m_per_px"]
    lat = c["lat0"] + north / _M_PER_DEG_LAT
    lon = c["lon0"] + east / (_M_PER_DEG_LAT * math.cos(math.radians(c["lat0"])))
    return {"lat": round(lat, 6), "lon": round(lon, 6),
            "alt_m": round(alt_m if alt_m is not None else c["alt0_m"], 2)}


def enu_to_geo(e: float, n: float, u: float,
               calib: dict | None = None) -> dict[str, float]:
    """ENU（米）→ {lat, lon, alt_m}（契约 §4a geo；v1.5 §4c 双站 3D 航迹）。

    与 pixel_to_geo 同一原点/比例，但 lat/lon 直接由 ENU 换算——3D
    航迹的水平位置是真实几何，不经「地面平面 + 像素」路径（该路径
    的平面假设对空中目标不成立）；alt = 站点海拔 + u。
    """
    c = calib or SITE_CALIB
    lat = c["lat0"] + n / _M_PER_DEG_LAT
    lon = c["lon0"] + e / (_M_PER_DEG_LAT * math.cos(math.radians(c["lat0"])))
    return {"lat": round(lat, 6), "lon": round(lon, 6),
            "alt_m": round(c["alt0_m"] + u, 2)}


__all__ = ["SITE_CALIB", "pixel_to_geo", "enu_to_geo"]
