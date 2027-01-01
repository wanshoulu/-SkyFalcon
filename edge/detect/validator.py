"""语义验证器（M4 路线②）：blob 候选级「无人机/非无人机」二分类。

cascade 架构（业界反无人机标准两级形态：红外粗测 → 算法确认）：
BlobDetector 出候选（M0-M3 管线不动）→ 本模块对候选 patch 打分
P(drone)，低于阈值者在进 tracker 前被丢弃，治理假目标率。

模型：10 维形态学特征 + 线性 logistic regression（无深度学习依赖，
推理为一次点积）。特征口径：候选 bbox 外扩 50% 的 patch 统计量
（尺寸/对比度/熵/负梯度——真无人机小而锐、假候选大而弥散）。

训练数据与权重：au410 5 段（anti-uav410, cc-by-nc-4.0），由
tools/train_semantic.py 产出 edge/detect/semantic_lr.json；LOO
（留一段交叉验证）AUC 0.931 / 真候选保留 0.947 / 假候选滤除 0.661。
口径局限：单目标真值数据集，其他真实移动物全计为负样本，权重
的绝对分数语义受此污染；真实场地部署前需再标注微调。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from edge.detect.detector import Detection

FEAT_NAMES = ("area", "w", "h", "aspect", "max", "peak_med", "snr",
               "entropy", "neg_grad", "bright_frac")
# 训练时负梯度已内建（假候选纹理更高——AUC 0.208 反向）。
_N_FEATS = 10
_WEIGHTS_PATH = Path(__file__).parent / "semantic_lr.json"


def feats(frame: np.ndarray, bbox: tuple[float, float, float, float]) -> np.ndarray:
    """候选 patch 的 10 维形态学特征（训练/推理同源，勿单边修改）。

    frame: 2D 灰度帧；bbox: (x, y, w, h)。
    """
    x, y, w, h = bbox
    img_h, img_w = frame.shape
    ex, ey = int(w * 0.5), int(h * 0.5)
    x0, y0 = max(0, int(x - ex)), max(0, int(y - ey))
    x1 = min(img_w, int(x + w + ex))
    y1 = min(img_h, int(y + h + ey))
    p = frame[y0:y1, x0:x1].astype(np.float64)
    out = np.zeros(_N_FEATS)
    if p.size < 2 or p.shape[0] < 1 or p.shape[1] < 1:
        return out
    med = float(np.median(p))
    mx = float(p.max())
    std = float(p.std()) + 1e-6
    hist, _ = np.histogram(p, bins=16)
    pr = hist / p.size + 1e-12
    ent = float(-(pr * np.log2(pr)).sum())
    gx = float(np.abs(np.diff(p, axis=1)).mean()) if p.shape[1] > 1 else 0.0
    gy = float(np.abs(np.diff(p, axis=0)).mean()) if p.shape[0] > 1 else 0.0
    out[:] = [float(w * h), float(w), float(h), float(w / (h + 1e-6)),
              mx, mx - med, (mx - med) / std, ent / 4.0,
              -(gx + gy) / 2.0, float((p > med + 3 * std).mean())]
    return out


class SemanticValidator:
    """候选级语义打分与过滤。权重由 tools/train_semantic.py 训练产出。"""

    def __init__(self, weights: dict | None = None) -> None:
        if weights is None:
            weights = json.loads(_WEIGHTS_PATH.read_text("utf-8"))
        if weights.get("version") != 1:
            raise ValueError(f"不支持的权重版本: {weights.get('version')!r}")
        self.mu = np.asarray(weights["mu"], dtype=np.float64)
        self.sd = np.asarray(weights["sd"], dtype=np.float64)
        self.w = np.asarray(weights["w"], dtype=np.float64)
        self.b = float(weights["b"])
        n = len(FEAT_NAMES)
        if not (len(self.mu) == len(self.sd) == len(self.w) == n):
            raise ValueError("权重维度与 FEAT_NAMES 不一致")
        self.meta = weights

    @classmethod
    def from_dict(cls, weights: dict) -> SemanticValidator:
        return cls(weights)

    def score(self, frame: np.ndarray, bbox: tuple[float, float, float, float]) -> float:
        """P(drone|patch)∈[0,1]：z-score 标准化 + 线性 logistic。"""
        z = (feats(frame, bbox) - self.mu) / self.sd
        return float(1.0 / (1.0 + np.exp(-(float(z @ self.w) + self.b))))

    def filter(self, frame: np.ndarray, dets: list[Detection],
               thr: float) -> list[Detection]:
        """保留 score≥thr 的候选（semantic_thr=0 时由调用方不启用）。"""
        return [d for d in dets if self.score(frame, d.bbox) >= thr]
