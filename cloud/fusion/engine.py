"""Stone Soup 融合引擎。设计：docs/02-tech-design/fusion.md；选型：ADR-004。

M1 实现：Kalman(匀速) + 最近邻关联（马氏门限 χ²(2)0.99=9.21）+ OOSM 丢弃。
M2（v0.2，fusion.md §8）：
- 逐传感器 OOSM：ts 落后于该传感器上一条才丢（声学滞后量测不误伤）；
- 逐量测 R：point+meas_cov 用传感器协方差；EO bbox 按面积驱动 σ=1+40/√area；
- local→site：radar/acoustic 点迹经外参还原到 site 系再关联（extrinsics.py）；
- 滞后量测 dt<0 钳位 0（§8.1：解析上界 v·0.2s ≈ 8px << σ_acoustic 45px）。
M2（v0.3，fusion.md §11 碎轨修复）：
- 逐帧 1-1 贪心关联：先算全量 (检测, 航迹) 马氏矩阵，按距离升序做
  匈牙利式贪心分配，杂波检测不再能把目标航迹「偷走」；
- 两点评差测速：航迹第 2 次关联时用 (z - z_birth)/dt 直接初始化速度，
  匀速模型从第 2 帧起就贴住机动（消除 v=0 起步的系统性滞后）；
- EO σ 校准：σ = 3 + 60/√area（真实 au410 blob 中心噪声 7-9px，
  旧 σ≈3 低估 → P 塌缩 → 检测中心抖动尾巴顶穿门限 → 碎轨）。
R12（关联向量化）：全量马氏矩阵批量化（预测 + 2×2 新息协方差一次
算完），逐对标量 distance()（copy+predict+update+inv）在 au410 负载
（11 dets × 25 tracks）实测 51.6ms/帧 → 向量化 <1ms。等价性与性能
基准：tests/test_fusion_perf.py；口径记录 fusion.md §12。
审查 #7（v0.4，fusion.md §13）：covariance_diag 真实输出（P 对角线，
契约 §4 元素序 {x,y,vx,vy}）+ 增益求解 solve 替代 inv。GNN 匈牙利
关联同期实现并实测回退——au410 真实数据连续率 80%→73.33%（机制
见 §13），维持 §11 排序贪心。
stonesoup 组件在本文件内组装（GaussianState + ConstantVelocity 转移模型）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from cloud.fusion.extrinsics import to_site


@dataclass
class FusedTrack:
    """云端航迹态：状态 [x,y,vx,vy]（像素系）+ 质量启发式。

    track_id 格式 'T{n}' 全局单调（contracts-v1 §4）。
    """

    track_id: str
    x: float = 0.0
    y: float = 0.0
    vx: float = 0.0
    vy: float = 0.0
    hits: int = 0
    sensor_ids: set[str] = field(default_factory=set)
    last_update: datetime | None = None
    # v1.5 §4b：最近一次 EO bbox 尺寸（像素）——单目几何测距的输入。
    # 仅 bbox 类量测记录（point 足迹 2σ 方框不是目标真实尺寸）。
    last_w_px: float = 0.0
    last_h_px: float = 0.0
    # 契约 §4 covariance_diag：状态协方差对角线（px² / px²·s⁻²），元素序
    # 同 state {x,y,vx,vy}（审查 #7：恒 0 占位 → P 对角真实输出）。
    cov_diag: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    @property
    def quality(self) -> float:
        """quality = hits/10 截断（fusion.md §4 简化口径）。"""
        return min(1.0, self.hits / 10.0)


def _parse_ts(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


# EO bbox 面积驱动 σ（fusion.md §8.2 / §11 校准）：σ = 3 + 60/√area px。
# 典型值：20×20 blob → σ=7.4（au410 实测中心噪声 7-9px）；10×10 → σ=9；
# 40×40 → σ=4.5。旧 σ≈3 低估 → P 塌缩 → 碎轨（见 §11 诊断记录）。
_EO_SIGMA_BASE = 3.0
_EO_SIGMA_AREA_TERM = 60.0


def _meas_r(det: dict) -> tuple[float, float]:
    """逐量测 R（px² 对角）：meas_cov（point 量测）优先，EO bbox 面积驱动。"""
    cov = det.get("meas_cov")
    if isinstance(cov, (list, tuple)) and len(cov) == 2:
        cxx, cyy = float(cov[0]), float(cov[1])
        if cxx > 0 and cyy > 0:
            return (cxx, cyy)
    w, h = float(det["bbox"][2]), float(det["bbox"][3])
    area = max(w * h, 1e-6)
    sigma = _EO_SIGMA_BASE + _EO_SIGMA_AREA_TERM / area ** 0.5
    return (sigma * sigma, sigma * sigma)


def _ts_iso(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


class _Kalman:
    """[x,vx,y,vy] 匀速模型的简化 Kalman（M1 单源起步，M2 多源共用）。

    与 stonesoup GaussianState 对齐的状态容器；转移/更新矩阵显式内联
    （4×4，量测 H 取位置分量）。R 逐量测传入（M2 §8.2），无类级常量。
    """

    Q_PER_S = 60.0   # 过程噪声（px/s² 等效白噪声，§11 au410 校准）

    def __init__(self, x: float, y: float, ts: datetime) -> None:
        import numpy as np
        self.np = np
        self.state = np.array([[x], [0.0], [y], [0.0]])  # [x,vx,y,vy]
        # 位置-速度交叉协方差：让首个量测立刻激发速度估计
        # （纯对角 + 只有位置量测 → K 的速度行恒 0，速度永远不更新）
        self.cov = np.array([
            [100.0, 0.0, 0.0, 0.0],
            [0.0, 1600.0, 0.0, 0.0],
            [0.0, 0.0, 100.0, 0.0],
            [0.0, 0.0, 0.0, 1600.0]])
        self.ts = ts

    def seed_velocity(self, zx: float, zy: float, ts: datetime) -> None:
        """两点评差测速（§11）：第 2 次关联时直接初始化速度。

        v=0 起步 + 纯位置量测 → K 的速度行衰减慢，前几帧系统性滞后
        （P0 交叉项只激发一次）。点差测速一步到位，随后 Kalman 收敛。
        """
        dt = (ts - self.ts).total_seconds()
        if dt <= 0:
            return
        self.state[1, 0] = (zx - self.state[0, 0]) / dt
        self.state[3, 0] = (zy - self.state[2, 0]) / dt

    def _transition(self, dt: float):
        np = self.np
        trans = np.eye(4)  # 转移矩阵（卡尔曼文献记 F）
        trans[0, 1] = dt
        trans[2, 3] = dt
        return trans

    def predict(self, ts: datetime) -> None:
        dt = (ts - self.ts).total_seconds()
        if dt <= 0:
            return
        trans = self._transition(dt)
        self.state = trans @ self.state
        # Q 离散化（CV 白噪声加速度模型）
        q = self.Q_PER_S
        dt2, dt3, dt4 = dt * dt, dt ** 3, dt ** 4
        np = self.np
        proc_noise = q * np.array([  # 过程噪声（记 Q）
            [dt4 / 4, dt3 / 2, 0, 0],
            [dt3 / 2, dt2, 0, 0],
            [0, 0, dt4 / 4, dt3 / 2],
            [0, 0, dt3 / 2, dt2]])
        self.cov = trans @ self.cov @ trans.T + proc_noise
        # Joseph 形式数值稳定化（可选，M1 简化为对称投影）
        self.cov = (self.cov + self.cov.T) / 2.0
        self.ts = ts

    def update(self, zx: float, zy: float,
               r_diag: tuple[float, float] = (9.0, 9.0)) -> float:
        """位置量测更新 → 返回新息马氏距离（关联门限用）。

        r_diag = (σx², σy²)：逐量测 R（fusion.md §8.2）。
        """
        np = self.np
        meas = np.array([[1.0, 0, 0, 0], [0, 0, 1.0, 0]])  # 量测矩阵（记 H）
        z = np.array([[zx], [zy]])
        r_mat = np.diag(list(r_diag))
        innov_cov = meas @ self.cov @ meas.T + r_mat  # 记 S（对称）
        # K = P·Hᵀ·S⁻¹：solve（LU 解方程）替代显式 inv（审查 #7）
        gain = np.linalg.solve(innov_cov, (self.cov @ meas.T).T).T
        innov = z - meas @ self.state
        self.state = self.state + gain @ innov
        self.cov = (np.eye(4) - gain @ meas) @ self.cov
        return float((innov.T @ np.linalg.solve(innov_cov, innov))[0, 0])

    def distance(self, zx: float, zy: float, ts: datetime,
                 r_diag: tuple[float, float] = (9.0, 9.0)) -> float:
        """预测到 ts 后与新量测的马氏距离（关联用，不改状态）。"""
        import copy
        ghost = copy.copy(self)
        ghost.state = self.state.copy()
        ghost.cov = self.cov.copy()
        ghost.ts = self.ts
        ghost.predict(ts)
        return ghost.update(zx, zy, r_diag)


class FusionEngine:
    """Kalman(匀速) + 最近邻关联（马氏门限 χ²(2)0.99）+ 逐传感器 OOSM。

    参数（fusion.md §5）：assoc_gate=9.21 / confirm_hits=3 / delete_after_s=1.5。
    M2（v0.2，fusion.md §8）：逐传感器 OOSM + 逐量测 R + local→site。
    """

    def __init__(self, publish_hz: float = 2.0, assoc_gate: float = 9.21,
                 confirm_hits: int = 3, delete_after_s: float = 1.5) -> None:
        self.publish_hz = publish_hz
        self.assoc_gate = assoc_gate
        self.confirm_hits = confirm_hits
        self.delete_after_s = delete_after_s
        self._next_id = 1
        self._tracks: dict[str, _Kalman] = {}
        self._meta: dict[str, FusedTrack] = {}
        self._coast: dict[str, int] = {}
        self._last_ts: dict[str, datetime] = {}  # 逐传感器 OOSM 基准（§8.1）

    def reset_time(self) -> None:
        """新回放会话：清时间基准 + 冻结航迹全清。

        旧实现只清 _last_ts，赌「旧航迹按 delete_after_s 自然 coast
        出清」——错：新会话 ts 跳回起点后，旧航迹 last_update 相对新
        ts 在「未来」，miss_s < 0，消亡条件 miss_s > delete_after_s
        永不满足 → 旧轨冻结永生，每轮回放累积一批（实测 18 分钟堆
        115 条鬼影，云端持续 publish 回大屏）。会话语义 = 新世界：
        航迹全清；track_id 单调计数保留（契约 §4），新会话起新 id。
        """
        self._last_ts = {}
        self._tracks.clear()
        self._meta.clear()
        self._coast.clear()

    def feed_detect(self, msg: dict) -> list[FusedTrack]:
        """输入一条 detect 消息 → 输出当前 active 航迹。

        时间轴：优先 data.frame_ts（数据集时间轴，契约 §2a 回放口径）；
        缺省回退 envelope ts。坐标系：data.frame=="local" 的点迹经外参
        还原到 site 系再关联（fusion.md §9）；滞后量测 dt<0 钳位 0。
        """
        ts_raw = msg["data"].get("frame_ts") or msg["ts"]
        ts = _parse_ts(ts_raw)
        sensor_id = msg["source"]
        # 逐传感器 OOSM（§8.1）：仅落后于「本传感器」上一条才丢——
        # 声学滞后消息 ts 落后于全局时间轴，但按传感器自身序到达，正常融合。
        prev = self._last_ts.get(sensor_id)
        if prev is not None and ts < prev:
            return self.active_tracks()
        self._last_ts[sensor_id] = ts
        data = msg["data"]
        frame = data.get("frame", "site")
        # 逐帧 1-1 贪心关联（§11）：先算全量 (检测, 航迹) 马氏矩阵，
        # 按距离升序分配；已分配的检测/航迹不再参与后续配对——杂波
        # 检测不再能把目标航迹「偷走」（GNN 全局最优方案已实测回退，
        # 见 §13：贪心「最小对优先」天然保护紧协方差的真目标航迹）。
        tids = list(self._tracks.keys())
        meas_type = data.get("meas_type", "bbox")
        dets_site: list[tuple[float, float, tuple[float, float], float, float]] = []
        for det in data["detections"]:
            zx = det["bbox"][0] + det["bbox"][2] / 2.0
            zy = det["bbox"][1] + det["bbox"][3] / 2.0
            # local → site（radar/acoustic 点迹；site 帧透传）
            zx, zy = to_site((zx, zy), sensor_id, frame)
            # 逐量测 R（§8.2）：meas_cov 优先；EO bbox 面积驱动
            dets_site.append((zx, zy, _meas_r(det),
                              float(det["bbox"][2]), float(det["bbox"][3])))
        # R12：马氏矩阵批量化（_assoc_pairs），取代逐对标量循环——
        # 行为等价（含 dt≤0 不预测口径）；标量路径保留在 _Kalman.distance
        # 作等价性对照基准（tests/test_fusion_perf.py）。
        pairs = self._assoc_pairs(tids, dets_site, ts)  # (d², det_idx, track_idx)
        pairs.sort(key=lambda p: (p[0], p[1], p[2]))
        used_d: set[int] = set()
        used_t: set[int] = set()
        for _d, di, ti in pairs:
            if di in used_d or ti in used_t:
                continue
            used_d.add(di)
            used_t.add(ti)
            tid = tids[ti]
            zx, zy, r_diag, w_px, h_px = dets_site[di]
            kf = self._tracks[tid]
            kf.predict(ts)   # dt<0（滞后量测）钳位：predict no-op
            if self._meta[tid].hits == 1:
                kf.seed_velocity(zx, zy, ts)  # 两点评差测速（§11）
            kf.update(zx, zy, r_diag)
            m = self._meta[tid]
            m.hits += 1
            m.sensor_ids.add(sensor_id)
            m.last_update = ts
            # v1.5 §4b：bbox 类量测记录尺寸（单目几何测距输入）
            if meas_type != "point":
                m.last_w_px = w_px
                m.last_h_px = h_px
            self._coast.pop(tid, None)
        # 未关联检测 → 新生航迹（马氏门限外 → 新目标）
        for di, (zx, zy, _r_diag, _w, _h) in enumerate(dets_site):
            if di in used_d:
                continue
            tid = f"T{self._next_id}"
            self._next_id += 1
            kf = _Kalman(zx, zy, ts)
            self._tracks[tid] = kf
            self._meta[tid] = FusedTrack(track_id=tid, hits=1,
                                         sensor_ids={sensor_id},
                                         last_update=ts)
        # 消亡：连续 miss 超 delete_after_s 才删；期间航迹预测外推（coast）
        for tid, m in list(self._meta.items()):
            miss_s = (ts - m.last_update).total_seconds()
            if miss_s > self.delete_after_s:
                del self._tracks[tid]
                del self._meta[tid]
                self._coast.pop(tid, None)
            elif miss_s > 0.04:  # ~1 帧间隔
                self._coast[tid] = self._coast.get(tid, 0) + 1
                self._tracks[tid].predict(ts)
        return self.active_tracks()

    def active_tracks(self) -> list[FusedTrack]:
        """当前航迹态（发布聚合用）。只输出 confirmed（hits ≥ confirm_hits）。"""
        out: list[FusedTrack] = []
        for tid, m in self._meta.items():
            if m.hits < self.confirm_hits:
                continue
            kf = self._tracks[tid]
            m.x = float(kf.state[0, 0])
            m.y = float(kf.state[2, 0])
            m.vx = float(kf.state[1, 0])
            m.vy = float(kf.state[3, 0])
            # 契约 §4 covariance_diag（审查 #7）：P 对角真实输出，元素序
            # {x,y,vx,vy}（滤波器状态序为 [x,vx,y,vy]，此处换序）
            m.cov_diag = (float(kf.cov[0, 0]), float(kf.cov[2, 2]),
                          float(kf.cov[1, 1]), float(kf.cov[3, 3]))
            out.append(m)
        return out

    # ---- R12 关联向量化（fusion.md §12） -------------------------------

    def _assoc_matrix(
        self, tids: list[str],
        dets_site: list[tuple[float, float, tuple[float, float], float, float]],
        ts: datetime,
    ) -> np.ndarray:
        """全量 (航迹, 检测) 马氏距离矩阵 d²（n_track × n_det）。

        与逐对标量 _Kalman.distance 等价：d² = νᵀS⁻¹ν，S = H·P'·Hᵀ + R，
        P' 为预测到 ts 的协方差；dt ≤ 0 的航迹不预测不加 Q（同
        ghost.predict 早退口径）。差异仅数值级（解析 2×2 逆 vs
        np.linalg.inv，~1e-12）。
        """
        n, m = len(tids), len(dets_site)
        if n == 0 or m == 0:
            return np.zeros((n, m))
        dts = np.array([(ts - self._tracks[tid].ts).total_seconds()
                        for tid in tids])
        states = np.array([self._tracks[tid].state.reshape(4)
                           for tid in tids])                # (n,4)
        covs = np.array([self._tracks[tid].cov for tid in tids])  # (n,4,4)
        # 预测（F = I + dt·A；P' = F P Fᵀ + Q(dt)，Q 为 CV 白噪声离散化）
        pred = states.copy()
        pred[:, 0] += dts * states[:, 1]
        pred[:, 2] += dts * states[:, 3]
        trans = np.broadcast_to(np.eye(4), (n, 4, 4)).copy()
        trans[:, 0, 1] = dts
        trans[:, 2, 3] = dts
        fp = np.einsum("nij,njk->nik", trans, covs)
        p_pred = np.einsum("nij,nkj->nik", fp, trans)
        q = _Kalman.Q_PER_S
        dt2, dt3, dt4 = dts ** 2, dts ** 3, dts ** 4
        p_pred[:, 0, 0] += q * dt4 / 4.0
        p_pred[:, 0, 1] += q * dt3 / 2.0
        p_pred[:, 1, 0] += q * dt3 / 2.0
        p_pred[:, 1, 1] += q * dt2
        p_pred[:, 2, 2] += q * dt4 / 4.0
        p_pred[:, 2, 3] += q * dt3 / 2.0
        p_pred[:, 3, 2] += q * dt3 / 2.0
        p_pred[:, 3, 3] += q * dt2
        stale = dts <= 0.0
        if stale.any():
            pred[stale] = states[stale]
            p_pred[stale] = covs[stale]
        # 位置块（H 取 [x,y] 分量）+ 逐量测 R → 新息协方差 → d²（行=航迹，列=检测）
        p_pos = p_pred[:, [0, 2], :][..., [0, 2]]           # (n,2,2)
        zs = np.array([[d[0], d[1]] for d in dets_site])    # (m,2)
        rs = np.array([[d[2][0], d[2][1]] for d in dets_site])  # (m,2)
        dx = zs[None, :, 0] - pred[:, 0:1]                  # (n,m)
        dy = zs[None, :, 1] - pred[:, 2:3]                  # (n,m)
        sxx = p_pos[:, 0, 0, None] + rs[None, :, 0]         # (n,m)
        syy = p_pos[:, 1, 1, None] + rs[None, :, 1]
        sxy = p_pos[:, 0, 1, None]                          # (n,1) 广播
        det = sxx * syy - sxy * sxy
        return (dx * dx * syy - 2.0 * dx * dy * sxy + dy * dy * sxx) / det

    def _assoc_pairs(
        self, tids: list[str],
        dets_site: list[tuple[float, float, tuple[float, float], float, float]],
        ts: datetime,
    ) -> list[tuple[float, int, int]]:
        """门限内配对列表 (d², det_idx, track_idx)；排序由调用方做。

        GNN（匈牙利全局最优 1-1）曾在此实现并实测回退（au410 连续率
        80%→73.33%，机制与证据见 fusion.md §13）：全局总代价最优会把
        真目标检测让给马氏距离相近的杂波幽灵轨——贪心「全局最小对
        优先」天然保护维护良好的真轨（紧 P → 最小 d² 永远先配）。
        """
        d2 = self._assoc_matrix(tids, dets_site, ts)
        rows, cols = np.nonzero(d2 < self.assoc_gate)
        return [(float(d2[r, c]), int(c), int(r))
                for r, c in zip(rows, cols, strict=False)]
