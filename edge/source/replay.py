"""回放源：按数据集时间轴吐帧。设计：docs/02-tech-design/edge-pipeline.md §2.1。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Frame:
    """一帧回放数据。ts 是数据集时间轴（不是墙钟），epoch ISO-8601 UTC。"""

    image: object  # np.ndarray (H,W) uint8 —— M0 骨架不 import numpy
    ts: str
    frame_id: int


class ReplaySource(Protocol):
    """回放源接口：M1 由合成场景实现；M1.5 由 Anti-UAV 数据集转换器实现。"""

    def frames(self) -> Iterator[Frame]:
        ...


def wall_of(ts_dataset: str, epoch_start_wall: float, epoch_start_ts: str,
            replay_speed: float = 1.0) -> float:
    """数据集时间 → 墙钟时间映射（延迟口径公式，见 evaluation-baseline §1.3）。

    M1 实现时用 datetime 解析；M0 骨架占位。
    """
    raise NotImplementedError("M1: implement with datetime parsing")
