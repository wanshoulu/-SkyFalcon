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
    occlusions: tuple[tuple[float, float], ...] = ()  # EO 遮挡窗（秒；物理级，见 msim.md §3）


EASY = ScenarioParams()
HARD = ScenarioParams(miss_rate=0.30, clutter_rate=0.02, turn_amplitude_deg=40.0)
EXTREME = ScenarioParams(miss_rate=0.30, clutter_rate=0.02, turn_amplitude_deg=40.0,
                         n_targets=2, duration_s=120.0)  # + 短暂消失（render.py blink）

# M2 多源场景（evaluation-baseline §3 M2 验收流程）：遮挡窗均 >3s 验收口径
M2_MULTI = ScenarioParams(duration_s=30.0,
                          occlusions=((10.0, 14.0), (20.0, 25.5)))

# 渲染器实现在 sim/render.py（numpy 合成帧 + 真值旁路）。
# 本文件只保留参数与难度分档（单一职责）。
