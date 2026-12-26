"""Stone Soup 融合引擎。设计：docs/02-tech-design/fusion.md；选型：ADR-004。"""

from __future__ import annotations

from dataclasses import dataclass, field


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

    @property
    def quality(self) -> float:
        """quality = hits/10 截断（fusion.md §4 简化口径）。"""
        return min(1.0, self.hits / 10.0)


class FusionEngine:
    """Kalman(匀速) + 最近邻关联（马氏门限 χ²(2)0.99）+ OOSM 丢弃。

    参数（fusion.md §5）：assoc_gate=9.21 / confirm_hits=3 / delete_after_s=1.5。
    M1 实现时在此类内部组装 stonesoup 组件（延迟 import，M0 骨架零依赖）。
    """

    def __init__(self, publish_hz: float = 2.0, assoc_gate: float = 9.21,
                 confirm_hits: int = 3, delete_after_s: float = 1.5) -> None:
        self.publish_hz = publish_hz
        self.assoc_gate = assoc_gate
        self.confirm_hits = confirm_hits
        self.delete_after_s = delete_after_s

    def feed_detect(self, msg: dict) -> list[FusedTrack]:
        """输入一条 detect 消息 → 输出当前 active 航迹。M1 实现。"""
        raise NotImplementedError("M1: stonesoup Kalman + NN data association")

    def active_tracks(self) -> list[FusedTrack]:
        """当前航迹态（发布聚合用）。M1 实现。"""
        raise NotImplementedError("M1: return active fused tracks")
