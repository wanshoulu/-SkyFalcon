"""回放源：按数据集时间轴吐帧。设计：docs/02-tech-design/edge-pipeline.md §2.1。

M1 实现：读 sim/prerender.py 产物的分块 memmap（data/scenario_<preset>_c{k}.npy
+ meta.json），按墙钟节奏 × REPLAY_SPEED 吐帧；消息 ts 始终用数据集时间轴。
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class Frame:
    """一帧回放数据。ts 是数据集时间轴（不是墙钟），epoch ISO-8601 UTC。"""

    image: np.ndarray  # (H, W) uint8 视图（来自 memmap，只读使用）
    ts: str
    frame_id: int


class ReplaySource(Protocol):
    """回放源接口：M1 由合成场景实现；M1.5 由 Anti-UAV 数据集转换器实现。"""

    def frames(self) -> Iterator[Frame]:
        ...


def _parse_iso(ts: str) -> datetime:
    """contracts-v1 §2 的 UTC ISO-8601 → datetime（毫秒精度）。"""
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)  # noqa: UP017


def _format_iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def wall_of(ts_dataset: str, epoch_start_wall: float, epoch_start_ts: str,
            replay_speed: float = 1.0) -> float:
    """数据集时间 → 墙钟时间映射（延迟口径公式，evaluation-baseline §1.3）。

    epoch_start_wall：回放起点的墙钟（time.time()）。
    返回：该数据集时间戳对应的墙钟秒。
    """
    dt = (_parse_iso(ts_dataset) - _parse_iso(epoch_start_ts)).total_seconds()
    return epoch_start_wall + dt / replay_speed


class ChunkedReplaySource:
    """分块 memmap 回放源（M1）。

    pacing：按 REPLAY_SPEED 控制吐帧节奏（墙钟），帧内容/ts 来自数据集。
    pace_mode="sleep" 用于在线链路（实时节奏）；"fast" 全速吐帧（离线评测）。
    """

    def __init__(self, prefix: str | Path, replay_speed: float = 1.0,
                 pace_mode: str = "sleep") -> None:
        self.prefix = Path(prefix)
        self.replay_speed = max(replay_speed, 1e-6)
        self.pace_mode = pace_mode
        meta_path = self.prefix.parent / (self.prefix.name + "_meta.json")
        with open(meta_path, encoding="utf-8") as fh:
            self.meta = json.load(fh)
        self._chunks: dict[int, np.ndarray] = {}

    def _frame(self, fi: int) -> np.ndarray:
        cs = self.meta["chunk_size"]
        ck, off = divmod(fi, cs)
        if ck not in self._chunks:
            path = self.prefix.parent / f"{self.prefix.name}_c{ck}.npy"
            self._chunks.clear()  # 只驻留一个块（32 位内存约束）
            self._chunks[ck] = np.load(path, mmap_mode="r")
        return self._chunks[ck][off]

    def frames(self) -> Iterator[Frame]:
        import numpy as _np  # noqa: F401  (确保 numpy 已加载)

        from sim.render import EPOCH_START_S, iso_utc

        n = self.meta["n_frames"]
        fps = self.meta["fps"]
        t0_wall = time.time()
        for fi in range(n):
            if self.pace_mode == "sleep":
                target_wall = t0_wall + (fi / fps) / self.replay_speed
                now = time.time()
                if now < target_wall:
                    time.sleep(target_wall - now)
            img = self._frame(fi)
            ts = iso_utc(EPOCH_START_S + fi / fps)
            yield Frame(image=img, ts=ts, frame_id=fi)


__all__ = ["Frame", "ReplaySource", "ChunkedReplaySource", "wall_of",
           "_parse_iso", "_format_iso"]
