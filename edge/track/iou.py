"""IoU+速度预测跟踪（ByteTrack 精神自实现）。设计：docs/02-tech-design/edge-pipeline.md §2.3。

M1 实现：匀速外推预测 bbox → 与检测 IoU 贪心匹配 → 状态机
（tentative→confirmed→coasting→deleted）。
"""

from __future__ import annotations

from edge.detect.detector import Detection
from edge.track.tracker import TrackedTarget, TrackStatus


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    """两 bbox [x,y,w,h] 的 IoU。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x0 = max(ax, bx)
    y0 = max(ay, by)
    x1 = min(ax + aw, bx + bw)
    y1 = min(ay + ah, by + bh)
    iw = max(0.0, x1 - x0)
    ih = max(0.0, y1 - y0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


class IoUTracker:
    """IoU + 速度预测关联（ADR-003：自实现，零 AGPL 依赖）。

    参数（edge-pipeline.md §3）：iou_match=0.3 / confirm_frames=3 / coast_frames=8。
    """

    def __init__(self, iou_match: float = 0.3, confirm_frames: int = 3,
                 coast_frames: int = 8) -> None:
        self.iou_match = iou_match
        self.confirm_frames = confirm_frames
        self.coast_frames = coast_frames
        self._next_id = 1
        self._tracks: list[TrackedTarget] = []
        self._vx: dict[int, float] = {}
        self._vy: dict[int, float] = {}
        self._coast: dict[int, int] = {}

    def _predicted_bbox(self, t: TrackedTarget) -> tuple[float, float, float, float]:
        """用匀速模型外推一帧的 bbox。"""
        vx = self._vx.get(t.track_id, 0.0)
        vy = self._vy.get(t.track_id, 0.0)
        x, y, w, h = t.bbox
        return (x + vx, y + vy, w, h)

    def update(self, detections: list[Detection]) -> list[TrackedTarget]:
        """输入一帧检测 → 输出当前航迹态列表（含 status）。"""
        # 1) 对每条航迹预测位置
        preds = {t.track_id: self._predicted_bbox(t) for t in self._tracks}

        # 2) 贪心匹配：所有（航迹, 检测）对按 IoU 降序，贪心取不冲突对
        pairs: list[tuple[float, int, int]] = []  # (iou, track_id, det_idx)
        for t in self._tracks:
            pb = preds[t.track_id]
            for di, d in enumerate(detections):
                v = _iou(pb, d.bbox)
                if v > self.iou_match:
                    pairs.append((v, t.track_id, di))
        pairs.sort(key=lambda p: -p[0])
        matched_tracks: set[int] = set()
        matched_dets: set[int] = set()
        for _v, tid, di in pairs:
            if tid in matched_tracks or di in matched_dets:
                continue
            matched_tracks.add(tid)
            matched_dets.add(di)
            t = next(tt for tt in self._tracks if tt.track_id == tid)
            d = detections[di]
            # 速度估计（一阶差分，用中心）
            ox, oy, ow, oh = t.bbox
            nx, ny, nw, nh = d.bbox
            self._vx[tid] = (nx - ox) * 0.6 + self._vx.get(tid, 0.0) * 0.4
            self._vy[tid] = (ny - oy) * 0.6 + self._vy.get(tid, 0.0) * 0.4
            t.bbox = d.bbox
            t.hits += 1
            self._coast[tid] = 0
            if t.status == TrackStatus.TENTATIVE and t.hits >= self.confirm_frames:
                t.status = TrackStatus.CONFIRMED
            elif t.status == TrackStatus.COASTING:
                t.status = TrackStatus.CONFIRMED

        # 3) 未匹配检测 → 新 tentative 航迹
        for di, d in enumerate(detections):
            if di in matched_dets:
                continue
            tid = self._next_id
            self._next_id += 1
            self._tracks.append(TrackedTarget(track_id=tid, bbox=d.bbox,
                                              status=TrackStatus.TENTATIVE, hits=1))
            self._vx[tid] = 0.0
            self._vy[tid] = 0.0
            self._coast[tid] = 0

        # 4) 未匹配航迹 → coasting，超时删除
        alive: list[TrackedTarget] = []
        for t in self._tracks:
            if t.track_id in matched_tracks:
                alive.append(t)
                continue
            self._coast[t.track_id] = self._coast.get(t.track_id, 0) + 1
            if self._coast[t.track_id] > self.coast_frames:
                continue  # 删除
            if t.status != TrackStatus.TENTATIVE:
                t.status = TrackStatus.COASTING
            elif self._coast[t.track_id] >= 2:  # tentative 两帧未续即删（防杂波串）
                continue
            # coasting 外推位置
            x, y, w, h = t.bbox
            t.bbox = (x + self._vx.get(t.track_id, 0.0),
                      y + self._vy.get(t.track_id, 0.0), w, h)
            alive.append(t)
        self._tracks = alive

        # 速度回填到输出对象
        out: list[TrackedTarget] = []
        for t in self._tracks:
            out.append(TrackedTarget(track_id=t.track_id, bbox=t.bbox,
                                     vx=self._vx.get(t.track_id, 0.0),
                                     vy=self._vy.get(t.track_id, 0.0),
                                     status=t.status, hits=t.hits))
        return out


__all__ = ["IoUTracker"]
