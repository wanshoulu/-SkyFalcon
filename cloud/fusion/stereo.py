"""双站/多站三角化 + 3D EKF（M4 R2→R3，契约 v1.5 §4c）。

数据流：EO 站组（eo-a/eo-b/eo-c）的 detect（meas_type=point，
frame=local=本站相机像素系）→ 站际配对（±PAIR_WINDOW_S）→
视线三角化 → 3D 匀速 EKF → track 消息 pos_3d（+ state 水平投影
/ geo，供威胁评估与大屏复用像素口径）。

外参 STEREO_RIG 与 sim/stereo.py 同值——两侧独立副本，契约测试断言
投影互逆（同 SENSOR_EXTRINSICS 模式，防数值漂移）。纯模型（无
MQTT/IO）；消息路由见 cloud/main.py，发布节点见 edge/stereo_node.py。

M4 R3 多站组网（业界对齐 survey 路线 D：多站 bearing 三角化）：
- ≥3 站时超定 LS（各站视线垂距平方和最小），离群站剔除（粗差外参/
  误配对防御）；恰 2 站走 R2 最近点法（数值路径不变，基线可比）；
- 数据驱动降级：某站离线（pending 槽恒空）自然回落双站，无需配置；
- 时间同步假设：站点 NTP 级同步（偏差 ≤10ms << 0.1s 配对窗；PTP
  更优）。多站累计延迟不可忽略是调研共识（Delay-Aware arXiv
  2607.05957），契约 frame_ts（数据集时间轴）即补偿数据基础。

R2 单目标范围仍保留（每帧每站 ≤1 点迹）；多目标需站间点迹关联
扩展，不在本里程碑。
"""

from __future__ import annotations

import math
from collections import deque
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
    # R3 第三站：正北 200m、高 25m、朝南——与 a/b 基线正交，补深度
    # 分辨（bearing-only 多站的观测性根因，survey §2）
    "eo-c": {"pos": (0.0, 200.0, 25.0), "yaw_deg": 270.0,
             "f_px": 960.0, "center_px": (960.0, 540.0)},
}

# 注册表全站（路由/缺省配置用；单站子集见 StereoFusion(sites=...)）
CAMS = ("eo-a", "eo-b", "eo-c")

PAIR_WINDOW_S = 0.1      # 站际配对窗（契约 §4c；>> NTP 同步偏差 10ms）
_TOL_S = 1e-3             # 时间比较容差（契约时间戳毫秒精度；epoch 量级
                         # 浮点差在窗边界抖动 ~1e-4，需容差稳判）
GATE_M = 15.0            # 三角化点 ↔ 航迹预测 关联门（米）
CONFIRM_HITS = 2         # ≥2 次配对更新后发布（双站量测信息量大于单源）
DELETE_AFTER_S = 2.0     # 无更新消亡（同 2D 引擎量级）
Q_PER_S = 9.0            # 过程噪声 q=σ_a²（σ_a=3 m/s²，覆盖正弦机动峰值）
SIGMA_PX_DEFAULT = 3.0   # meas_cov 缺省像素噪声（同 sim 默认）
VEL_INIT_SIGMA = 5.0     # 初始速度 σ（m/s）
_FD_H_PX = 0.5           # 协方差数值雅可比中心差分步长（像素）
OUTLIER_ABS_M = 8.0      # 离群站剔除绝对门（σ_px=3 在 ~200m 站距的
                         # 正常垂距 <3m；粗差/坏外参 >8m 量级）
OUTLIER_REL = 4.0        # 离群站剔除相对门（4×中位垂距，随距离自适应）
# 站健康度监测（业界 sensor-health 监控惯例）：滑窗统计被剔频率，系统
# 性坏站（外参偏置/长期误配对）→ 隔离 _QUAR_S 后自动放回试用（数据
# 驱动闭环；偶发粗差/漏检占比低，不触发）
_REJ_WIN = 24           # 统计滑窗（组数）
_REJ_MIN = 16           # 最小样本（防早期误判）
_REJ_FRAC = 0.5         # 隔离阈值（被剔频率 > 50%）
_QUAR_S = 30.0          # 隔离时长（典型空域巡逻周期；期满重试用）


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


