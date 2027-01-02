"""指标计算唯一入口。口径：docs/04-quality/evaluation-baseline.md §1。

与文档一一对应，改口径先改文档。

M1 实现项：
- track_continuity(truth, tracks, tol_px=20) —— 帧级贪心最近邻一对一关联 + 逐帧覆盖占比
- e2e_latency_p95(samples) —— P95（含 REPLAY_SPEED 修正后的 lag）
- packet_loss(seq_total, seq_gaps) —— 丢包率
- pd_at_r / false_track_rate —— M2+ 生效（M1 合成场景像素口径占位）
- mot_metrics(truth, tracks, tol_px) —— M4 标准 MOT 口径（IDF1/IDSW/MOTA，
  evaluation-baseline §1.2 M4 增补；motmetrics = MOTChallenge 官方实现）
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


def mot_metrics(
    truth: list[list[tuple[float, float]] | None],
    tracks: list[dict],
    tol_px: float = 20.0,
) -> dict:
    """标准 MOT 指标（IDF1/IDSW/MOTA，MOTChallenge 口径）。

    输入与 track_continuity 同构（truth: 每帧真值位置列表，None=无；
    tracks: [{"track_id", "samples": [(fi, x, y)]}]）。口径（evaluation-baseline
    §1.2 M4 增补）：欧氏中心距离门限 tol_px（同连续率容差）；真值身份 =
    帧内位置索引；帧序列 = 真值长度与输出最大帧 +1 取大（假轨超出真值
    帧数的样本计入 FP——MOTA 的时间维度假目标量）。

    motmetrics 延迟导入的理由（区别于 R11）：本函数只在评测工具/单测路径
    调用，不在 e2e 延迟打点链上；避免给全部 e2e/远端环境强加 pandas 传递
    依赖（sim.metrics 被 m1/m2/m15 e2e import）。
    """
    try:
        import motmetrics as mm  # noqa: PLC0415
    except ImportError as exc:  # 明确报错：评测工具路径的可选依赖
        raise RuntimeError(
            "mot_metrics 需要 motmetrics（MIT，MOTChallenge 官方实现）："
            "pip install motmetrics（依赖登记 requirements-dev.txt）"
        ) from exc
    track_at: dict[int, dict[str, tuple[float, float]]] = defaultdict(dict)
    n_max_frame = len(truth)
    for t in tracks:
        for fi, x, y in t["samples"]:
            track_at[fi][t["track_id"]] = (x, y)
            n_max_frame = max(n_max_frame, fi + 1)
    if n_max_frame == 0:  # 无真值无输出：全零口径（不进入 NaN 报告）
        return {"idf1": 0.0, "idsw": 0, "mota": 0.0,
                "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0}
    # 假设 ID → 稳定整数（motmetrics 事件表内部按数值列转 float，
    # 字符串 track_id 需映射；帧间一致即可，映射顺序不影响指标）
    tid_int = {t["track_id"]: i for i, t in enumerate(tracks)}
    acc = mm.MOTAccumulator(auto_id=True)  # auto-id：逐帧顺序 update 不显式传 frameid
    for fi in range(n_max_frame):
        positions = (truth[fi] if fi < len(truth) else None) or []
        h_at = track_at.get(fi, {})
        # 距离矩阵（行=真值索引，列=假设）；> tol_px → nan（motmetrics
        # 语义：nan = 不可行配对，参与最优分配但不产生匹配）
        dists = []
        for gx, gy in positions:
            row = []
            for x, y in h_at.values():
                d = ((gx - x) ** 2 + (gy - y) ** 2) ** 0.5
                row.append(d if d <= tol_px else float("nan"))
            dists.append(row)
        acc.update(list(range(len(positions))),
                   [tid_int[h] for h in h_at], dists)
    mh = mm.metrics.create()
    row = mh.compute(acc, metrics=[
        "idf1", "num_switches", "mota", "num_false_positives", "num_misses",
        "precision", "recall"], name="").iloc[0]
    return {
        "idf1": round(float(row.idf1), 3),
        "idsw": int(row.num_switches),
        "mota": round(float(row.mota), 3),
        "fp": int(row.num_false_positives),
        "fn": int(row.num_misses),
        "precision": round(float(row.precision), 3),
        "recall": round(float(row.recall), 3),
    }


def packet_loss(seq_last: int, gaps: int) -> float:
    """丢包率 = gaps / seq_last（QoS1 应≈0，>1% 告警）。纯函数。"""
    if seq_last <= 0:
        return 0.0
    return gaps / seq_last
