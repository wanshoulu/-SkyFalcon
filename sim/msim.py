"""多源传感器模型（M2）：雷达点迹 / 声学粗定位 / RF 频谱触发 + 外参变换。

设计文档：docs/02-tech-design/msim.md（参数表）、fusion.md §9（外参）、
contracts-v1 §3a（meas_type / frame / meas_cov / triggers）。

纯模型（无 MQTT / 无 IO），seed 固定可复现；发布节点见 edge/msim_node.py。
真值输入 = prerender 的 {stem}_truth.npy（N, max_targets, 3: [x, y, present]）。
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np

from sim.render import iso_utc

# ---- 外参（site → local；与 cloud/fusion engine 注册表同公式互逆，契约测试断言往返恒等）

SENSOR_EXTRINSICS: dict[str, dict[str, float]] = {
    "radar-01": {"dx": 60.0, "dy": -40.0, "rot_deg": 8.0},
    "acoustic-01": {"dx": -120.0, "dy": 90.0, "rot_deg": -12.0},
}

FRAME_CENTER = (960.0, 540.0)  # 变换原点 = 画面中心（fusion.md §9）


def _rot(theta_deg: float) -> tuple[float, float, float, float]:
    """顺时针为正（图像系 y 向下）的 2x2 旋转矩阵展平 (a11, a12, a21, a22)。"""
    a = math.radians(theta_deg)
    c, s = math.cos(a), math.sin(a)
    return (c, -s, s, c)


def site_to_local(p: tuple[float, float], ext: dict[str, float],
                  center: tuple[float, float] = FRAME_CENTER) -> tuple[float, float]:
    """site → local：p_l = R(θ)·(p_s − c) + c + [dx, dy]（msim 侧施加）。"""
    c, s, _, _ = _rot(ext["rot_deg"])
    cx, cy = center
    dx, dy = p[0] - cx, p[1] - cy
    return (c * dx - s * dy + cx + ext["dx"], s * dx + c * dy + cy + ext["dy"])


def local_to_site(p: tuple[float, float], ext: dict[str, float],
                  center: tuple[float, float] = FRAME_CENTER) -> tuple[float, float]:
    """local → site：p_s = R(−θ)·(p_l − c − [dx, dy]) + c（fusion 侧施加）。"""
    c, s, _, _ = _rot(-ext["rot_deg"])
    cx, cy = center
    dx, dy = p[0] - cx - ext["dx"], p[1] - cy - ext["dy"]
    return (c * dx - s * dy + cx, s * dx + c * dy + cy)


# ---- 传感器参数（msim.md §2 表的代码化） -----------------------------------

@dataclass(frozen=True)
class RadarParams:
    sensor_id: str = "radar-01"
    rate_hz: float = 5.0
    sigma_px: float = 8.0
    pd: float = 0.90
    clutter_per_s: float = 0.5
    conf_range: tuple[float, float] = (0.80, 0.95)
    clutter_conf_range: tuple[float, float] = (0.50, 0.70)
    meas_cov: tuple[float, float] = (64.0, 64.0)
    seed: int = 101


@dataclass(frozen=True)
class AcousticParams:
    sensor_id: str = "acoustic-01"
    rate_hz: float = 5.0
    sigma_px: float = 45.0
    pd: float = 0.80
    lag_s: float = 0.20          # 量测时戳滞后（阵列响应时延）
    conf_range: tuple[float, float] = (0.60, 0.80)
    meas_cov: tuple[float, float] = (2025.0, 2025.0)
    seed: int = 202


@dataclass(frozen=True)
class RFParams:
    sensor_id: str = "rf-01"
    rate_hz: float = 1.0
    p_trigger: float = 0.95
    freq_mhz_range: tuple[float, float] = (2402.0, 2483.0)
    power_dbm_range: tuple[float, float] = (15.0, 25.0)
    band: str = "ism-2g4"
    seed: int = 303


RADAR_DEFAULT = RadarParams()
ACOUSTIC_DEFAULT = AcousticParams()
RF_DEFAULT = RFParams()


def _truth_pos_at(truth: np.ndarray, fps: int, t: float) -> tuple[float, float] | None:
    """最近帧真值位置（25fps 量化误差 <1px，可忽略）；目标不在场返回 None。"""
    fi = int(round(t * fps))
    if fi < 0 or fi >= truth.shape[0]:
        return None
    for row in truth[fi]:
        if row[2] > 0.5:
            return (float(row[0]), float(row[1]))
    return None


def _footprint(x: float, y: float, w: float) -> list[float]:
    """点迹 bbox = 以量测点为中心的 2σ 方框（可视化用，契约 §3a）。"""
    return [x - w / 2.0, y - w / 2.0, w, w]


def radar_stream(truth: np.ndarray, fps: int, epoch_start_s: float,
                 params: RadarParams = RADAR_DEFAULT,
                 width: int = 1920, height: int = 1080) -> Iterator[dict]:
    """雷达点迹流（本地系 + meas_cov + raw）。每元素 = data 级 payload dict。"""
    rng = np.random.default_rng(params.seed)
    ext = SENSOR_EXTRINSICS[params.sensor_id]
    duration = truth.shape[0] / fps
    k = 0
    plot_no = 0
    cov = [params.meas_cov[0], params.meas_cov[1]]
    while True:
        t = k / params.rate_hz
        if t >= duration:
            break
        dets: list[dict] = []
        pos = _truth_pos_at(truth, fps, t)
        if pos is not None and rng.random() < params.pd:
            plot_no += 1
            zx = pos[0] + float(rng.normal(0.0, params.sigma_px))
            zy = pos[1] + float(rng.normal(0.0, params.sigma_px))
            lx, ly = site_to_local((zx, zy), ext)
            dets.append({
                "track_id": f"R{plot_no}",
                "bbox": _footprint(lx, ly, 2.0 * params.sigma_px),
                "cls": "uav",
                "conf": float(rng.uniform(*params.conf_range)),
                "tracker_status": "raw",
                "meas_cov": cov,
            })
        for _ in range(int(rng.poisson(params.clutter_per_s / params.rate_hz))):
            plot_no += 1
            cx, cy = rng.uniform(0, width), rng.uniform(0, height)
            dets.append({
                "track_id": f"R{plot_no}",
                "bbox": _footprint(float(cx), float(cy), 2.0 * params.sigma_px),
                "cls": "uav",
                "conf": float(rng.uniform(*params.clutter_conf_range)),
                "tracker_status": "raw",
                "meas_cov": cov,
            })
        k += 1
        yield {
            "sensor_id": params.sensor_id,
            "frame_id": k,
            "frame_ts": iso_utc(epoch_start_s + t),
            "detections": dets,
            "meas_type": "point",
            "frame": "local",
        }


def acoustic_stream(truth: np.ndarray, fps: int, epoch_start_s: float,
                    params: AcousticParams = ACOUSTIC_DEFAULT) -> Iterator[dict]:
    """声学粗定位流（本地系、大 cov、时戳滞后 lag_s）。"""
    rng = np.random.default_rng(params.seed)
    ext = SENSOR_EXTRINSICS[params.sensor_id]
    duration = truth.shape[0] / fps
    k = 0
    meas_no = 0
    cov = [params.meas_cov[0], params.meas_cov[1]]
    while True:
        t = k / params.rate_hz
        if t >= duration:
            break
        dets: list[dict] = []
        # 量测对应（t − lag）时刻的目标位置：声信号滞后传播，取值与 ts 同 epoch
        pos = _truth_pos_at(truth, fps, t - params.lag_s)
        if pos is not None and t >= params.lag_s and rng.random() < params.pd:
            meas_no += 1
            zx = pos[0] + float(rng.normal(0.0, params.sigma_px))
            zy = pos[1] + float(rng.normal(0.0, params.sigma_px))
            lx, ly = site_to_local((zx, zy), ext)
            dets.append({
                "track_id": f"A{meas_no}",
                "bbox": _footprint(lx, ly, 2.0 * params.sigma_px),
                "cls": "uav",
                "conf": float(rng.uniform(*params.conf_range)),
                "tracker_status": "raw",
                "meas_cov": cov,
            })
        k += 1
        # 量测时戳滞后：消息承载（t − lag）时刻的量测（fusion.md §8.1）
        yield {
            "sensor_id": params.sensor_id,
            "frame_id": k,
            "frame_ts": iso_utc(epoch_start_s + t - params.lag_s),
            "detections": dets,
            "meas_type": "point",
            "frame": "local",
        }


def rf_stream(truth: np.ndarray, fps: int, epoch_start_s: float,
              params: RFParams = RF_DEFAULT) -> Iterator[dict]:
    """RF 频谱触发流（无位置量测，detections 恒空）。"""
    rng = np.random.default_rng(params.seed)
    duration = truth.shape[0] / fps
    k = 0
    while True:
        t = k / params.rate_hz
        if t >= duration:
            break
        triggers: list[dict] = []
        pos = _truth_pos_at(truth, fps, t)
        if pos is not None and rng.random() < params.p_trigger:
            triggers.append({
                "freq_mhz": float(rng.uniform(*params.freq_mhz_range)),
                "power_dbm": float(rng.uniform(*params.power_dbm_range)),
                "band": params.band,
            })
        k += 1
        yield {
            "sensor_id": params.sensor_id,
            "frame_id": k,
            "frame_ts": iso_utc(epoch_start_s + t),
            "detections": [],
            "triggers": triggers,
        }


__all__ = [
    "SENSOR_EXTRINSICS", "FRAME_CENTER", "site_to_local", "local_to_site",
    "RadarParams", "AcousticParams", "RFParams",
    "RADAR_DEFAULT", "ACOUSTIC_DEFAULT", "RF_DEFAULT",
    "radar_stream", "acoustic_stream", "rf_stream",
]
