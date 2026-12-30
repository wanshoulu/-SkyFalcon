"""亮点检测（经典 CV 占位）。设计：docs/02-tech-design/edge-pipeline.md §2.2。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage  # 顶部导入：detect() 内延迟导入让首帧冷启动

# +0.5~1.2s（scipy 装载+分派表），恰落在 cloud 墙钟锚定基线之后，成为
# 全部后续帧的恒定 lag 偏移（M1.5 实测 P95 646~849ms 的根因，R11）。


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

    实现：运行均值背景模型 + 亮度 z 分数阈值 + 连通域
    （scipy.ndimage.label C 实现，依赖理由见 requirements-m1.txt）。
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

        # ---- 4. 连通域（四邻域;scipy.ndimage.label C 实现）----
        # 性能注:手写 BFS 曾是 26ms/帧(1500-2600 热像素逐个进 Python
        # 循环,OTA 5 候选重放 1250 帧合计 ~150s,60s 等待窗口必超时);
        # scipy.label 同语义(4-连通),实测 0.4ms/帧。结构上仍先取
        # nonzero 包围盒裁 ROI(直接 label 全帧 0.9ms,ROI 后 0.4ms)。
        ys, xs = np.nonzero(hot)
        if len(ys) == 0:
            return []
        ry0, ry1 = int(ys.min()), int(ys.max()) + 1
        rx0, rx1 = int(xs.min()), int(xs.max()) + 1
        roi = hot[ry0:ry1, rx0:rx1]
        roi_diff = diff[ry0:ry1, rx0:rx1]
        labels, n_lab = ndimage.label(roi, structure=ndimage.generate_binary_structure(2, 1))
        if n_lab == 0:
            return []
        areas = np.bincount(labels.ravel(), minlength=n_lab + 1)
        # 噪声碎片占 label 数 ~99.9%(实测 2518 个 label 里 ≥4px 仅 1 个):
        # find_objects 对全 label 做 C 遍历 ~5ms/帧;先按面积筛出达标
        # label,再对其做 bbox(达标 blob 数 = 目标数,个位数)。
        keep = np.nonzero(areas >= max(self.min_area_px, 1))[0]
        if len(keep) == 0:
            return []
        keep = keep[keep > 0]  # 0 = 背景
        if len(keep) == 0:
            return []
        # 只对达标 label 求 bbox: 构造「仅达标 label」的精简标记图后
        # find_objects 复用同一 C 代码,输入已是稀疏小图
        keep_set = np.zeros(n_lab + 1, dtype=bool)
        keep_set[keep] = True
        slim = keep_set[labels]
        slim_labels, _ = ndimage.label(slim)  # 重新编号但保留连通性
        objs = ndimage.find_objects(slim_labels)
        slim_areas = np.bincount(slim_labels.ravel(), minlength=len(objs) + 1)
        dets: list[Detection] = []
        for lab in range(1, len(objs) + 1):
            area = int(slim_areas[lab])
            if area < self.min_area_px:
                continue
            sl_y, sl_x = objs[lab - 1]
            min_y, max_y = int(sl_y.start), int(sl_y.stop) - 1
            min_x, max_x = int(sl_x.start), int(sl_x.stop) - 1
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
