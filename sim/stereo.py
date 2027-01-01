"""EO 站组仿真（M4 R2→R3）：3D 目标 + N 站像素观测。

设计：docs/00-research/3d-localization-survey.md 路线 C/D + 契约 v1.5 §4c。
- 相机模型：针孔、水平朝向（无 roll/pitch），焦距 f_px=960（FOV≈90°）；
- 站网：eo-a（西 150m）↔ eo-b（东 150m）相向对看 + eo-c（北 200m，
  高 25m）朝南——三角几何正交视线（多站 bearing 观测性，survey §2）；
- 目标：ENU 3D 匀速 + 正弦机动（e/n/u 三轴），穿行站网中心；
- 产物：N 站 detect 流（meas_type=point、frame=local——各站自己的相机
  像素系）+ truth3d（N×4 [e, n, u, present]，25fps）；
- StereoParams.sites 选择参与站（默认双站 = R2 基线场景，数值不动）。

外参真相（STEREO_RIG）与 cloud/fusion/stereo.py 同值——两侧独立副本、
契约测试断言投影往返恒等（同 SENSOR_EXTRINSICS 模式，防数值漂移）。
纯模型（无 MQTT / 无 IO）；发布节点见 edge/stereo_node.py。
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np

from sim.render import iso_utc

# ---- EO 站组外参（world ENU；与 cloud/fusion/stereo.py STEREO_RIG 同值） ----

STEREO_RIG: dict[str, dict] = {
    "eo-a": {"pos": (-150.0, 0.0, 30.0), "yaw_deg": 0.0,
             "f_px": 960.0, "center_px": (960.0, 540.0)},
    "eo-b": {"pos": (150.0, 0.0, 30.0), "yaw_deg": 180.0,
             "f_px": 960.0, "center_px": (960.0, 540.0)},
    "eo-c": {"pos": (0.0, 200.0, 25.0), "yaw_deg": 270.0,
             "f_px": 960.0, "center_px": (960.0, 540.0)},
}

IMAGE_SIZE = (1920, 1080)   # 每站相机分辨率（与 site 画面同规格）


def _cam_axes(yaw_deg: float) -> tuple[tuple[float, float, float], ...]:
    """相机三轴（世界系）：x 右、y 下、z 前（水平朝向 yaw，自 +E 顺时针）。"""
    a = math.radians(yaw_deg)
    d = (math.cos(a), math.sin(a), 0.0)          # z 前
    y = (0.0, 0.0, -1.0)                          # y 下（世界 z 上）
    x = (y[1] * d[2] - y[2] * d[1],
         y[2] * d[0] - y[0] * d[2],
         y[0] * d[1] - y[1] * d[0])               # x = y × z（右手系）
    return x, y, d


def project(cam_id: str, p_world: tuple[float, float, float],
            rig: dict[str, dict] | None = None) -> tuple[float, float] | None:
    """世界点 → 相机像素 (u, v)。目标在相机后方（z_c ≤ 0）返回 None。"""
    r = (rig or STEREO_RIG)[cam_id]
    x_ax, y_ax, z_ax = _cam_axes(r["yaw_deg"])
    ox, oy, oz = r["pos"]
    cx, cy = r["center_px"]
    f = r["f_px"]
    dx, dy, dz = p_world[0] - ox, p_world[1] - oy, p_world[2] - oz
    z_c = dx * z_ax[0] + dy * z_ax[1] + dz * z_ax[2]
    if z_c <= 0.0:
        return None
    x_c = dx * x_ax[0] + dy * x_ax[1] + dz * x_ax[2]
    y_c = dx * y_ax[0] + dy * y_ax[1] + dz * y_ax[2]
    return (cx + f * x_c / z_c, cy + f * y_c / z_c)


# ---- 3D 目标（匀速 + 正弦机动） ----------------------------------------------

@dataclass(frozen=True)
class StereoParams:
    duration_s: float = 30.0
    fps: int = 25              # truth3d 采样率
    rate_hz: float = 10.0      # 每站观测率
    sigma_px: float = 3.0      # 像素噪声（1σ）
    pd: float = 1.0            # 检测概率（R2 隔离检测噪声以外的因素）
    seed: int = 77
    sites: tuple[str, ...] = ("eo-a", "eo-b")   # 参与站（R3 三站组网
                               # 传 eo-a/eo-b/eo-c；默认 = R2 基线）
    # 目标运动（ENU，米）：e 匀速穿越，n/u 正弦机动
    e0: float = -60.0
    ve: float = 4.0            # m/s（穿行方向）
    n_amp: float = 30.0        # 南北机动幅度
    n_period_s: float = 20.0
    u0: float = 55.0
    u_amp: float = 15.0        # 垂直机动幅度
    u_period_s: float = 30.0


STEREO_DEFAULT = StereoParams()


def target_pos_at(t: float, params: StereoParams = STEREO_DEFAULT
                  ) -> tuple[float, float, float]:
    """t 时刻目标 ENU 位置（真值）。"""
    e = params.e0 + params.ve * t
    n = params.n_amp * math.sin(2 * math.pi * t / params.n_period_s)
    u = params.u0 + params.u_amp * math.sin(2 * math.pi * t / params.u_period_s)
    return (e, n, u)


def truth3d(params: StereoParams = STEREO_DEFAULT) -> np.ndarray:
    """整场景 3D 真值（N×4 [e, n, u, present]，25fps）。"""
    n = int(params.duration_s * params.fps)
    out = np.zeros((n, 4), dtype=np.float32)
    for fi in range(n):
        e, nn, u = target_pos_at(fi / params.fps, params)
        out[fi] = (e, nn, u, 1.0)
    return out


# ---- 双站观测流 --------------------------------------------------------------

def _truth3d_at(t: np.ndarray, fps: int, t_s: float
                ) -> tuple[float, float, float] | None:
    """最近帧 3D 真值（25fps 量化误差 < 0.2m @ 4m/s，可忽略）。"""
    fi = int(round(t_s * fps))
    if fi < 0 or fi >= t.shape[0] or t[fi, 3] < 0.5:
        return None
    return (float(t[fi, 0]), float(t[fi, 1]), float(t[fi, 2]))


def stereo_stream(truth: np.ndarray, fps: int, epoch_start_s: float,
                  cam_id: str, params: StereoParams = STEREO_DEFAULT,
                  ) -> Iterator[dict]:
    """单站观测流：3D 真值 → 投影 + 噪声 → detect payload dict。

    输出与 sim.msim 雷达/声学流同构（meas_type=point、frame=local：
    本站相机像素系；契约 v1.5 §4c——local 语义=传感器本地系）。
    """
    rng = np.random.default_rng(params.seed + list(STEREO_RIG).index(cam_id))
    # 站噪声序列由注册表序唯一决定（eo-a/+0、eo-b/+1——R2 数值不变）
    duration = truth.shape[0] / fps
    k = 0
    meas_no = 0
    w_foot = 2.0 * params.sigma_px
    cov = [params.sigma_px ** 2, params.sigma_px ** 2]
    while True:
        t = k / params.rate_hz
        if t >= duration:
            break
        dets: list[dict] = []
        pos = _truth3d_at(truth, fps, t)
        if pos is not None and rng.random() < params.pd:
            uv = project(cam_id, pos)
            if uv is not None:
                u = uv[0] + float(rng.normal(0.0, params.sigma_px))
                v = uv[1] + float(rng.normal(0.0, params.sigma_px))
                meas_no += 1
                dets.append({
                    "track_id": f"S{meas_no}",
                    "bbox": [u - w_foot / 2.0, v - w_foot / 2.0, w_foot, w_foot],
                    "cls": "uav",
                    "conf": 0.9,
                    "tracker_status": "raw",
                    "meas_cov": cov,
                })
        k += 1
        yield {
            "sensor_id": cam_id,
            "frame_id": k,
            "frame_ts": iso_utc(epoch_start_s + t),
            "detections": dets,
            "meas_type": "point",
            "frame": "local",
        }


__all__ = ["STEREO_RIG", "IMAGE_SIZE", "StereoParams", "STEREO_DEFAULT",
           "project", "target_pos_at", "truth3d", "stereo_stream",
           "_cam_axes"]
