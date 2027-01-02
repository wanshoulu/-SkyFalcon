"""mot_metrics（IDF1/IDSW/MOTA，MOTChallenge 口径）守卫测试。

口径依据：docs/04-quality/evaluation-baseline.md §1.2 M4 增补。
守卫线：
- 完美跟踪 idf1/mota=1.0、idsw=0；
- 碎轨（同真值先后换假设 ID）idsw 计数、idf1 降级；
- 假轨（真值帧外/容差外）FP 计入 MOTA；
- 空输入不炸（全零口径）。
"""
import math

import pytest

from sim.metrics import mot_metrics


def _truth(positions):
    """构造逐帧真值：[(x, y), ...] 每帧单目标。"""
    return [[p] for p in positions]


def _track(tid, samples):
    return {"track_id": tid, "samples": samples}


class TestMotMetrics:
    def test_perfect_track(self):
        """完美单轨：idf1/mota = 1.0，零切换。"""
        truth = _truth([(100, 100), (101, 100), (102, 100)])
        tracks = [_track("T1", [(0, 100, 100), (1, 101, 100), (2, 102, 100)])]
        r = mot_metrics(truth, tracks)
        assert r["idf1"] == 1.0
        assert r["idsw"] == 0
        assert r["mota"] == 1.0
        assert r["fp"] == 0 and r["fn"] == 0
        assert r["precision"] == 1.0 and r["recall"] == 1.0

    def test_fragmentation_switch(self):
        """碎轨：同真值先后由 T1/T2 覆盖 → idsw=1、idf1 降级。"""
        truth = _truth([(100, 100), (101, 100), (102, 100), (103, 100)])
        tracks = [
            _track("T1", [(0, 100, 100), (1, 101, 100)]),
            _track("T2", [(2, 102, 100), (3, 103, 100)]),
        ]
        r = mot_metrics(truth, tracks)
        assert r["idsw"] == 1
        assert r["idf1"] == pytest.approx(0.5, abs=0.01)
        assert r["fn"] == 0  # 覆盖完整，无漏检
        assert r["mota"] == pytest.approx(1.0 - 1.0 / 4.0, abs=0.01)

    def test_false_track_fp(self):
        """假轨（容差外）样本帧计入 FP；真值漏检计入 FN。"""
        truth = _truth([(100, 100), (101, 100), (102, 100)])
        tracks = [
            _track("T1", [(0, 100, 100)]),          # 真轨但只覆盖帧 0
            _track("F1", [(0, 500, 500), (1, 501, 500), (2, 502, 500)]),  # 远处假轨
        ]
        r = mot_metrics(truth, tracks)
        assert r["fp"] == 3
        assert r["fn"] == 2  # 帧 1、2 真值无匹配
        assert r["mota"] == pytest.approx(1.0 - (3 + 2) / 3.0, abs=0.01)

    def test_hyp_beyond_truth_frames(self):
        """超出真值帧数的假轨样本计入 FP（帧序列扩展口径）。"""
        truth = _truth([(100, 100), (101, 100)])
        tracks = [_track("F1", [(5, 300, 300), (6, 301, 300), (7, 302, 300)])]
        r = mot_metrics(truth, tracks)
        assert r["fp"] == 3
        assert r["fn"] == 2
        assert r["idf1"] == 0.0

    def test_empty_inputs(self):
        """空真值 + 空输出：全零口径，不进入 NaN。"""
        r = mot_metrics([], [])
        assert r == {"idf1": 0.0, "idsw": 0, "mota": 0.0,
                     "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0}

    def test_gate_semantics(self):
        """容差边界：恰 tol_px 匹配、略超不匹配。"""
        truth = _truth([(100, 100)])
        exact = _track("E", [(0, 120, 100)])     # 距离 20 = tol_px → 匹配
        over = _track("O", [(0, 100, 120.5)])    # 距离 20.5 > tol_px → FP
        r = mot_metrics(truth, [exact])
        assert r["fn"] == 0 and r["fp"] == 0
        r2 = mot_metrics(truth, [over])
        assert r2["fp"] == 1 and r2["fn"] == 1
        assert not math.isnan(r2["idf1"])
