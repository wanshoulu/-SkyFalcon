"""IoU+速度预测跟踪（ByteTrack 精神自实现）。设计：docs/02-tech-design/edge-pipeline.md §2.3。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class TrackStatus(str, Enum):  # noqa: UP042  (32 位 Python 3.10 无 StrEnum)
    """航迹状态机：tentative → confirmed → coasting → (deleted)。"""

    TENTATIVE = "tentative"
    CONFIRMED = "confirmed"
    COASTING = "coasting"


@dataclass
class TrackedTarget:
    """单航迹态：bbox 中心+速度（Kalman-lite 匀速模型由 M1 实现填充）。"""

    track_id: int
    bbox: tuple[float, float, float, float]
    vx: float = 0.0
    vy: float = 0.0
    status: TrackStatus = TrackStatus.TENTATIVE
    hits: int = 0
    coast_lost: int = 0
    _birth_cx: float = 0.0
    _birth_cy: float = 0.0
    _last_bbox: tuple[float, float, float, float] = field(
        default=(0.0, 0.0, 0.0, 0.0), repr=False)
    _frame_matched: bool = field(default=False, repr=False)
    _evicted: bool = field(default=False, repr=False)


def _iou(a: tuple[float, float, float, float],
          b: tuple[float, float, float, float]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _shift(bbox: tuple[float, float, float, float], dx: float, dy: float
            ) -> tuple[float, float, float, float]:
    return (bbox[0] + dx, bbox[1] + dy, bbox[2], bbox[3])


class IoUTracker:
    """IoU + 速度预测关联（ADR-003：自实现，零 AGPL 依赖）。

    参数（edge-pipeline.md §3）：iou_match=0.3 / confirm_frames=3 / coast_frames=8。
    关联兜底：IoU 阈值未达但中心距离 < bbox 对角线 60% 的对子
    允许参与（低速小目标 IoU 塌陷问题——12px bbox 5px/帧 IoU 仅 0.26）。
    min_confirm_speed_px（au410 校准 0.8）：静态杂波抑制——热斑群是
    持续静止亮源，帧数门槛拦不住；确认时要求「出生以来平均速度」
    （净位移/帧数）达标。用净位移平均而非 EMA 瞬时速度：EMA 有收敛
    滞后（航迹断链重开后慢速相持续不确认，144550 段 continuity
    80%→73%）；净位移对 iid 质心抖动自抵消（平均速度 σ/√n 随时间
    衰减），对匀速目标无启动滞后（第 1 帧起即等于真实速度）。
    """

    def __init__(self, iou_match: float = 0.3, confirm_frames: int = 3,
                 coast_frames: int = 8,
                 min_confirm_speed_px: float = 0.0,
                 static_evict_frames: int = 45,
                 merge_dist_px: float = 0.0) -> None:
        self.iou_match = iou_match
        self.confirm_frames = confirm_frames
        self.coast_frames = coast_frames
        # 静态杂波抑制（au410 实测）：热斑群是持续静止/近静止亮源，
        # confirm_frames 帧数门槛拦不住（存活任意久）。确认时要求
        # 出生以来平均速度（净位移/帧数）≥ min_confirm_speed_px
        # （px/帧）。0 = 关闭（合成场景口径不变；au410 实测
        # UAV ≈ 1-6 px/帧，静态杂波 < 0.2）。
        self.min_confirm_speed_px = min_confirm_speed_px
        # 静态驱逐（v1.4）：确认时的一次性速度检查会被抖动串击穿
        # （热斑质心 2 帧净漂 ≥1.6px 即确认，实测 103046 段静态假轨
        # 存活 57-91 帧）。确认后持续复核：寿命 ≥ static_evict_frames
        # 且出生以来平均速度 < min_confirm_speed_px×0.25 → 立即删除
        # （不走 coasting——那会继续外推发布）。阈值取 0.25×：
        # au410 实测静态假轨寿命均值 ≤0.15 px/帧，最慢真轨 0.51 px/帧
        # （悬停相），0.2 居中留双侧余量。0.8 门限下即 0.2。
        self.static_evict_frames = static_evict_frames
        # 近邻航迹合并（检测分裂治理，M4 路线①）：au410 实测碎轨时间
        # 重叠（gap 为负）——同帧多轨并存，成因是 blob 一分为二后两轨
        # 并行抢检测。同帧中心距离 < merge_dist_px 的两轨合并，保留
        # hits 大者（更成熟）。0 = 关闭（默认；sim 多目标场景两目标
        # 间距远，不受影响）。au410 口径与 tol_px=20 对齐取 20-25。
        self.merge_dist_px = merge_dist_px
        self._next_id = 1
        self._tracks: list[TrackedTarget] = []
        self._last_dxy: dict[int, tuple[float, float]] = {}

    @property
    def static_evict_speed_px(self) -> float:
        """驱逐速度门限 = 确认门限 × 0.25（确认门限 0 → 驱逐关闭）。"""
        return self.min_confirm_speed_px * 0.25

    def update(self, detections: list) -> list[TrackedTarget]:
        """输入一帧检测 → 输出当前航迹态列表（含 status）。

        管线：速度预测平移 → IoU 贪心一对一关联 → 未匹配检测开新轨 →
        未匹配航迹 coast → 状态机推进（tentative/confirmed/coasting/deleted）。
        """
        # ---- 1. 速度预测平移（用上一帧速度外推 bbox）----
        predicted: list[TrackedTarget] = []
        for t in self._tracks:
            dxy = self._last_dxy.get(t.track_id, (0.0, 0.0))
            t._last_bbox = t.bbox
            t.bbox = _shift(t.bbox, dxy[0], dxy[1])
            t._frame_matched = False
            predicted.append(t)

        # ---- 2. 关联（IoU 贪心一对一 + 中心距离兜底）----
        pairs: list[tuple[float, int, int]] = []
        for ti, t in enumerate(predicted):
            tcx = t.bbox[0] + t.bbox[2] / 2
            tcy = t.bbox[1] + t.bbox[3] / 2
            diag = (t.bbox[2] ** 2 + t.bbox[3] ** 2) ** 0.5
            for di, d in enumerate(detections):
                v = _iou(t.bbox, d.bbox)
                if v >= self.iou_match:
                    pairs.append((v, ti, di))
                    continue
                # 中心距离兜底（低速小目标 IoU 塌陷）
                dcx = d.bbox[0] + d.bbox[2] / 2
                dcy = d.bbox[1] + d.bbox[3] / 2
                dist = ((tcx - dcx) ** 2 + (tcy - dcy) ** 2) ** 0.5
                if dist < diag * 0.6:
                    pairs.append((0.1, ti, di))  # 兜底对子给低分
        pairs.sort(key=lambda p: -p[0])

        used_t: set[int] = set()
        used_d: set[int] = set()
        for _, ti, di in pairs:
            if ti in used_t or di in used_d:
                continue
            used_t.add(ti)
            used_d.add(di)
            t = predicted[ti]
            d = detections[di]
            # 速度更新（帧间差分;Kalman-lite：直接差分+一阶平滑）
            dx = (d.bbox[0] - t._last_bbox[0])
            dy = (d.bbox[1] - t._last_bbox[1])
            old = self._last_dxy.get(t.track_id, (0.0, 0.0))
            sm = 0.5  # 平滑系数
            self._last_dxy[t.track_id] = (
                old[0] * (1 - sm) + dx * sm, old[1] * (1 - sm) + dy * sm)
            t.vx, t.vy = self._last_dxy[t.track_id]
            t.bbox = d.bbox
            t.hits += 1
            t.coast_lost = 0
            t._frame_matched = True
            if t.status == TrackStatus.TENTATIVE and t.hits >= self.confirm_frames:
                # 出生以来平均速度（净位移/帧数）：无 EMA 启动滞后，
                # iid 质心抖动自抵消（σ/√n 衰减）
                spd = self._lifetime_speed(t)
                if spd >= self.min_confirm_speed_px:
                    t.status = TrackStatus.CONFIRMED
                # 静态杂波：hits 够但速度不足 → 留在 TENTATIVE（下帧
                # 未匹配即删;持续匹配也不确认,不上大屏)
            elif t.status == TrackStatus.COASTING:
                t.status = (TrackStatus.CONFIRMED if t.hits >= self.confirm_frames
                            else TrackStatus.COASTING)
            # 静态驱逐复核（v1.4）：确认 ≠ 永久放行。热斑可先靠 2 帧
            # 抖动串击穿确认门（103046 段实测静态假轨存活 57-91 帧），
            # 随后寿命均值衰减到静态水平 → 逐出（立即删除，不走
            # coasting——外推发布会让大屏继续显示）。
            if (t.status == TrackStatus.CONFIRMED
                    and t.hits >= self.static_evict_frames
                    and self.static_evict_speed_px > 0.0
                    and self._lifetime_speed(t) < self.static_evict_speed_px):
                t._evicted = True

        # ---- 3. 未匹配检测开新轨（tentative）----
        for di, d in enumerate(detections):
            if di in used_d:
                continue
            self._tracks.append(TrackedTarget(
                track_id=self._next_id, bbox=d.bbox,
                status=TrackStatus.TENTATIVE, hits=1,
                _birth_cx=d.bbox[0] + d.bbox[2] / 2,
                _birth_cy=d.bbox[1] + d.bbox[3] / 2))
            self._next_id += 1

        # ---- 4. 未匹配航迹 coast → 删除 ----
        alive: list[TrackedTarget] = []
        for t in predicted:
            if t._evicted:
                # 静态驱逐（v1.4）：立即删除，不走 coasting 继续外推
                self._last_dxy.pop(t.track_id, None)
                continue
            if not self._is_matched(t):
                t.coast_lost += 1
                if t.status == TrackStatus.TENTATIVE:
                    self._last_dxy.pop(t.track_id, None)
                    continue  # tentative 一帧未匹配即删
                if t.coast_lost > self.coast_frames:
                    self._last_dxy.pop(t.track_id, None)
                    continue  # coast 超时删除
                if t.status == TrackStatus.CONFIRMED:
                    t.status = TrackStatus.COASTING
            alive.append(t)
        # 本帧新开的 tentative 轨直接保留（未参与 coast 判定）
        alive.extend(t for t in self._tracks
                     if t not in predicted and t.status == TrackStatus.TENTATIVE
                     and t.hits == 1 and t.coast_lost == 0)

        # ---- 5. 近邻航迹合并（检测分裂治理）----
        # 合并条件：同帧中心距离 < merge_dist_px 且速度差 < merge_dv_px
        # （分裂自同一目标的两轨速度相近；速度门防「假轨吸收真轨」——
        # au410 实测热斑假轨比小且暗的真目标更稳定可见，纯 hits 裁决
        # 会把真轨喂给假轨，continuity 92%→34%）。保留 hits 大者；被
        # 吸收轨从速度表清除（防 _last_dxy 残留）。每帧 O(n²)（n 个位
        # 数量级）。
        if self.merge_dist_px > 0.0 and len(alive) > 1:
            alive.sort(key=lambda t: -t.hits)  # 稳定排序：成熟轨在前
            keep: list[TrackedTarget] = []
            for t in alive:
                absorbed = False
                for k in keep:
                    dist = ((k.bbox[0] + k.bbox[2] / 2 - t.bbox[0] - t.bbox[2] / 2) ** 2
                            + (k.bbox[1] + k.bbox[3] / 2 - t.bbox[1] - t.bbox[3] / 2) ** 2
                            ) ** 0.5
                    if dist >= self.merge_dist_px:
                        continue
                    dv = ((t.vx - k.vx) ** 2 + (t.vy - k.vy) ** 2) ** 0.5
                    if dv >= 1.5:  # 速度差门（px/帧）：非同源分裂，不合并
                        continue
                    k.hits = max(k.hits, t.hits)
                    self._last_dxy.pop(t.track_id, None)
                    absorbed = True
                    break
                if not absorbed:
                    keep.append(t)
            alive = keep
        self._tracks = alive
        return list(self._tracks)

    def _lifetime_speed(self, t: TrackedTarget) -> float:
        """出生以来平均速度（净位移/帧对数）。

        确认门与静态驱逐门共用：匀速目标无启动滞后（第 1 帧起即
        等于真实速度）；iid 质心抖动自抵消（σ/√n 衰减）。
        """
        n = max(t.hits - 1, 1)
        dx = (t.bbox[0] + t.bbox[2] / 2) - t._birth_cx
        dy = (t.bbox[1] + t.bbox[3] / 2) - t._birth_cy
        return (dx * dx + dy * dy) ** 0.5 / n

    def _is_matched(self, t: TrackedTarget) -> bool:
        """本帧是否被检测匹配（_frame_matched 由关联分支置 True）。"""
        return t._frame_matched
