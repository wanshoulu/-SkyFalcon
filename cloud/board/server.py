"""空情大屏服务。设计：docs/02-tech-design/board.md；选型：ADR-005。

FastAPI + WebSocket + Canvas。M1 实现时延迟 import 第三方（M0 骨架零依赖）。
"""

from __future__ import annotations

RING_BUFFER_SECONDS = 30  # 新连接补放历史窗口（board.md §4）
STALE_FADE_S = 2.0        # last_update 超时淡化
STALE_REMOVE_S = 5.0      # 超时移除


def build_stats(lag_samples: list[float]) -> dict[str, float]:
    """延迟统计（P50/P95/P99）。评测口径采集点（board.md §5）。纯函数。"""
    if not lag_samples:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0, "n": 0}
    import math

    def pct(p: float) -> float:
        ordered = sorted(lag_samples)
        k = max(0, math.ceil(p / 100.0 * len(ordered)) - 1)
        return ordered[k]

    return {"p50": pct(50), "p95": pct(95), "p99": pct(99), "n": len(lag_samples)}
