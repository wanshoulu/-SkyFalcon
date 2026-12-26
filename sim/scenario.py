"""合成场景生成。口径：docs/04-quality/evaluation-baseline.md §2。

难度参数（可复现）：目标数 / 亮度 / 噪声 σ / 漏检率 / 杂波率 / 机动幅度。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScenarioParams:
    """easy 分档默认值（evaluation-baseline §2 表）。"""

    width: int = 1920
    height: int = 1080
    n_targets: int = 1
    fps: int = 25
    duration_s: float = 60.0
    noise_sigma: float = 4.0
    miss_rate: float = 0.10      # 注入给 detector（模拟漏检）
    clutter_rate: float = 0.005  # 假亮点像素比例
    turn_period_s: float = 5.0
    turn_amplitude_deg: float = 15.0
    seed: int = 42


EASY = ScenarioParams()
HARD = ScenarioParams(miss_rate=0.30, clutter_rate=0.02, turn_amplitude_deg=40.0)
EXTREME = ScenarioParams(miss_rate=0.30, clutter_rate=0.02, turn_amplitude_deg=40.0,
                         n_targets=2, duration_s=120.0)  # + 短暂消失（M1 实现）


class Scenario:
    """生成合成回放帧 + 真值旁路。M1 实现渲染（纯 numpy）。"""

    def __init__(self, params: ScenarioParams = EASY) -> None:
        self.params = params

    def frames_with_truth(self):
        """迭代 (帧, ts, frame_id, 真值列表[(x,y)])。M1 实现。"""
        raise NotImplementedError("M1: render frames + truth sidecar")
