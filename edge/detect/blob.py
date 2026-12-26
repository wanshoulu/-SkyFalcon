"""亮点检测（经典 CV）。设计：docs/02-tech-design/edge-pipeline.md §2.2。

M1 实现：时间最小值背景 + 单侧 k·σ 阈值 → 连通域（两遍扫描+union-find，
行内段向量化）→ 尺寸/填充率过滤。

背景 = min(bg, frame) 逐像素时间最小值，加偏置补偿噪声下偏
（E[min_N] ≈ μ − σ·sqrt(2·ln N)）。移动目标离开后背景立即恢复，
无鬼影；椒盐杂波（稀疏）不影响 min。σ 由相邻帧差分 MAD 鲁棒估计。
"""

from __future__ import annotations

import numpy as np

from edge.detect.detector import Detection


def _find(parent: list[int], x: int) -> int:
    """union-find 路径压缩。"""
    root = x
    while parent[root] != root:
        root = parent[root]
    while parent[x] != root:
        parent[x], x = root, parent[x]
    return root


class BlobDetector:
    """时间最小值背景差分亮点检测（纯 numpy）。

    ADR-002：经典 CV 占位；YOLOv8n/v11n 换装口——同接口替换实现即可。
    miss_rate 随机丢检是评测难度参数注入点（evaluation-baseline §2）。
    """

    def __init__(self, miss_rate: float = 0.0, detect_sigma: float = 3.0,
                 min_blob_px: int = 3, max_blob_px: int = 1200,
                 min_size_px: int = 4, bg_frames: int = 10) -> None:
        self.miss_rate = miss_rate
        self.detect_sigma = detect_sigma
        self.min_blob_px = min_blob_px
        self.max_blob_px = max_blob_px
        self.min_size_px = min_size_px  # bbox 短边下限（滤单像素杂波）
        self.bg_frames = bg_frames      # min 有效样本数上限（偏置补偿用）
        self._bg_min: np.ndarray | None = None  # 逐像素时间最小值
        self._sigma: float | None = None
        self._prev_frame: np.ndarray | None = None
        self._rng = np.random.default_rng(1234)

    # ---- 噪声 σ 鲁棒估计 -------------------------------------------------

    def _update_sigma(self, frame: np.ndarray) -> None:
        """相邻帧差分 MAD → σ（差分方差 ×2，MAD×1.4826=σ）。

        目标/杂波像素占比 <1%，中值不受影响。
        """
        if self._prev_frame is None:
            self._prev_frame = frame.copy()
            return
        d = frame - self._prev_frame
        self._prev_frame = frame.copy()
        mad = float(np.median(np.abs(d - np.median(d))))
        if mad <= 0:
            return
        sigma_d = 1.4826 * mad
        s = sigma_d / np.sqrt(2.0)
        # 平滑估计（首帧取值，之后 EMA 收敛）
        self._sigma = s if self._sigma is None else 0.9 * self._sigma + 0.1 * s

    # ---- 连通域（两遍扫描 + union-find） --------------------------------

    def _connected(self, mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
        """二值掩码 → 连通域列表 [(x0, y0, w, h, area)]（8 邻接）。

        两遍扫描 + union-find：行内连续段向量化（np.diff），行间 8 邻接
        用有序段列表线性合并。O(H·W) 但像素级循环极少（每段一次 Python 步）。
        """
        h, w = mask.shape
        labels = np.zeros((h, w), dtype=np.int32)  # 0=背景
        parent = [0]
        prev_row: list[tuple[int, int, int]] = []  # (start, end, label)
        for y in range(h):
            row = mask[y]
            if not row.any():
                prev_row = []
                continue
            d = np.diff(np.concatenate(([0], row.view(np.int8), [0])).astype(np.int8))
            starts = np.nonzero(d == 1)[0]
            ends = np.nonzero(d == -1)[0] - 1
            cur_row: list[tuple[int, int, int]] = []
            pi = 0
            for s, e in zip(starts.tolist(), ends.tolist(), strict=True):
                while pi < len(prev_row) and prev_row[pi][1] < s - 1:
                    pi += 1
                pj = pi
                lab = 0
                while pj < len(prev_row) and prev_row[pj][0] <= e + 1:
                    pl = prev_row[pj][2]
                    if lab == 0:
                        lab = pl
                    elif lab != pl:
                        ra, rb = _find(parent, lab), _find(parent, pl)
                        if ra != rb:
                            parent[max(ra, rb)] = min(ra, rb)
                    pj += 1
                if lab == 0:
                    parent.append(len(parent))
                    lab = len(parent) - 1
                labels[y, s:e + 1] = lab
                cur_row.append((s, e, lab))
            prev_row = cur_row

        # 第二遍：根标签聚合 bbox/面积
        if len(parent) <= 1:
            return []
        roots = np.array([_find(parent, i) for i in range(len(parent))], dtype=np.int32)
        lab2d = roots[labels]
        ys, xs = np.nonzero(labels)
        if ys.size == 0:
            return []
        lab_sel = lab2d[ys, xs]
        order = np.argsort(lab_sel, kind="stable")
        ys_s, xs_s, lab_s = ys[order], xs[order], lab_sel[order]
        uniq = np.unique(lab_s)
        boxes: list[tuple[int, int, int, int, int]] = []
        for u in uniq.tolist():
            lo = np.searchsorted(lab_s, u, side="left")
            hi = np.searchsorted(lab_s, u, side="right")
            yy = ys_s[lo:hi]
            xx = xs_s[lo:hi]
            boxes.append((int(xx.min()), int(yy.min()),
                          int(xx.max() - xx.min() + 1),
                          int(yy.max() - yy.min() + 1),
                          int(hi - lo)))
        return boxes

    # ---- 主入口 ---------------------------------------------------------

    def detect(self, frame: np.ndarray) -> list[Detection]:
        """frame: np.ndarray 灰度帧（float 或 uint8）→ 检测列表。"""
        if frame.dtype != np.float32:
            frame = frame.astype(np.float32)

        # σ 估计（前几帧收敛）
        self._update_sigma(frame)
        if self._sigma is None:
            self._bg_min = frame.copy()
            return []

        # 背景更新：时间最小值（目标/杂波亮像素天然不进 min）
        if self._bg_min is None:
            self._bg_min = frame.copy()
        else:
            np.minimum(self._bg_min, frame, out=self._bg_min)

        # min 的噪声下偏补偿：E[min_N] ≈ μ − σ·sqrt(2 ln N)（N 截断 bg_frames）
        n_eff = min(self.bg_frames, 64)
        offset = self._sigma * np.sqrt(2.0 * np.log(max(2, n_eff)))
        bg = self._bg_min + 0.8 * offset  # 0.8 折衷：偏保守（背景略高）

        # 单侧差分：只找亮目标
        diff = frame - bg
        thresh = self.detect_sigma * self._sigma
        mask = diff > thresh
        if not mask.any():
            return []
        boxes = self._connected(mask)
        detections: list[Detection] = []
        for x, y, bw, bh, area in boxes:
            if not (self.min_blob_px <= area <= self.max_blob_px):
                continue
            # bbox 短边过滤：高斯亮斑 ≥ min_size_px；单像素椒盐杂波 1-3px
            if min(bw, bh) < self.min_size_px:
                continue
            # 填充率过滤：高斯亮斑 area/bbox ≥ 0.45，杂波随机点 ~0.2
            fill = area / (bw * bh)
            if fill < 0.40:
                continue
            # conf：与阈值的超出比例（0.3-1.0 区间化）
            cy = slice(y, y + bh)
            cx = slice(x, x + bw)
            peak = float(diff[cy, cx].max())
            conf = min(1.0, max(0.3, 0.3 + 0.7 * (peak - thresh) / (2.5 * thresh)))
            if self._rng.random() < self.miss_rate:
                continue  # 难度注入：模拟漏检
            detections.append(Detection(bbox=(float(x), float(y), float(bw), float(bh)),
                                        conf=round(conf, 3)))
        return detections


__all__ = ["BlobDetector", "Detection"]