def _ray_dist(p, cam_id: str, u: float, v: float,
              rig: dict[str, dict] | None) -> float:
    """3D 点 → 该站视线垂距（米）。"""
    d = ray_dir(cam_id, u, v, rig)
    c = (rig or STEREO_RIG)[cam_id]["pos"]
    w = (p[0] - c[0], p[1] - c[1], p[2] - c[2])
    dot = w[0] * d[0] + w[1] * d[1] + w[2] * d[2]
    rem = (w[0] - dot * d[0], w[1] - dot * d[1], w[2] - dot * d[2])
    return math.sqrt(rem[0] ** 2 + rem[1] ** 2 + rem[2] ** 2)


def _ls_point(obs: list[tuple[str, float, float]],
              rig: dict[str, dict] | None
              ) -> tuple[np.ndarray, list[float]] | None:
    """N≥2 站视线 LS 三角化（超定）：min Σ‖M_i(p−c_i)‖²。

    每站视线投影矩阵 M_i = I − d_i d_iᵀ（对称幂等，秩 2）→ 正规方程
    (ΣM_i)·p = ΣM_i·c_i。几何退化（视线共面平行，|det| 小）→ None。
    返回 (LS 点, 各站垂距米)。
    """
    a_mat = np.zeros((3, 3))
    b_vec = np.zeros(3)
    for sid, u, v in obs:
        d = ray_dir(sid, u, v, rig)
        m = np.eye(3) - np.outer(d, d)
        c = np.asarray((rig or STEREO_RIG)[sid]["pos"], dtype=float)
        a_mat += m
        b_vec += m @ c
    if abs(np.linalg.det(a_mat)) < 1e-9:
        return None
    p = np.linalg.solve(a_mat, b_vec)
    dists = [_ray_dist(p, sid, u, v, rig) for sid, u, v in obs]
    return p, dists


