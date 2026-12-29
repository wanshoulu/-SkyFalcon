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
    # M3 暗淡窗（秒；信号级）：(t0, t1, amp) —— 窗内目标亮斑峰值幅度从 200 降到
    # amp（模拟远距/雾天低 SNR）。物理位置与真值不变，仅 EO 亮度衰减。
    dim_windows: tuple[tuple[float, float, float], ...] = ()
    # 速度缩放（默认 1.0）：整体放慢目标穿幅速度。长场景（duration > 穿幅时间）
    # 需要它让目标全程在场——e2e_m3c 80s 场景用 0.6（9.7→5.8px/s，全程在场）。
    speed_scale: float = 1.0


EASY = ScenarioParams()
HARD = ScenarioParams(miss_rate=0.30, clutter_rate=0.02, turn_amplitude_deg=40.0)
EXTREME = ScenarioParams(miss_rate=0.30, clutter_rate=0.02, turn_amplitude_deg=40.0,
                         n_targets=2, duration_s=120.0)  # + 短暂消失（render.py blink）

# M2 多源场景（evaluation-baseline §3 M2 验收流程）：遮挡窗均 >3s 验收口径
M2_MULTI = ScenarioParams(duration_s=30.0,
                          occlusions=((10.0, 14.0), (20.0, 25.5)))

# M3 边云闭环场景：10-18s 低 SNR 窗（amp=13：基线 k=3.0 发布检出 16%、
# 帧级检出 28%；OTA k=2.2 发布检出 100%——探针实测见 m3-edge-cloud-loop.md §5）
M3_DIM = ScenarioParams(duration_s=30.0, noise_sigma=5.0,
                         dim_windows=((10.0, 18.0, 13.0),))

# 渲染器实现在 sim/render.py（numpy 合成帧 + 真值旁路）。
# 本文件只保留参数与难度分档（单一职责）。
