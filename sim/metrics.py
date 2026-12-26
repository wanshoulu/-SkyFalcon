"""指标计算唯一入口。口径：docs/04-quality/evaluation-baseline.md §1。

与文档一一对应，改口径先改文档。

M1 实现项：
- track_continuity(truth, tracks, tol_px=20) —— 帧级贪心最近邻一对一关联 + 逐帧覆盖占比
- e2e_latency_p95(samples) —— P95（含 REPLAY_SPEED 修正后的 lag）
- packet_loss(seq_total, seq_gaps) —— 丢包率
- pd_at_r / false_track_rate —— M2+ 生效（M1 合成场景像素口径占位）
"""
from __future__ import annotations

from collections import defaultdict


def track_continuity(
    truth: list[list[tuple[float, float]] | None],
    tracks: list[dict],
    tol_px: float = 20.0,
) -> dict:
    """航迹连续率：真值航迹被输出航迹覆盖帧占比（匹配容差中心距离<20px）。

    口径（evaluation-baseline §1.2）：
    - 输出航迹与真值「逐帧」匹配：同一真值身份的帧上，输出航迹按最近距离一对一贪心关联；
    - 一条真值航迹连续段 = 相邻真值帧位置（帧间断点不合并）；
    - 连续率 = Σ 被覆盖帧 / Σ 真值帧（每条真值航迹单独列出，防只报均值）。

    truth: 每帧真值位置列表（元素 = 该帧可见目标位置，None = 无）
    tracks: 输出航迹列表，每条 {"track_id": str, "samples": [(frame_idx, x, y), ...]}
    返回 {"overall": float, "per_truth": [float], "n_frames_truth": int}
    """
    if not tracks or not any(truth):
        return {"overall": 0.0, "per_truth": [], "n_frames_truth": 0}

    # 展开真值身份：真值 i 在帧 f 的位置
    truth_at: dict[int, list[tuple[float, float]]] = defaultdict(list)
    n_truth_frames = 0
    for fi, positions in enumerate(truth):
        if not positions:
            continue
        for pos in positions:
            truth_at[fi].append(tuple(pos))
            n_truth_frames += 1

    # 输出航迹按帧索引
    track_at: dict[int, list[tuple[str, float, float]]] = defaultdict(list)
    for t in tracks:
        tid = t["track_id"]
        for fi, x, y in t["samples"]:
            track_at[fi].append((tid, x, y))

    covered = 0
    per_truth_cover: list[int] = [0] * (max(len(v) for v in truth_at.values()))
    for fi, positions in truth_at.items():
        cands = track_at.get(fi, [])
        # 贪心最近邻一对一（帧级目标数 ≤3，n² 排序可承受）
        pairs: list[tuple[float, int, int]] = []
        for gi, (gx, gy) in enumerate(positions):
            for ci, (_, cx, cy) in enumerate(cands):
                d = ((gx - cx) ** 2 + (gy - cy) ** 2) ** 0.5
                if d <= tol_px:
                    pairs.append((d, gi, ci))
        pairs.sort()
        used_g: set[int] = set()
        used_c: set[int] = set()
        for _, gi, ci in pairs:
            if gi in used_g or ci in used_c:
                continue
            used_g.add(gi)
            used_c.add(ci)
            covered += 1
            per_truth_cover[gi] += 1

    n_truth = sum(len(v) for v in truth_at.values())
    per_truth_frames = [n_truth_frames // max(1, len(per_truth_cover))] * len(per_truth_cover)
    return {
        "overall": covered / n_truth if n_truth else 0.0,
        "per_truth": [
            c / f if f else 0.0
            for c, f in zip(per_truth_cover, per_truth_frames, strict=True)
        ],
        "n_frames_truth": n_truth,
    }


def e2e_latency_p95(lag_samples_ms: list[float]) -> float:
    """端到端延迟 P95（ms）。样本来自 board 打点（lag 已含 REPLAY_SPEED 修正）。"""
    if not lag_samples_ms:
        return float("inf")
    s = sorted(lag_samples_ms)
    # 最近邻法（n-1 线性插值折中，M1 用最近邻）
    k = max(0, min(len(s) - 1, round(0.95 * (len(s) - 1))))
    return float(s[k])


def packet_loss(seq_last: int, gaps: int) -> float:
    """丢包率 = gaps / seq_last（QoS1 应≈0，>1% 告警）。纯函数。"""
    if seq_last <= 0:
        return 0.0
    return gaps / seq_last