def _jac_cov(obs: list[tuple[str, float, float]], sig: list[float],
             rig: dict[str, dict] | None) -> np.ndarray | None:
    """LS 点对 2N 像素输入的中心差分数值雅可比 → 3×3 量测协方差
    （每站 u/v 两输入共用同一 σ，v1.1 §3a 口径）。"""
    n2 = 2 * len(obs)
    j = np.zeros((3, n2))
    for k in range(n2):
        up = [list(o) for o in obs]
        dn = [list(o) for o in obs]
        up[k // 2][1 + k % 2] += _FD_H_PX
        dn[k // 2][1 + k % 2] -= _FD_H_PX
        m_up = _ls_point([(o[0], o[1], o[2]) for o in up], rig)
        m_dn = _ls_point([(o[0], o[1], o[2]) for o in dn], rig)
        if m_up is None or m_dn is None:
            return None  # 雅可比奇异区（视线近平行）
        for i in range(3):
            j[i, k] = (m_up[0][i] - m_dn[0][i]) / (2.0 * _FD_H_PX)
    var = [s * s for s in sig for _ in range(2)]
    return j @ np.diag(var) @ j.T


def _ls_cand(obs: list[tuple[str, float, float]], sig: list[float],
             rig: dict[str, dict] | None,
             ) -> tuple[tuple[float, float, float], float, np.ndarray] | None:
    """obs 集 LS 解 → 候选 (ENU, 残差 RMS 米, 3×3 协方差)；退化 None。"""
    base = _ls_point(obs, rig)
    if base is None:
        return None
    p, dists = base
    cov = _jac_cov(obs, sig, rig)
    if cov is None:
        return None
    residual = math.sqrt(sum(d * d for d in dists) / len(dists))
    return (float(p[0]), float(p[1]), float(p[2])), residual, cov


def _triangulate_cands(
    obs: list[tuple[str, float, float]],
    sigma_px: list[float] | None = None,
    rig: dict[str, dict] | None = None,
) -> list[tuple[tuple[float, float, float], float, np.ndarray]]:
    """多站候选解集（航迹关联探测用；末候选 = 全组 LS = 无轨冷启种子）。

    N=2 → [LS 解]（无冗余不做剔除；_try_pair 双站组另走 R2 最近点法，
    数值路径不变）。N≥3：
    - 全站垂距一致（无剔除）→ [全组 LS 解]（最优超定解，无歧义）；
    - 剔除生效 → [锚对剔后解, 其余站对最近点解…, 全组 LS 解]。
      N=3 一坏时坏视线可与好视线几何巧合近交（成对残差层面信噪比
      不足，业界 RANSAC 需 N≥4 多数投票），锚对可能剔错好站——
      关联阶段「门内最近」取胜：好站对解 ~1m 必胜剔后错解 ~17m 与
      全组 LS（坏站偏移 ~1/N 稀释 ~6m）→ 真轨永续、假轨无种子、
      精度自然回落双站水平。
    """
    if len(obs) < 2:
        return [], set()
    sig = list(sigma_px) if sigma_px is not None else \
        [SIGMA_PX_DEFAULT] * len(obs)
    if len(obs) == 2:
        c = _ls_cand(obs, sig, rig)
        return ([c] if c is not None else []), set()
    # 站对最近点全集（锚对来源 + 关联候选）
    pairs: list[tuple[float, int, int, tuple[float, ...]]] = []
    for i in range(len(obs)):
        for k in range(i + 1, len(obs)):
            pr = _closest((obs[i][1], obs[i][2]), (obs[k][1], obs[k][2]),
                          obs[i][0], obs[k][0], rig)
            if pr is not None:
                pairs.append((pr[1], i, k, pr[0]))
    if not pairs:
        return [], set()  # 无有效站对（视线后方/近平行）——宁缺毋滥
    pairs.sort()
    # 离群剔除（RANSAC 小 N 退化）：LS 解被坏站拉偏后，好站垂距同步
    # 膨胀（min/median 门都失稳）；改用「残差最小站对最近点」为锚
    # （不受坏站污染），其余站按垂距门收容，收容集重解 LS。
    _res, i0, k0, anchor = pairs[0]
    gate = max(OUTLIER_ABS_M, OUTLIER_REL * _res)
    keep = [i for i in range(len(obs))
            if i in (i0, k0)
            or _ray_dist(anchor, obs[i][0], obs[i][1], obs[i][2], rig) <= gate]
    if len(keep) == len(obs):
        c = _ls_cand(obs, sig, rig)               # 全站一致：单 LS 候选
        return ([c] if c is not None else []), set()
    cands: list[tuple[tuple[float, float, float], float, np.ndarray]] = []
    c = _ls_cand([obs[i] for i in keep], [sig[i] for i in keep], rig)
    if c is not None:
        cands.append(c)                            # 剔后解（冷启种子）
    for _r, i, k, _m in pairs[1:]:
        c2 = triangulate(obs[i][0], (obs[i][1], obs[i][2]),
                        obs[k][0], (obs[k][1], obs[k][2]),
                        (sig[i], sig[i], sig[k], sig[k]), rig)
        if c2 is not None:
            cands.append(c2)                       # 其余站对（含好站对）
    c = _ls_cand(obs, sig, rig)
    if c is not None:
        cands.append(c)                            # 全组 LS（稀释兜底）
    dropped = {obs[i][0] for i in range(len(obs)) if i not in keep}
    return cands, dropped


def triangulate_multi(obs: list[tuple[str, float, float]],
                      sigma_px: list[float] | None = None,
                      rig: dict[str, dict] | None = None,
                      ) -> tuple[tuple[float, float, float], float, np.ndarray] | None:
    """多站视线三角化（公开 API）→ (ENU, 残差 RMS 米, 3×3 量测协方差)。

    _triangulate_cands 首候选（无剔除 = 全组 LS；剔除生效 = 锚对剔后
    解）。多候选关联语义（门内最近取胜）见 StereoFusion._update。
    """
    cands, _dropped = _triangulate_cands(obs, sigma_px, rig)
    return cands[0] if cands else None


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
        # solve 替代 inv（审查 #7；S 对称，solve 语义等价）
        k_mat = np.linalg.solve(s_mat, (self.P @ h_mat.T).T).T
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
    """多站 detect → 配对三角化 → 3D EKF（契约 v1.5 §4c，R3 泛化）。

    与 FusionEngine 并行消费 detect 流（cloud/main.py 按消息 source
    路由：EO 站组进本引擎，其余进 2D 引擎）。时间轴与 OOSM 约定
    同 engine.py：数据集时间轴（frame_ts 优先），逐传感器乱序丢弃。

    配对为数据驱动组网：±PAIR_WINDOW_S 窗内非空槽成组，≥2 站即三角
    化（恰 2 站走 R2 最近点法；≥3 站走超定 LS + 离群剔除 + 多候选
    关联——见 _triangulate_cands）。某站离线 → 槽恒空 → 自然回落
    双站，无需配置。
    """

    def __init__(self, sites: tuple[str, ...] | None = None) -> None:
        self._sites: tuple[str, ...] = sites if sites is not None else CAMS
        self._tracks: list[StereoTrack] = []
        self._seq = 0
        self._pending: dict[str, tuple[float, float, float, float] | None] = {
            c: None for c in self._sites}
        self._last_ts: dict[str, float] = {}
        self._rej: dict[str, deque[int]] = {}   # 站剔除滑窗（健康度统计）
        self._quar: dict[str, float] = {}       # 站隔离截止时刻（epoch 秒）

    def reset_time(self) -> None:
        """回放会话回跳：航迹/配对缓存清零（同 engine.reset_time 语义）。"""
        self._tracks.clear()
        self._pending = {c: None for c in self._sites}
        self._last_ts.clear()
        self._rej.clear()
        self._quar.clear()

    def feed_detect(self, msg: dict) -> list[StereoTrack]:
        """输入一条 EO 站 detect → 输出当前确认航迹（active 口径）。"""
        sensor = msg.get("source", "")
        if sensor not in self._sites:
            return self.active_tracks()
        data = msg["data"]
        ts_raw = data.get("frame_ts") or msg["ts"]
        t = _ts_to_epoch(ts_raw)
        prev = self._last_ts.get(sensor)
        if prev is not None and t < prev:
            return self.active_tracks()  # 逐传感器 OOSM（同 engine §8.1）
        self._last_ts[sensor] = t
        # 关窗配对：本消息到达即证明旧槽的收集期已过（先配后覆盖——
        # 本消息自身不参与本次配对，其窗未关）
        self._try_pair(t)
        for det in data.get("detections", []):
            if data.get("meas_type", "bbox") != "point":
                continue  # 站组流约定 point（契约 §4c）
            u = det["bbox"][0] + det["bbox"][2] / 2.0
            v = det["bbox"][1] + det["bbox"][3] / 2.0
            mc = det.get("meas_cov")
            sig = math.sqrt(mc[0]) if mc else SIGMA_PX_DEFAULT
            # R2 单目标：同帧多检测取最后一个（站间点迹无从对应）
            self._pending[sensor] = (t, u, v, sig)
        return self.active_tracks()

    def _try_pair(self, t_now: float) -> None:
        ready = {s: v for s, v in self._pending.items() if v is not None}
        if len(ready) < 2:
            return
        # 收集期结束 = 到达了配对窗外的消息（水位推进）。先到先配会错配
        # （同步站对先消费、边缘站落单与下一帧错组），关窗后组内成员稳定
        closed = {s: v for s, v in ready.items()
                  if t_now - v[0] >= PAIR_WINDOW_S - _TOL_S}
        if len(closed) < 2:
            return
        t_max = max(v[0] for v in closed.values())
        group = {s: v for s, v in closed.items()
                 if t_max - v[0] <= PAIR_WINDOW_S + _TOL_S}
        # 隔离站退出本次组网（站健康度统计触发的系统性坏站；其槽由
        # 下面的窗外丢弃逻辑顺带清空）
        group = {s: v for s, v in group.items()
                 if t_now >= self._quar.get(s, 0.0)}
        # 窗外老槽丢弃（pending 单槽语义：等新量测对齐）；组员 <2 也作废
        # （孤观测无法三角化，漏检/失联场景自然降级或断轨）
        for s in closed:
            if s not in group or len(group) < 2:
                self._pending[s] = None
        if len(group) < 2:
            return
        obs = sorted(group.items())           # 站序稳定（a/b/c 字典序）
        sig = [v[3] for _s, v in obs]
        pair_t = sum(v[0] for _s, v in obs) / len(obs)
        for s in group:
            self._pending[s] = None            # 组即消费（成败同口径）
        dropped: set[str] = set()
        if len(group) == 2:
            (sa, va), (sb, vb) = obs
            res = triangulate(sa, (va[1], va[2]), sb, (vb[1], vb[2]),
                             (va[3], va[3], vb[3], vb[3]))
            cands = [res] if res is not None else []
        else:
            cands, dropped = _triangulate_cands(
                [(s, v[1], v[2]) for s, v in obs], sig)
        if not cands:
            return
        # 站健康度：滑窗被剔频率超限 → 隔离（组网裁剪见本函数头部）
        for s in group:
            dq = self._rej.setdefault(s, deque(maxlen=_REJ_WIN))
            dq.append(1 if s in dropped else 0)
            if len(dq) >= _REJ_MIN and sum(dq) / len(dq) > _REJ_FRAC:
                self._quar[s] = t_now + _QUAR_S
                dq.clear()
        self._update(cands, pair_t, t_now, set(group))

    def _update(self, cands: list[tuple[tuple[float, float, float], float,
                                       np.ndarray]],
                t_pair: float, t_now: float, sites: set[str]) -> None:
        """候选解集关联更新：门内「(候选, 航迹) 最近」胜出（多候选仅
        出现于 ≥3 站剔除生效时——好站对解压制剔错解/稀释解，防假轨
        种子），全不进门用首候选新建（无轨冷启种子）；单候选路径与
        R2 数值等价。"""
        # 消亡：miss 超 delete_after_s（同 2D 引擎 coast-delete）
        self._tracks = [tr for tr in self._tracks
                        if t_now - tr.last_meas_t <= DELETE_AFTER_S]
        for tr in self._tracks:
            tr.kalman.predict(t_pair - tr.t)
            tr.t = t_pair
        best: StereoTrack | None = None
        best_ci = 0
        best_d = GATE_M
        for ci, (mid, _res, _cov) in enumerate(cands):
            for tr in self._tracks:
                d = math.dist((tr.e, tr.n, tr.u), mid)
                if d < best_d:
                    best, best_ci, best_d = tr, ci, d
        if best is None:
            # 冷启种子 = 首候选（锚对剔后解）；系统性坏站由站健康度隔离
            # 兜底（_try_pair 统计）——偶发剔错的好站对候选会在关联阶段
            # 胜出校正
            mid, residual, cov = cands[0]
            self._seq += 1
            pos_sig = np.array([math.sqrt(max(cov[i, i], 0.01))
                                for i in range(3)])
            tr = StereoTrack(track_id=f"D{self._seq}",
                             kalman=_Kalman3D(np.array(mid), pos_sig),
                             hits=0, t=t_pair, last_meas_t=t_pair,
                             _init_pos=mid, _init_t=t_pair)
            self._tracks.append(tr)
        else:
            mid, residual, cov = cands[best_ci]
            tr = best
            # 第二次量测：两点评差测速播种（同 2D 引擎 seed_velocity 语义）
            if tr.hits == 1 and t_pair - tr._init_t > 0.05:
                dt0 = t_pair - tr._init_t
                tr.kalman.x[1] = (mid[0] - tr._init_pos[0]) / dt0
                tr.kalman.x[3] = (mid[1] - tr._init_pos[1]) / dt0
                tr.kalman.x[5] = (mid[2] - tr._init_pos[2]) / dt0
            tr.kalman.update(np.array(mid), cov)
        tr.hits += 1
        tr.sensor_ids.update(sites)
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
        # 元素序 {x,y,vx,vy}（契约 §4 注记；滤波器状态序 [e,ve,n,vn,u,vu]）
        "covariance_diag": [
            round(p_mat[0, 0] / mpp ** 2, 3), round(p_mat[2, 2] / mpp ** 2, 3),
            round(p_mat[1, 1] / mpp ** 2, 3), round(p_mat[3, 3] / mpp ** 2, 3)],
        "last_update": _iso(tr.last_meas_t),
        "sensor_ids": sorted(tr.sensor_ids),
        "quality": round(tr.quality, 3),
        "geo": enu_to_geo(tr.e, tr.n, tr.u),
        "pos_3d": {"e": round(tr.e, 2), "n": round(tr.n, 2), "u": round(tr.u, 2),
                   "sigma": [round(s, 2) for s in sig], "method": "stereo"},
    }


__all__ = ["STEREO_RIG", "CAMS", "StereoTrack", "StereoFusion",
           "track_payload", "ray_dir", "triangulate", "triangulate_multi"]
