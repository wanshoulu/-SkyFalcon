"""指标计算唯一入口。口径：docs/04-quality/evaluation-baseline.md §1。

与文档一一对应，改口径先改文档。

M1 实现项：
- track_continuity(truth, tracks, tol_px=20) —— 匈牙利一对一关联 + 逐帧覆盖占比
- e2e_latency_p95(samples) —— P95（含 REPLAY_SPEED 修正后的 lag）
- packet_loss(seq_total, seq_gaps) —— 丢包率
"""

from __future__ import annotations


def track_continuity(truth: list, tracks: list, tol_px: float = 20.0) -> float:
    """航迹连续率：真值航迹被输出航迹覆盖帧占比（匹配容差中心距离<20px）。M1 实现。"""
    raise NotImplementedError("M1: hungarian matching + per-frame coverage")


def e2e_latency_p95(lag_samples_ms: list[float]) -> float:
    """端到端延迟 P95（ms）。样本来自 board 打点。M1 实现分位数。"""
    raise NotImplementedError("M1: percentile")


def packet_loss(seq_last: int, gaps: int) -> float:
    """丢包率 = gaps / seq_last（QoS1 应≈0，>1% 告警）。纯函数。"""
    if seq_last <= 0:
        return 0.0
    return gaps / seq_last
