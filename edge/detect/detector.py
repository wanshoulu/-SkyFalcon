"""亮点检测（经典 CV 占位）。设计：docs/02-tech-design/edge-pipeline.md §2.2。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Detection:
    """单目标检测：bbox=[x,y,w,h] 像素，conf∈[0,1]，cls M1 恒 'uav'。"""

    bbox: tuple[float, float, float, float]
    conf: float
    cls: str = "uav"


class BlobDetector:
    """背景差分+阈值+连通域 亮点检测（纯 numpy，M1 实现）。

    ADR-002：经典 CV 占位；YOLOv8n/v11n 换装口——同接口替换实现即可。
    miss_rate 随机丢检是评测难度参数注入点（evaluation-baseline §2）。

    实现：运行均值背景模型 + 亮度 z 分数阈值 + 两遍连通域
    （M1：无 scipy 依赖，四邻域洪泛）。
    """

    def __init__(self, miss_rate: float = 0.0, detect_sigma: float = 3.0,
                 bg_alpha: float = 0.05, min_area_px: int = 4) -> None:
        self.miss_rate = miss_rate
        self.detect_sigma = detect_sigma
        self.bg_alpha = bg_alpha
        self.min_area_px = min_area_px
        self._rng = np.random.default_rng(1234)
        self._bg_mean: np.ndarray | None = None

    def detect(self, frame: object) -> list[Detection]:
        """frame: np.ndarray 灰度帧 → 检测列表（背景差分管线）。"""
        img = np.asarray(frame, dtype=np.float32)
        if img.ndim != 2:
            raise ValueError(f"期望 2D 灰度帧, got shape {img.shape}")
        h, w = img.shape

        # ---- 1. 运行均值背景模型（首帧初始化）----
        if self._bg_mean is None or self._bg_mean.shape != img.shape:
            self._bg_mean = img.copy()
            return []  # 首帧无背景参照
        diff = img - self._bg_mean
        # 背景更新（只吸收小差异,避免目标腐蚀背景）。
        # 性能注①：全向量化而非 bg[mask]+=…花式索引——mask 命中率≈全帧
        #   （背景像素 diff<5）,gather/scatter 百万索引开销 ~85ms/帧。
        # 性能注②：标量必须显式 float32,否则 bool×PyFloat 提升成 float64
        #   临时数组（16MB/帧,实测拖慢 ~25ms）。
        update = np.abs(diff) < 5.0
        upd = diff * np.float32(self.bg_alpha)
        upd *= update
        self._bg_mean += upd

        # ---- 2. 亮度 z 分数阈值（亮点=正差;暗点忽略,EO/IR 无人机是亮点）----
        # 噪声估计用 1/4 采样（统计上足够,省 8ms/帧全帧 std）。
        # 鲁棒性：std 会被热斑/目标信号污染（实测 au410 场景热斑涌入时
        # noise 3.1→14.2,阈值抬升 3.6 倍压碎弱目标）。改用截尾σ：
        # 剔除 |diff|>6σ 像素后只对纯背景估计噪声,迭代两轮收敛;
        # 取 min(朴素 std, 截尾 std) —— 只降阈值不升,零误检回退风险。
        sub = diff[::4, ::4]
        noise = float(np.std(sub) + 1e-6)
        tau = 6.0 * noise
        inlier = np.abs(sub) <= tau
        for _ in range(2):
            if not inlier.any():
                break
            s0 = float(np.std(sub[inlier]))
            if s0 < 1e-3:
                break
            tau = 6.0 * s0
            inlier = np.abs(sub) <= tau
        if inlier.any():
            noise = min(noise, float(np.std(sub[inlier])))
        thresh = self.detect_sigma * noise
        hot = diff > max(thresh, 12.0)  # 下限防止噪声平坦时误触发

        # ---- 3. 随机丢检（评测难度注入;按整帧概率）----
        if self._rng.random() < self.miss_rate:
            return []

        # ---- 4. 连通域（四邻域 BFS;ROI 裁剪后洪泛）----
        # 性能注：全帧 BFS 19ms/帧;先 nonzero 取热像素包围盒,裁剪 ROI
        # 后洪泛（热像素稀疏,ROI 远小于全帧,多目标时取并集包围盒）。
        ys, xs = np.nonzero(hot)
        if len(ys) == 0:
            return []
        ry0, ry1 = int(ys.min()), int(ys.max()) + 1
        rx0, rx1 = int(xs.min()), int(xs.max()) + 1
        roi = hot[ry0:ry1, rx0:rx1]
        roi_diff = diff[ry0:ry1, rx0:rx1]
        roi_h, roi_w = roi.shape
        visited = np.zeros_like(roi, dtype=bool)
        dets: list[Detection] = []
        for y0, x0 in zip(ys - ry0, xs - rx0, strict=True):
            if visited[y0, x0]:
                continue
            # BFS 洪泛
            stack = [(y0, x0)]
            visited[y0, x0] = True
            min_x = max_x = x0
            min_y = max_y = y0
            area = 0
            while stack:
                y, x = stack.pop()
                area += 1
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
                for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ny, nx = y + dy, x + dx
                    if (0 <= ny < roi_h and 0 <= nx < roi_w
                            and roi[ny, nx] and not visited[ny, nx]):
                        visited[ny, nx] = True
                        stack.append((ny, nx))
            if area < self.min_area_px:
                continue
            bw = max_x - min_x + 1
            bh = max_y - min_y + 1
            # conf: 峰值显著性(面积归一 z 分数上界截断)
            box = roi_diff[min_y:max_y + 1, min_x:max_x + 1]
            peak = float(box.max()) / max(noise, 1.0)
            conf = float(np.clip(0.5 + 0.08 * peak, 0.0, 1.0))
            dets.append(Detection(
                bbox=(float(rx0 + min_x), float(ry0 + min_y),
                      float(bw), float(bh)),
                conf=conf, cls="uav"))
        return dets
