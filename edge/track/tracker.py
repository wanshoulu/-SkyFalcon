"""IoU+速度预测跟踪（ByteTrack 精神自实现）。设计：docs/02-tech-design/edge-pipeline.md §2.3。"""

from __future__ import annotations

from dataclasses import dataclass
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

    def update(self, detections: list) -> list[TrackedTarget]:
        """输入一帧检测 → 输出当前航迹态列表（含 status）。M1 实现匹配逻辑。"""
        raise NotImplementedError("M1: predict + IoU greedy match + state machine")
