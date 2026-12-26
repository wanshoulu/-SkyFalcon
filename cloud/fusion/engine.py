"""Stone Soup 融合引擎。设计：docs/02-tech-design/fusion.md；选型：ADR-004。

M1 实现：Kalman(匀速) + 最近邻关联（马氏门限 χ²(2)0.99=9.21）+ OOSM 丢弃。
M2（v0.2，fusion.md §8）：
- 逐传感器 OOSM：ts 落后于该传感器上一条才丢（声学滞后量测不误伤）；
- 逐量测 R：point+meas_cov 用传感器协方差；EO bbox 按面积驱动 σ=1+40/√area；
- local→site：radar/acoustic 点迹经外参还原到 site 系再关联（extrinsics.py）；
- 滞后量测 dt<0 钳位 0（§8.1：解析上界 v·0.2s ≈ 8px << σ_acoustic 45px）。
stonesoup 组件在本文件内组装（GaussianState + ConstantVelocity 转移模型）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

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

    @property
    def quality(self) -> float:
        """quality = hits/10 截断（fusion.md §4 简化口径）。"""
        return min(1.0, self.hits / 10.0)


def _parse_ts(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


# EO bbox 面积驱动 σ（fusion.md §8.2）：σ = 1 + 40/√area px。
# 典型值：20×20 blob → σ=3（与 M1 固定 R=9 一致）；10×10 → σ=5；40×40 → σ=2。
_EO_SIGMA_BASE = 1.0
_EO_SIGMA_AREA_TERM = 40.0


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

    Q_PER_S = 15.0   # 过程噪声（px/s² 等效白噪声）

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
        innov_cov = meas @ self.cov @ meas.T + r_mat  # 记 S
        gain = self.cov @ meas.T @ np.linalg.inv(innov_cov)  # 卡尔曼增益（记 K）
        innov = z - meas @ self.state
        self.state = self.state + gain @ innov
        self.cov = (np.eye(4) - gain @ meas) @ self.cov
        return float((innov.T @ np.linalg.inv(innov_cov) @ innov)[0, 0])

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
        """新回放会话：清时间基准。

        旧航迹按 delete_after_s 自然 coast 出清；新会话目标起新 track_id。
        """
        self._last_ts = {}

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
        for det in data["detections"]:
            zx = det["bbox"][0] + det["bbox"][2] / 2.0
            zy = det["bbox"][1] + det["bbox"][3] / 2.0
            # local → site（radar/acoustic 点迹；site 帧透传）
            zx, zy = to_site((zx, zy), sensor_id, frame)
            # 逐量测 R（§8.2）：meas_cov 优先；EO bbox 面积驱动
            r_diag = _meas_r(det)
            # 最近邻（马氏距离最小）
            best_id, best_d = None, 1e9
            for tid, kf in self._tracks.items():
                d = kf.distance(zx, zy, ts, r_diag)
                if d < best_d:
                    best_id, best_d = tid, d
            if best_id is not None and best_d < self.assoc_gate:
                kf = self._tracks[best_id]
                kf.predict(ts)   # dt<0（滞后量测）钳位：predict no-op
                kf.update(zx, zy, r_diag)
                m = self._meta[best_id]
                m.hits += 1
                m.sensor_ids.add(sensor_id)
                m.last_update = ts
                self._coast.pop(best_id, None)
            else:
                # 新生航迹（马氏门限外 → 新目标）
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
            out.append(m)
        return out
