"""双站三角化 + 3D EKF（M4 R2，契约 v1.5 §4c）。

数据流：eo-a/eo-b 的 detect（meas_type=point，frame=local=本站相机
像素系）→ 站际配对（±PAIR_WINDOW_S）→ 视线最近点三角化 → 3D 匀速
EKF → track 消息 pos_3d（+ state 水平投影 / geo，供威胁评估与大屏
复用像素口径）。

外参 STEREO_RIG 与 sim/stereo.py 同值——两侧独立副本，契约测试断言
投影互逆（同 SENSOR_EXTRINSICS 模式，防数值漂移）。纯模型（无
MQTT/IO）；消息路由见 cloud/main.py，发布节点见 edge/stereo_node.py。

M4 R2 范围：单目标场景（每帧每站 ≤1 点迹）；多目标需站间点迹关联
扩展，不在本里程碑。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np

from cloud.fusion.geo import SITE_CALIB, enu_to_geo

STEREO_RIG: dict[str, dict] = {
    "eo-a": {"pos": (-150.0, 0.0, 30.0), "yaw_deg": 0.0,
             "f_px": 960.0, "center_px": (960.0, 540.0)},
    "eo-b": {"pos": (150.0, 0.0, 30.0), "yaw_deg": 180.0,
             "f_px": 960.0, "center_px": (960.0, 540.0)},
}

CAMS = ("eo-a", "eo-b")

PAIR_WINDOW_S = 0.1      # 站际配对窗（契约 §4c）
GATE_M = 15.0            # 三角化点 ↔ 航迹预测 关联门（米）
CONFIRM_HITS = 2         # ≥2 次配对更新后发布（双站量测信息量大于单源）
DELETE_AFTER_S = 2.0     # 无更新消亡（同 2D 引擎量级）
Q_PER_S = 9.0            # 过程噪声 q=σ_a²（σ_a=3 m/s²，覆盖正弦机动峰值）
SIGMA_PX_DEFAULT = 3.0   # meas_cov 缺省像素噪声（同 sim 默认）
VEL_INIT_SIGMA = 5.0     # 初始速度 σ（m/s）
_FD_H_PX = 0.5           # 协方差数值雅可比中心差分步长（像素）


def _cam_axes(yaw_deg: float) -> tuple[tuple[float, float, float], ...]:
    """相机三轴（世界系）：x 右、y 下、z 前（水平朝向 yaw，自 +E 顺时针）。"""
    a = math.radians(yaw_deg)
    d = (math.cos(a), math.sin(a), 0.0)          # z 前
    y = (0.0, 0.0, -1.0)                          # y 下（世界 z 上）
    x = (y[1] * d[2] - y[2] * d[1],
         y[2] * d[0] - y[0] * d[2],
         y[0] * d[1] - y[1] * d[0])               # x = y × z（右手系）
    return x, y, d


def ray_dir(cam_id: str, u: float, v: float,
            rig: dict[str, dict] | None = None) -> tuple[float, float, float]:
    """像素 (u, v) → 相机视线方向（世界系单位向量）。sim.stereo.project 的逆。"""
    r = (rig or STEREO_RIG)[cam_id]
    x_ax, y_ax, z_ax = _cam_axes(r["yaw_deg"])
    f = r["f_px"]
    cx, cy = r["center_px"]
    dx, dy, dz = (u - cx) / f, (v - cy) / f, 1.0
    d = (dx * x_ax[0] + dy * y_ax[0] + dz * z_ax[0],
         dx * x_ax[1] + dy * y_ax[1] + dz * z_ax[1],
         dx * x_ax[2] + dy * y_ax[2] + dz * z_ax[2])
    n = math.sqrt(d[0] ** 2 + d[1] ** 2 + d[2] ** 2)
    return (d[0] / n, d[1] / n, d[2] / n)


def _closest(pa: tuple[float, float], pb: tuple[float, float],
             cam_a: str, cam_b: str,
             rig: dict[str, dict] | None) -> tuple[tuple[float, ...], float] | None:
    """两像素观测 → 视线最近点对（中点, 残差米）。任一视线指向相机后方
    （参数 ≤ 0）或视线近平行 → None（无效配对）。"""
    ra, rb = (rig or STEREO_RIG)[cam_a], (rig or STEREO_RIG)[cam_b]
    da = ray_dir(cam_a, pa[0], pa[1], rig)
    db = ray_dir(cam_b, pb[0], pb[1], rig)
    oa, ob = ra["pos"], rb["pos"]
    w0 = (oa[0] - ob[0], oa[1] - ob[1], oa[2] - ob[2])
    a_ = da[0] ** 2 + da[1] ** 2 + da[2] ** 2
    b_ = da[0] * db[0] + da[1] * db[1] + da[2] * db[2]
    c_ = db[0] ** 2 + db[1] ** 2 + db[2] ** 2
    d_ = da[0] * w0[0] + da[1] * w0[1] + da[2] * w0[2]
    e_ = db[0] * w0[0] + db[1] * w0[1] + db[2] * w0[2]
    denom = a_ * c_ - b_ * b_
    if abs(denom) < 1e-12:
        return None
    s = (b_ * e_ - c_ * d_) / denom
    t = (a_ * e_ - b_ * d_) / denom
    if s <= 0.0 or t <= 0.0:
        return None
    qa = (oa[0] + s * da[0], oa[1] + s * da[1], oa[2] + s * da[2])
    qb = (ob[0] + t * db[0], ob[1] + t * db[1], ob[2] + t * db[2])
    mid = ((qa[0] + qb[0]) / 2.0, (qa[1] + qb[1]) / 2.0, (qa[2] + qb[2]) / 2.0)
    return mid, math.dist(qa, qb)


def triangulate(cam_a: str, pix_a: tuple[float, float],
                cam_b: str, pix_b: tuple[float, float],
                sigma_px: tuple[float, float, float, float] = (3.0, 3.0, 3.0, 3.0),
                rig: dict[str, dict] | None = None,
                ) -> tuple[tuple[float, float, float], float, np.ndarray] | None:
    """双站视线三角化 → (中点 ENU, 残差米, 3×3 量测协方差)。

    协方差：中点对 4 像素输入的中心差分数值雅可比 J，
    R = J·diag(σ²)·Jᵀ（各站 u/v 独立同 σ，v1.1 §3a meas_cov 口径）。
    """
    base = _closest(pix_a, pix_b, cam_a, cam_b, rig)
    if base is None:
        return None
    mid, res = base
    j = np.zeros((3, 4))
    for k in range(4):
        up = [0.0] * 4
        dn = [0.0] * 4
        up[k] = _FD_H_PX
        dn[k] = -_FD_H_PX
        m_up = _closest((pix_a[0] + up[0], pix_a[1] + up[1]),
                        (pix_b[0] + up[2], pix_b[1] + up[3]),
                        cam_a, cam_b, rig)
        m_dn = _closest((pix_a[0] + dn[0], pix_a[1] + dn[1]),
                        (pix_b[0] + dn[2], pix_b[1] + dn[3]),
                        cam_a, cam_b, rig)
        if m_up is None or m_dn is None:
            return None  # 雅可比奇异区（视线近平行/后方）
        for i in range(3):
            j[i, k] = (m_up[0][i] - m_dn[0][i]) / (2.0 * _FD_H_PX)
    cov = j @ np.diag([s * s for s in sigma_px]) @ j.T
    return (mid[0], mid[1], mid[2]), res, cov


class _Kalman3D:
    """3D 匀速 EKF：state = [e, ve, n, vn, u, vu]（米 / 米每秒）。"""

    def __init__(self, pos: np.ndarray, pos_sigma: np.ndarray) -> None:
        self.x = np.array([pos[0], 0.0, pos[1], 0.0, pos[2], 0.0], dtype=float)
        self.P = np.zeros((6, 6))
        for i, s in enumerate(pos_sigma):
            self.P[2 * i, 2 * i] = s * s
            self.P[2 * i + 1, 2 * i + 1] = VEL_INIT_SIGMA ** 2

    def predict(self, dt: float) -> None:
        if dt <= 0.0:
            return
        f_mat = np.eye(6)
        for i in range(3):
            f_mat[2 * i, 2 * i + 1] = dt
        qb = Q_PER_S * np.array([[dt ** 4 / 4.0, dt ** 3 / 2.0],
                                 [dt ** 3 / 2.0, dt ** 2]])
        q_mat = np.zeros((6, 6))
        for i in range(3):
            q_mat[2 * i:2 * i + 2, 2 * i:2 * i + 2] = qb
        self.x = f_mat @ self.x
        self.P = f_mat @ self.P @ f_mat.T + q_mat

    def update(self, z: np.ndarray, r_mat: np.ndarray) -> None:
        h_mat = np.zeros((3, 6))
        h_mat[0, 0] = h_mat[1, 2] = h_mat[2, 4] = 1.0
        y = z - h_mat @ self.x
        s_mat = h_mat @ self.P @ h_mat.T + r_mat
        k_mat = self.P @ h_mat.T @ np.linalg.inv(s_mat)
        self.x = self.x + k_mat @ y
        ikh = np.eye(6) - k_mat @ h_mat
        self.P = ikh @ self.P @ ikh.T + k_mat @ r_mat @ k_mat.T  # Joseph 保对称


@dataclass
class StereoTrack:
    """双站 3D 航迹。x/y/vx/vy/hits/quality 属性与 FusedTrack 同构
    （ENU 水平投影到 site 像素平面），威胁评估器可无差别消费。"""

    track_id: str
    kalman: _Kalman3D
    hits: int = 0
    sensor_ids: set[str] = field(default_factory=set)
    t: float = 0.0               # 滤波器时间基（epoch 秒，predict 链推进）
    last_meas_t: float = 0.0     # 最近量测时刻（payload last_update 口径）
    residual_m: float = 0.0
    _init_pos: tuple[float, float, float] | None = None
    _init_t: float = 0.0

    # ── ENU 状态（滤波器真身）────────────────────────────
    @property
    def e(self) -> float:
        return float(self.kalman.x[0])

    @property
    def n(self) -> float:
        return float(self.kalman.x[2])

    @property
    def u(self) -> float:
        return float(self.kalman.x[4])

    @property
    def ve(self) -> float:
        return float(self.kalman.x[1])

    @property
    def vn(self) -> float:
        return float(self.kalman.x[3])

    @property
    def vu(self) -> float:
        return float(self.kalman.x[5])

    # ── site 像素平面投影（geo.py 标定逆变换）───────────
    @property
    def x(self) -> float:
        c = SITE_CALIB
        return c["center_px"][0] + self.e / c["m_per_px"]

    @property
    def y(self) -> float:
        c = SITE_CALIB
        return c["center_px"][1] - self.n / c["m_per_px"]

    @property
    def vx(self) -> float:
        return self.ve / SITE_CALIB["m_per_px"]

    @property
    def vy(self) -> float:
        return -self.vn / SITE_CALIB["m_per_px"]

    @property
    def quality(self) -> float:
        return min(1.0, self.hits / 10.0)


class StereoFusion:
    """双站 detect → 配对三角化 → 3D EKF（契约 v1.5 §4c）。

    与 FusionEngine 并行消费 detect 流（cloud/main.py 按消息 source
    路由：eo-a/eo-b 进本引擎，其余进 2D 引擎）。时间轴与 OOSM 约定
    同 engine.py：数据集时间轴（frame_ts 优先），逐传感器乱序丢弃。
    """

    def __init__(self) -> None:
        self._tracks: list[StereoTrack] = []
        self._seq = 0
        self._pending: dict[str, tuple[float, float, float, float] | None] = {
            c: None for c in CAMS}
        self._last_ts: dict[str, float] = {}

    def reset_time(self) -> None:
        """回放会话回跳：航迹/配对缓存清零（同 engine.reset_time 语义）。"""
        self._tracks.clear()
        self._pending = {c: None for c in CAMS}
        self._last_ts.clear()

    def feed_detect(self, msg: dict) -> list[StereoTrack]:
        """输入一条 eo-a/eo-b detect → 输出当前确认航迹（active 口径）。"""
        sensor = msg.get("source", "")
        if sensor not in STEREO_RIG:
            return self.active_tracks()
        data = msg["data"]
        ts_raw = data.get("frame_ts") or msg["ts"]
        t = _ts_to_epoch(ts_raw)
        prev = self._last_ts.get(sensor)
        if prev is not None and t < prev:
            return self.active_tracks()  # 逐传感器 OOSM（同 engine §8.1）
        self._last_ts[sensor] = t
        for det in data.get("detections", []):
            if data.get("meas_type", "bbox") != "point":
                continue  # 双站流约定 point（契约 §4c）
            u = det["bbox"][0] + det["bbox"][2] / 2.0
            v = det["bbox"][1] + det["bbox"][3] / 2.0
            mc = det.get("meas_cov")
            sig = math.sqrt(mc[0]) if mc else SIGMA_PX_DEFAULT
            # R2 单目标：同帧多检测取最后一个（站间点迹无从对应）
            self._pending[sensor] = (t, u, v, sig)
        self._try_pair(t)
        return self.active_tracks()

    def _try_pair(self, t_now: float) -> None:
        pa, pb = self._pending["eo-a"], self._pending["eo-b"]
        if pa is None or pb is None:
            return
        if abs(pa[0] - pb[0]) > PAIR_WINDOW_S:
            # 窗外：丢较老一侧，等新量测对齐（pending 单槽语义）
            if pa[0] < pb[0]:
                self._pending["eo-a"] = None
            else:
                self._pending["eo-b"] = None
            return
        sigma = (pa[3], pa[3], pb[3], pb[3])
        res = triangulate("eo-a", (pa[1], pa[2]), "eo-b", (pb[1], pb[2]), sigma)
        self._pending["eo-a"] = None
        self._pending["eo-b"] = None
        if res is None:
            return
        mid, residual, cov = res
        self._update(mid, cov, residual, (pa[0] + pb[0]) / 2.0, t_now)

    def _update(self, mid: tuple[float, float, float], cov: np.ndarray,
                residual: float, t_pair: float, t_now: float) -> None:
        # 消亡：miss 超 delete_after_s（同 2D 引擎 coast-delete）
        self._tracks = [tr for tr in self._tracks
                        if t_now - tr.last_meas_t <= DELETE_AFTER_S]
        for tr in self._tracks:
            tr.kalman.predict(t_pair - tr.t)
            tr.t = t_pair
        best: StereoTrack | None = None
        best_d = GATE_M
        for tr in self._tracks:
            d = math.dist((tr.e, tr.n, tr.u), mid)
            if d < best_d:
                best, best_d = tr, d
        if best is None:
            self._seq += 1
            pos_sig = np.array([math.sqrt(max(cov[i, i], 0.01))
                                for i in range(3)])
            tr = StereoTrack(track_id=f"D{self._seq}",
                             kalman=_Kalman3D(np.array(mid), pos_sig),
                             hits=0, t=t_pair, last_meas_t=t_pair,
                             _init_pos=mid, _init_t=t_pair)
            self._tracks.append(tr)
        else:
            tr = best
            # 第二次量测：两点评差测速播种（同 2D 引擎 seed_velocity 语义）
            if tr.hits == 1 and t_pair - tr._init_t > 0.05:
                dt0 = t_pair - tr._init_t
                tr.kalman.x[1] = (mid[0] - tr._init_pos[0]) / dt0
                tr.kalman.x[3] = (mid[1] - tr._init_pos[1]) / dt0
                tr.kalman.x[5] = (mid[2] - tr._init_pos[2]) / dt0
            tr.kalman.update(np.array(mid), cov)
        tr.hits += 1
        tr.sensor_ids.update(CAMS)
        tr.last_meas_t = t_pair
        tr.residual_m = residual

    def active_tracks(self) -> list[StereoTrack]:
        """确认航迹（hits ≥ CONFIRM_HITS；发布聚合用）。"""
        return [tr for tr in self._tracks if tr.hits >= CONFIRM_HITS]


def _ts_to_epoch(ts: str) -> float:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


def _iso(t: float) -> str:
    """epoch 秒 → 契约 §2 UTC ISO-8601（Z，毫秒）。"""
    dt = datetime.fromtimestamp(t, tz=UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def track_payload(tr: StereoTrack) -> dict[str, Any]:
    """StereoTrack → 契约 §4 data（§4c pos_3d + §4a geo + state 水平投影）。"""
    mpp = SITE_CALIB["m_per_px"]
    p_mat = tr.kalman.P
    sig = [math.sqrt(p_mat[0, 0]), math.sqrt(p_mat[2, 2]), math.sqrt(p_mat[4, 4])]
    return {
        "track_id": tr.track_id,
        "state": {"x": round(tr.x, 3), "y": round(tr.y, 3),
                  "vx": round(tr.vx, 3), "vy": round(tr.vy, 3)},
        "covariance_diag": [
            round(p_mat[0, 0] / mpp ** 2, 3), round(p_mat[1, 1] / mpp ** 2, 3),
            round(p_mat[2, 2] / mpp ** 2, 3), round(p_mat[3, 3] / mpp ** 2, 3)],
        "last_update": _iso(tr.last_meas_t),
        "sensor_ids": sorted(tr.sensor_ids),
        "quality": round(tr.quality, 3),
        "geo": enu_to_geo(tr.e, tr.n, tr.u),
        "pos_3d": {"e": round(tr.e, 2), "n": round(tr.n, 2), "u": round(tr.u, 2),
                   "sigma": [round(s, 2) for s in sig], "method": "stereo"},
    }


__all__ = ["STEREO_RIG", "CAMS", "StereoTrack", "StereoFusion",
           "track_payload", "ray_dir", "triangulate"]
