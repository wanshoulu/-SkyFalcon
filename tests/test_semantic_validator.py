"""语义验证器（M4 路线②）守卫单测。

权重质量由 tools/train_semantic.py 的 LOO 守卫线（AUC<0.85 拒绝写
权重）在训练时保证；此处守卫：权重文件 schema / 特征有限性 /
过滤机械行为（用手写权重构造确定性行为，不依赖训练分布）。
"""

import numpy as np
import pytest

from edge.detect.detector import Detection
from edge.detect.validator import FEAT_NAMES, SemanticValidator, feats


def test_shipped_weights_load_and_match_schema() -> None:
    """随库权重可加载且维度与 FEAT_NAMES 一致。"""
    v = SemanticValidator()  # 读 edge/detect/semantic_lr.json
    assert len(v.mu) == len(v.sd) == len(v.w) == len(FEAT_NAMES)
    assert np.isfinite(v.mu).all() and np.isfinite(v.w).all()
    assert v.meta["version"] == 1
    assert v.meta["loo_auc"] >= 0.85  # 训练守卫线


@pytest.mark.parametrize("w,h,x,y", [(8, 8, 0, 0), (20, 5, 60, 50),
                                     (3, 3, 61, 59), (1, 1, 63, 63)])
def test_feats_finite_on_synthetic_frames(w: int, h: int, x: int, y: int) -> None:
    """贴边/极小 bbox 的特征全有限（无 NaN 毒化 LR）。"""
    rng = np.random.default_rng(7)
    frame = rng.uniform(50, 60, size=(64, 64)).astype(np.float32)
    frame[20:22, 20:22] = 255.0  # 亮点
    f = feats(frame, (float(x), float(y), float(w), float(h)))
    assert f.shape == (len(FEAT_NAMES),)
    assert np.isfinite(f).all(), f"特征含非有限值: {f}"


def _validator_on_snr() -> SemanticValidator:
    """手写权重：score 只由 snr（idx 6）驱动——构造确定性行为。"""
    n = len(FEAT_NAMES)
    w = [0.0] * n
    w[6] = 20.0  # sigmoid(20*snr)：平坦→0.5，强峰→≈1
    return SemanticValidator.from_dict(
        {"version": 1, "mu": [0.0] * n, "sd": [1.0] * n, "w": w, "b": 0.0})


def test_filter_keeps_sharp_drops_flat() -> None:
    """thr 过滤：强峰候选保留、平坦候选丢弃。"""
    frame = np.full((64, 64), 50.0, dtype=np.float32)
    frame[30:33, 30:33] = 200.0  # 锐亮点（无人机截面形态）
    sharp = Detection(bbox=(28.0, 28.0, 8.0, 8.0), conf=0.9)
    flat = Detection(bbox=(8.0, 8.0, 12.0, 12.0), conf=0.9)  # 平坦背景
    v = _validator_on_snr()
    kept = v.filter(frame, [sharp, flat], thr=0.9)
    assert [d.bbox for d in kept] == [sharp.bbox]


def test_filter_thr_zero_keeps_all() -> None:
    """thr=0 全保留（关闭语义过滤的机械保证）。"""
    frame = np.full((64, 64), 50.0, dtype=np.float32)
    dets = [Detection(bbox=(float(i * 10), 10.0, 6.0, 6.0), conf=0.9)
            for i in range(4)]
    assert len(SemanticValidator().filter(frame, dets, 0.0)) == 4


def test_score_deterministic_and_bounded() -> None:
    """同一 patch 打分确定且在 [0,1]（在线管线幂等前提）。"""
    rng = np.random.default_rng(3)
    frame = rng.uniform(50, 60, size=(64, 64)).astype(np.float32)
    v = SemanticValidator()  # 随库权重
    bbox = (20.0, 20.0, 8.0, 6.0)
    s1, s2 = v.score(frame, bbox), v.score(frame, bbox)
    assert s1 == s2
    assert 0.0 <= s1 <= 1.0
