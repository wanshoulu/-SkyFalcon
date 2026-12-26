"""亮点检测（经典 CV 占位）。设计：docs/02-tech-design/edge-pipeline.md §2.2。"""

from __future__ import annotations

from dataclasses import dataclass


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
    """

    def __init__(self, miss_rate: float = 0.0, detect_sigma: float = 3.0) -> None:
        self.miss_rate = miss_rate
        self.detect_sigma = detect_sigma

    def detect(self, frame: object) -> list[Detection]:
        """frame: np.ndarray 灰度帧 → 检测列表。M1 实现背景差分管线。"""
        raise NotImplementedError("M1: background-diff + threshold + connected-components")
