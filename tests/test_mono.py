"""M4 R1 单目几何估计测试：est 字段数学、geo 高度合成、track payload。

覆盖（设计依据：contracts-v1 §4b、cloud/fusion/mono.py）：
- estimate 的针孔测距/σ 传播/角度定义（中心像点 az=el=0）；
- h_px 非法输入 → None（不发 est）；
- _track_payload 合成：有 est 时 geo.alt_m = 站点海拔 + Δh；est 缺省。
"""

from __future__ import annotations

import math
from datetime import UTC, datetime

from cloud.fusion.engine import FusedTrack
from cloud.fusion.geo import SITE_CALIB, enu_to_geo, pixel_to_geo
from cloud.fusion.mono import MONO_CAM, altitude_offset, estimate

# ── estimate 数学 ───────────────────────────────────────────

def test_estimate_center_pixel() -> None:
    """主点：az=el=0，range = f·prior/h。"""
    h_px = 6.4  # → Z = 960·0.35/6.4 = 52.5 m
    est = estimate(960.0, 540.0, h_px)
    assert est is not None
    assert est["method"] == "mono-geometry"
    assert abs(est["range_m"] - 52.5) < 0.05
    assert est["az_deg"] == 0.0
    assert est["el_deg"] == 0.0
    assert est["size_prior_m"] == MONO_CAM["size_prior_m"]


def test_estimate_angles() -> None:
    """az 右正 / el 上正（图像 y 向下）。"""
    est = estimate(1060.0, 490.0, 8.0)  # 右 100px、上 50px
    assert est is not None
    assert est["az_deg"] > 0
    assert est["el_deg"] > 0
    assert abs(est["az_deg"] - math.degrees(math.atan(100 / 960))) < 0.01
    assert abs(est["el_deg"] - math.degrees(math.atan(50 / 960))) < 0.01


def test_estimate_sigma_propagation() -> None:
    """σ_Z = max(floor, Z·σ_h/h_px)：近目标吃下限，远目标吃传播。"""
    near = estimate(960.0, 540.0, 60.0)   # Z=5.6m, 传播项 0.14m → 下限 2m
    far = estimate(960.0, 540.0, 2.0)     # Z=168m, 传播项 126m
    assert near is not None and far is not None
    assert near["range_sigma_m"] == MONO_CAM["sigma_range_floor_m"]
    expected = 168.0 * MONO_CAM["sigma_h_px"] / 2.0
    assert abs(far["range_sigma_m"] - expected) < 1.0


def test_estimate_invalid_height() -> None:
    """h_px ≤ 0 / None → None（无尺寸先验可用）。"""
    assert estimate(960.0, 540.0, 0.0) is None
    assert estimate(960.0, 540.0, -3.0) is None
    assert estimate(960.0, 540.0, None) is None


def test_altitude_offset() -> None:
    """Δh = range·sin(el)：仰角正 → 目标高于站点海拔。"""
    est = {"range_m": 100.0, "el_deg": 30.0}
    assert abs(altitude_offset(est) - 50.0) < 0.01
    est_down = {"range_m": 100.0, "el_deg": -30.0}
    assert abs(altitude_offset(est_down) + 50.0) < 0.01


# ── geo 合成 ────────────────────────────────────────────────

def test_enu_to_geo_roundtrip() -> None:
    """enu_to_geo 与 pixel_to_geo 同一原点/比例（水平轴）。"""
    # 像素 (1060, 490) ↔ ENU (east=5m, north=2.5m)
    g1 = pixel_to_geo(1060.0, 490.0)
    g2 = enu_to_geo(5.0, 2.5, 10.0)
    assert abs(g1["lat"] - g2["lat"]) < 1e-9
    assert abs(g1["lon"] - g2["lon"]) < 1e-9
    assert abs(g2["alt_m"] - (SITE_CALIB["alt0_m"] + 10.0)) < 0.01


def test_pixel_to_geo_alt_override() -> None:
    """alt_m 覆盖参数生效（v1.5 §4a：est 合成高度）。"""
    g = pixel_to_geo(960.0, 540.0, alt_m=73.4)
    assert g["alt_m"] == 73.4
    assert pixel_to_geo(960.0, 540.0)["alt_m"] == SITE_CALIB["alt0_m"]


# ── _track_payload 合成（est → geo.alt_m） ─────────────────

def test_track_payload_est_injects_geo_alt() -> None:
    """last_h_px>0 → est 出现，geo.alt_m = 站点海拔 + Δh。"""
    from cloud.main import _track_payload

    t = FusedTrack(
        track_id="T1", x=960.0, y=490.0, vx=0.0, vy=0.0, hits=5,
        sensor_ids={"eo-ir-01"},
        last_update=datetime(2026, 12, 30, 4, 0, 0, tzinfo=UTC),
        last_w_px=8.0, last_h_px=6.4)
    p = _track_payload(t, "2026-12-30T04:00:00.000Z")
    assert p["est"] is not None
    assert p["est"]["method"] == "mono-geometry"
    assert p["geo"]["alt_m"] == round(
        SITE_CALIB["alt0_m"] + altitude_offset(p["est"]), 2)
    # state/quality 照常
    assert p["quality"] == round(5 / 10.0, 3)


def test_track_payload_no_est_when_point_track() -> None:
    """point 类量测（last_h_px=0）→ 不发 est，geo.alt_m = 站点海拔示意值。"""
    from cloud.main import _track_payload

    t = FusedTrack(
        track_id="T2", x=960.0, y=540.0, vx=0.0, vy=0.0, hits=5,
        sensor_ids={"radar-01"},
        last_update=datetime(2026, 12, 30, 4, 0, 0, tzinfo=UTC))
    p = _track_payload(t, "2026-12-30T04:00:00.000Z")
    assert "est" not in p
    assert p["geo"]["alt_m"] == SITE_CALIB["alt0_m"]
