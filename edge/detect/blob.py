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
                 min_size_px: int = 4, bg_frames: int = 10,
                 bg_refresh_frames: int = 300) -> None:
        self.miss_rate = miss_rate
        self.detect_sigma = detect_sigma
        self.min_blob_px = min_blob_px
        self.max_blob_px = max_blob_px
        self.min_size_px = min_size_px  # bbox 短边下限（滤单像素杂波）
        self.bg_frames = bg_frames      # min 有效样本数上限（偏置补偿用）
        self.bg_refresh_frames = bg_refresh_frames  # min 背景周期重建（防持续下探）
        self._bg_min: np.ndarray | None = None  # 逐像素时间最小值
        self._sigma: float | None = None
        self._prev_frame: np.ndarray | None = None
        self._frame_count = 0
        self._rng = np.random.default_rng(1234)

    # ---- 噪声 σ 鲁棒估计 -------------------------------------------------

    def _update_sigma(self, frame: np.ndarray) -> None:
        """相邻帧差分 MAD → σ（差分方差 ×2，MAD×1.4826=σ）。

        目标/杂波像素占比 <1%，中值不受影响。
        性能：全图 median ~20ms（480p）→ 随机子采样（2048 px）<0.5ms。
        """
        if self._prev_frame is None:
            self._prev_frame = frame.copy()
            return
        d = frame - self._prev_frame
        self._prev_frame = frame.copy()
        # 子采样 MAD（2048 个随机像素；σ 噪声估计无需全图）
        idx = self._rng.integers(0, d.size, 2048)
        sample = d.ravel()[idx]
        med = float(np.median(sample))
        mad = float(np.median(np.abs(sample - med)))
        if mad <= 0:
            return
        sigma_d = 1.4826 * mad
        s = sigma_d / np.sqrt(2.0)
        # 平滑估计（首帧取值，之后 EMA 收敛）
        self._sigma = s if self._sigma is None else 0.9 * self._sigma + 0.1 * s

    # ---- 连通域（两遍扫描 + union-find） --------------------------------

    def _connected(self, mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
        """二值掩码 → 连通域列表 [(x0, y0, w, h, area)]（8 邻接）。

        全向量化段提取（ravel 流 diff，无 pad/concat 分配）+ 段级
        union-find + 段循环内聚合（无第二遍全图 nonzero）。
        跨行伪段（ravel 流把行尾/下行头连起来）按「头尾不同行」丢弃：
        8 邻接下 (y,w-1) 与 (y+1,0) 不相邻，合并是错的；噪声同时点亮
        相邻行列边界的概率 <1e-4/帧。
        """
        h, w = mask.shape
        if h == 0 or w == 0:
            return []
        row8 = mask.view(np.int8) if mask.dtype == bool else mask.astype(np.int8)
        flat = row8.ravel()
        d = np.diff(flat)
        # 行边界断开：ravel 流把 (y,w-1) 与 (y+1,0) 视为连续，8 邻接下
        # 它们不相邻。跨行连续处注入边沿：行尾加 -1（段结束）、
        # 下行头加 +1（新段头），各归各行。
        if h > 1:
            rb = np.arange(w - 1, flat.size - 1, w)  # d 索引（flat[i+1]=下行头）
            both = (flat[rb] == 1) & (flat[rb + 1] == 1)
            if both.any():
                d[rb[both]] = -1
                # 下行头边沿：rb+1 处 flat=1 但 d 无 +1（原为 0）
                s_extra = np.sort(rb[both] + 1)
                s_pos = np.nonzero(d == 1)[0] + 1  # 段头全局像素位置
                s_pos = np.sort(np.concatenate((s_pos, s_extra)))
            else:
                s_pos = np.nonzero(d == 1)[0] + 1
        else:
            s_pos = np.nonzero(d == 1)[0] + 1
        e_pos = np.nonzero(d == -1)[0]     # 段尾全局像素位置
        # 首尾像素边沿补全（flat 无 pad）
        if flat[0]:
            s_pos = np.concatenate(([0], s_pos))
        if flat[-1]:
            e_pos = np.concatenate((e_pos, [d.size]))
        if s_pos.size == 0:
            return []
        # 行/列换算 + 跨行残段保护（断开后不应存在；防御性丢弃）
        seg_y, seg_s = np.divmod(s_pos, w)
        seg_e = e_pos[:s_pos.size] % w
        same_row = (e_pos[:s_pos.size] // w) == seg_y
        # 段长预筛：目标行内段 ≥3px（1-2px 噪声段占 ~97%，向量化丢弃）
        keep = same_row & ((seg_e - seg_s + 1) >= 3)
        seg_y, seg_s, seg_e = seg_y[keep], seg_s[keep], seg_e[keep]
        if seg_y.size == 0:
            return []
        parent = [0]
        prev_row: list[tuple[int, int, int]] = []  # (start, end, label)
        cur_row: list[tuple[int, int, int]] = []
        prev_y = -2
        seg_acc: list[tuple[int, int, int, int]] = []  # (label, y, s, e)
        for y, s, e in zip(seg_y.tolist(), seg_s.tolist(), seg_e.tolist(), strict=True):
            if y != prev_y:
                # 新行：与上一处理行相邻才 8 邻接（|Δy|=1）
                if y - prev_y > 1:
                    prev_row = []  # 行间断开（非相邻行不合并）
                else:
                    prev_row = cur_row
                cur_row = []
                prev_y = y
            pi = 0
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
            cur_row.append((s, e, lab))
            seg_acc.append((lab, y, s, e))
        prev_row = cur_row
        if not seg_acc:
            return []
        # 根标签解析 + bbox/area 聚合（段循环产物，无全图第二遍）
        final_root = np.array([_find(parent, i) for i in range(len(parent))],
                              dtype=np.int32)
        agg: dict[int, list[int]] = {}
        for lab, y, s, e in seg_acc:
            r = int(final_root[lab])
            a = agg.get(r)
            if a is None:
                agg[r] = [s, y, e, y, e - s + 1]
            else:
                if s < a[0]:
                    a[0] = s
                if y < a[1]:
                    a[1] = y
                if e > a[2]:
                    a[2] = e
                if y > a[3]:
                    a[3] = y
                a[4] += e - s + 1
        boxes: list[tuple[int, int, int, int, int]] = []
        for a in agg.values():
            boxes.append((a[0], a[1], a[2] - a[0] + 1, a[3] - a[1] + 1, a[4]))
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
        self._frame_count += 1
        if self._bg_min is None:
            self._bg_min = frame.copy()
        elif self._frame_count % self.bg_refresh_frames == 0:
            # 周期重建：min 无遗忘会持续下探（diff 系统性偏正、mask 膨胀、
            # 连通域变慢）。每 bg_refresh_frames 帧从当前帧重启 min。
            self._bg_min = frame.copy()
        else:
            np.minimum(self._bg_min, frame, out=self._bg_min)

        # min 的噪声下偏补偿：E[min_N] ≈ μ − σ·sqrt(2 ln N)（N 截断 bg_frames）
        # 补偿并入阈值（数学等价 frame-(bg+offset)>τ ⟺ frame-bg>τ+offset，
        # 省一次全图加法）。0.8 折衷：偏保守（背景略高）。
        n_eff = min(self.bg_frames, 64)
        offset = 0.8 * self._sigma * np.sqrt(2.0 * np.log(max(2, n_eff)))
        thresh = self.detect_sigma * self._sigma + offset

        # 单侧差分：只找亮目标
        diff = frame - self._bg_min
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
