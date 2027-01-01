#!/usr/bin/env python
"""训练语义验证器（M4 路线②）：候选级 LR 权重产出 + LOO 质量守卫。

用法:
    python tools/train_semantic.py            # LOO 报告 + 写权重
    python tools/train_semantic.py --dry-run # 只报告不落盘

产出: edge/detect/semantic_lr.json（version 1）。
质量守卫: LOO 平均 AUC < 0.85 时拒绝写权重（防退化权重进库）。
数据: data/scenario_au410_*（anti-uav410, cc-by-nc-4.0）——单目标真值
口径，负样本含其他真实移动物（详见 edge/detect/validator.py 模块注）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from edge.detect.detector import BlobDetector  # noqa: E402
from edge.detect.validator import FEAT_NAMES, feats  # noqa: E402
from sim.prerender import CHUNK_FRAMES  # noqa: E402

REG = 1e-2
TOL_PX = 20.0
RECALL_QUANTILE = 0.03  # 阈值取训练折正样本 3% 分位（保真优先）


def load_seg(prefix: Path) -> tuple[np.ndarray, np.ndarray]:
    stem = prefix.name
    meta = json.loads((prefix.parent / (stem + "_meta.json")).read_text("utf-8"))
    truth = np.load(prefix.parent / (stem + "_truth.npy"))
    det = BlobDetector(detect_sigma=3.0, min_area_px=4)
    x_rows: list[list[float]] = []
    ys: list[int] = []
    for fi in range(meta["n_frames"]):
        ck, off = divmod(fi, CHUNK_FRAMES)
        frame = np.load(prefix.parent / f"{stem}_c{ck}.npy", mmap_mode="r")[off]
        tx, ty, vis = truth[fi, 0]
        for d in det.detect(frame):
            x_rows.append(feats(frame, d.bbox))
            cx = d.bbox[0] + d.bbox[2] / 2
            cy = d.bbox[1] + d.bbox[3] / 2
            ys.append(1 if vis and ((cx - tx) ** 2 + (cy - ty) ** 2) ** 0.5 < TOL_PX
                      else 0)
    return np.asarray(x_rows), np.asarray(ys)


def auc(pos: np.ndarray, neg: np.ndarray) -> float:
    allv = np.concatenate([pos, neg])
    order = np.argsort(allv)
    sv = allv[order]
    ranks = np.empty(len(allv))
    i = 0
    while i < len(sv):
        j = i
        while j + 1 < len(sv) and sv[j + 1] == sv[i]:
            j += 1
        ranks[order[i:j + 1]] = (i + j + 2) / 2.0
        i = j + 1
    r_sum = ranks[:len(pos)].sum()
    return float((r_sum - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def fit_lr(xa: np.ndarray, y: np.ndarray, reg: float = REG):
    mu, sd = xa.mean(0), xa.std(0) + 1e-9
    zs = (xa - mu) / sd

    def nll(p):
        z = zs @ p[:-1] + p[-1]
        return (float(np.logaddexp(0, z).sum() - (y * z).sum())
                + reg * float(p[:-1] @ p[:-1]) / 2)

    def grad(p):
        r = 1.0 / (1.0 + np.exp(-(zs @ p[:-1] + p[-1]))) - y
        return np.concatenate([zs.T @ r + reg * p[:-1], [r.sum()]])

    res = minimize(nll, np.zeros(zs.shape[1] + 1), jac=grad, method="L-BFGS-B")
    return res.x, mu, sd


def apply(params, xa: np.ndarray) -> np.ndarray:
    theta, mu, sd = params
    zs = (xa - mu) / sd
    return 1.0 / (1.0 + np.exp(-(zs @ theta[:-1] + theta[-1])))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    segs = sorted((ROOT / "data").glob("scenario_au410_*_meta.json"))
    prefixes = [p.with_name(p.name[:-len("_meta.json")]) for p in segs]
    if not prefixes:
        print("未找到 data/scenario_au410_* 段", file=sys.stderr)
        return 1
    data = [load_seg(p) for p in prefixes]
    print("segments:", [(p.name[-8:], len(x[1]), int(x[1].sum()))
                        for p, x in zip(prefixes, data, strict=True)])

    aucs, recs, flts = [], [], []
    for k in range(len(data)):
        xa_te, yte = data[k]
        xa_tr = np.concatenate([data[i][0] for i in range(len(data)) if i != k])
        ytr = np.concatenate([data[i][1] for i in range(len(data)) if i != k])
        params = fit_lr(xa_tr, ytr)
        p = apply(params, xa_te)
        ptr = apply(params, xa_tr)
        thr = float(np.quantile(ptr[ytr == 1], RECALL_QUANTILE))
        aucs.append(auc(p[yte == 1], p[yte == 0]))
        recs.append(float((p[yte == 1] >= thr).mean()))
        flts.append(float((p[yte == 0] < thr).mean()))
        print(f"  LOO {prefixes[k].name[-8:]}: AUC={aucs[-1]:.3f} "
              f"recall={recs[-1]:.3f} false_filter={flts[-1]:.3f}")
    m_auc = float(np.mean(aucs))
    m_rec = float(np.mean(recs))
    m_flt = float(np.mean(flts))
    print(f"MEAN: AUC={m_auc:.3f} recall={m_rec:.3f} false_filter={m_flt:.3f}")

    if m_auc < 0.85:
        print(f"LOO AUC {m_auc:.3f} < 0.85 守卫线，拒绝写权重", file=sys.stderr)
        return 2

    xa = np.concatenate([d[0] for d in data])
    y = np.concatenate([d[1] for d in data])
    theta, mu, sd = fit_lr(xa, y)
    weights = {"version": 1,
               "feats": list(FEAT_NAMES),
               "mu": [float(v) for v in mu], "sd": [float(v) for v in sd],
               "w": [float(v) for v in theta[:-1]], "b": float(theta[-1]),
               "loo_auc": m_auc, "loo_recall": m_rec,
               "loo_false_filter": m_flt,
               "trained_on": "au410 5 segments (anti-uav410, cc-by-nc-4.0)",
               "recall_quantile": RECALL_QUANTILE}
    if args.dry_run:
        print("dry-run: 权重未落盘")
    else:
        out = ROOT / "edge" / "detect" / "semantic_lr.json"
        out.write_text(json.dumps(weights, indent=1), "utf-8")
        print(f"权重已写入 {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
