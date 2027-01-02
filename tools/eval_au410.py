"""M1.5 真实数据集(Anti-UAV410)离线管线评测。

离线口径:检测→跟踪全管线直接跑在转换后的场景上(不经 MQTT/大屏),
计算与 sim/metrics.py 相同的航迹连续率(track_continuity)。用于:
1. 真实 IR 上验证管线基线(与合成场景对比);
2. OTA 参数网格(detect_sigma/min_area_px)寻优的评测入口。

用法:
    python tools/eval_au410.py data/scenario_au410_20190925_200320_1_8 [更多prefix...]
    python tools/eval_au410.py --grid   # 对默认场景做参数网格
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from edge.detect.detector import BlobDetector  # noqa: E402
from edge.detect.validator import SemanticValidator  # noqa: E402
from edge.track.tracker import IoUTracker  # noqa: E402
from sim.metrics import mot_metrics, track_continuity  # noqa: E402
from sim.prerender import CHUNK_FRAMES  # noqa: E402


def run_pipeline(prefix: Path, detect_sigma: float = 3.0,
                 min_area_px: int = 4, tol_px: float = 20.0,
                 min_confirm_speed_px: float = 0.0,
                 coast_frames: int = 8,
                 merge_dist_px: float = 0.0,
                 semantic_thr: float = 0.0) -> dict:
    """在单个场景上跑检测→跟踪,返回连续率(Pd@R 口径) + false-track 统计。

    false_track:输出航迹在容差内从未命中任何真值点的航迹(纯杂波轨)。
    FAR/hour = false_tracks / 段时长(数据集时间轴) × 3600。
    假目标率 = false_tracks / n_out_tracks(M4「野外假目标率<10%」量纲,
    evaluation-baseline §1.1)。Pd@R 像素分档:视场中心为原点、半径 1/3 三档
    (au410 无距离真值的数据集预演口径,含跟踪确认延迟)。
    """
    stem = prefix.name
    meta = json.loads((prefix.parent / (stem + "_meta.json")).read_text("utf-8"))
    truth = np.load(prefix.parent / (stem + "_truth.npy"))
    det = BlobDetector(detect_sigma=detect_sigma, min_area_px=min_area_px)
    trk = IoUTracker(min_confirm_speed_px=min_confirm_speed_px,
                     coast_frames=coast_frames, merge_dist_px=merge_dist_px)

    tracks_out: dict[str, list[tuple[int, float, float]]] = {}
    for fi in range(meta["n_frames"]):
        ck, off = divmod(fi, CHUNK_FRAMES)
        frame = np.load(prefix.parent / f"{stem}_c{ck}.npy", mmap_mode="r")[off]
        dets = det.detect(frame)
        if semantic_thr > 0.0:  # M4 路线②：候选级语义过滤（默认关）
            dets = SemanticValidator().filter(frame, dets, semantic_thr)
        tracks = trk.update(dets)
        from edge.track.tracker import TrackStatus  # noqa: PLC0415
        for t in tracks:
            if t.status in (TrackStatus.CONFIRMED, TrackStatus.COASTING):
                cx = t.bbox[0] + t.bbox[2] / 2
                cy = t.bbox[1] + t.bbox[3] / 2
                tracks_out.setdefault(str(t.track_id), []).append((fi, cx, cy))

    out = [{"track_id": k, "samples": v} for k, v in tracks_out.items()]
    truth_list = [[(float(r[0]), float(r[1]))] if r[2] else [] for r in truth[:, 0, :]]
    cont = track_continuity(truth_list, out, tol_px=tol_px)
    # 标准 MOT 口径（IDF1/IDSW/MOTA，MOTChallenge；evaluation-baseline §1.2 M4 增补）
    mot = mot_metrics(truth_list, out, tol_px=tol_px)

    # false-track:逐航迹统计容差内命中真值的样本数
    false_tracks = 0
    hit_ratio: dict[str, float] = {}
    for t in out:
        hits = 0
        for fi, x, y in t["samples"]:
            positions = truth_list[fi] if fi < len(truth_list) else []
            if any(((gx - x) ** 2 + (gy - y) ** 2) ** 0.5 <= tol_px
                   for gx, gy in positions):
                hits += 1
        ratio = hits / len(t["samples"]) if t["samples"] else 0.0
        hit_ratio[t["track_id"]] = ratio
        if hits == 0:
            false_tracks += 1

    dur_h = meta["n_frames"] / meta["fps"] / 3600.0

    # Pd@R 像素分档(evaluation-baseline §1.1:视场中心为原点,半径 1/3 档)
    frame0 = np.load(prefix.parent / f"{stem}_c0.npy", mmap_mode="r")
    cx0, cy0 = frame0.shape[2] / 2.0, frame0.shape[1] / 2.0
    r_max = math.hypot(cx0, cy0)
    edges = (0.0, r_max / 3.0, 2.0 * r_max / 3.0, r_max + 1e-9)
    out_by_frame: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for t in out:
        for fi, x, y in t["samples"]:
            out_by_frame[fi].append((x, y))
    bin_tot = [0, 0, 0]
    bin_hit = [0, 0, 0]
    for fi in range(meta["n_frames"]):
        for gx, gy, pres in truth[fi]:
            if not pres:
                continue
            d = math.hypot(gx - cx0, gy - cy0)
            for bi in range(3):
                if edges[bi] <= d < edges[bi + 1]:
                    bin_tot[bi] += 1
                    if any(math.hypot(x - gx, y - gy) <= tol_px
                           for x, y in out_by_frame.get(fi, [])):
                        bin_hit[bi] += 1
                    break
    bin_names = ("near", "mid", "far")
    pd_at_r = {bin_names[bi]:
               {"pd": round(bin_hit[bi] / bin_tot[bi], 3) if bin_tot[bi] else None,
                "n_truth": bin_tot[bi]}
               for bi in range(3)}

    # 假/真航迹寿命分离度诊断（M4 假目标率优化的依据）
    fl = [len(t["samples"]) for t in out if hit_ratio[t["track_id"]] == 0]
    ml = [len(t["samples"]) for t in out if hit_ratio[t["track_id"]] > 0]

    def _spd(samples: list[tuple[int, float, float]]) -> float:
        """航迹出生以来平均速度（净位移/样本数，与 tracker 口径一致）。"""
        if len(samples) < 2:
            return 0.0
        ( _, x0, y0) = samples[0]
        (_, x1, y1) = samples[-1]
        return math.hypot(x1 - x0, y1 - y0) / (len(samples) - 1)

    fs = sorted(_spd(t["samples"]) for t in out if hit_ratio[t["track_id"]] == 0)
    ms = sorted(_spd(t["samples"]) for t in out if hit_ratio[t["track_id"]] > 0)

    def _q(v: list[float], p: float) -> float | None:
        return round(float(np.percentile(v, p)), 3) if v else None

    return {
        "prefix": str(prefix),
        "segment": meta.get("segment", stem),
        "params": {"detect_sigma": detect_sigma,
                   "min_area_px": min_area_px,
                   "min_confirm_speed_px": min_confirm_speed_px},
        "n_frames": meta["n_frames"],
        "presence": int(truth[:, :, 2].sum()),
        "continuity": cont["overall"],
        "mot": mot,
        "n_out_tracks": len(tracks_out),
        "false_tracks": false_tracks,
        "false_tracks_per_hour": round(false_tracks / dur_h, 1) if dur_h else None,
        "false_track_ratio": round(false_tracks / len(out), 3) if out else None,
        "pd_at_r_bins": pd_at_r,
        "life_diag": {
            "false_p50": float(np.percentile(fl, 50)) if fl else None,
            "false_max": int(max(fl)) if fl else None,
            "matched_p50": float(np.percentile(ml, 50)) if ml else None,
            "matched_min": int(min(ml)) if ml else None,
        },
        "speed_diag": {
            "false_p10_p50_p90": [_q(fs, 10), _q(fs, 50), _q(fs, 90)],
            "matched_p10_p50_p90": [_q(ms, 10), _q(ms, 50), _q(ms, 90)],
        },
        "n_matched_tracks": sum(1 for r in hit_ratio.values() if r > 0),
        "out_track_samples": int(sum(len(v) for v in tracks_out.values())),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("prefixes", nargs="*", type=Path)
    ap.add_argument("--out", type=Path, default=None, help="结果 JSON 落盘路径")
    ap.add_argument("--detect-sigma", type=float, default=3.0,
                    help="BlobDetector z 分数阈值(标定基线 2.2)")
    ap.add_argument("--min-area-px", type=int, default=4,
                    help="最小连通域面积")
    ap.add_argument("--min-confirm-speed-px", type=float, default=0.0,
                    help="静态杂波抑制速度门限(px/帧,au410 校准 0.8)")
    ap.add_argument("--semantic-thr", type=float, default=0.0,
                    help="M4 路线②语义过滤门限(0=关,基线 0.2)")
    args = ap.parse_args()

    results = []
    for p in args.prefixes:
        r = run_pipeline(p, detect_sigma=args.detect_sigma,
                         min_area_px=args.min_area_px,
                         min_confirm_speed_px=args.min_confirm_speed_px,
                         semantic_thr=args.semantic_thr)
        print(json.dumps(r, ensure_ascii=False))
        results.append(r)

    if args.out and results:
        Path(args.out).write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
