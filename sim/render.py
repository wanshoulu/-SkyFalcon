"""合成场景渲染器：numpy 合成帧 + 真值旁路。

口径：docs/04-quality/evaluation-baseline.md §2（easy/hard/extreme 三档）。
帧时间轴 = 数据集时间轴（非墙钟）：ts = EPOCH_START + frame_idx / fps。
"""

from __future__ import annotations

import math
from collections.abc import Iterator

import numpy as np

from sim.scenario import ScenarioParams

# 场景纪元（固定，保证 ts 可复现且非零）：2026-01-01T00:00:00Z
EPOCH_START_S = 1_767_225_600.0


def iso_utc(ts_s: float) -> str:
    """秒 → contracts-v1 §2 的 UTC ISO-8601 字符串（毫秒）。"""
    whole = int(ts_s)
    ms = int(round((ts_s - whole) * 1000))
    if ms == 1000:  # 进位
        whole += 1
        ms = 0
    dt = np.datetime64(whole, "s") + np.timedelta64(ms, "ms")
    return str(dt) + "Z"


class Target:
    """单个合成目标：匀速直线 + 正弦扰动机动 + 单次闪烁窗口（短暂消失）。"""

    def __init__(self, rng: np.random.Generator, params: ScenarioParams) -> None:
        p = params
        # 从边缘一侧进入，斜穿画面（四种入口）；穿幅速度 ~2-3.5% 跨度/秒
        side = int(rng.integers(0, 4))  # 0上1右2下3左
        # 水平/垂直穿幅速度（speed_scale 整体放慢：长场景全程在场）
        span_cross_x = p.width * rng.uniform(0.02, 0.035) * p.speed_scale
        span_cross_y = p.height * rng.uniform(0.02, 0.035) * p.speed_scale
        if side == 0:      # 上→下
            self.x, self.y = rng.uniform(0.2, 0.8) * p.width, 5.0
            self.vx, self.vy = (rng.uniform(-1, 1) * p.width * 0.01
                                 * p.speed_scale), span_cross_y
        elif side == 1:    # 右→左
            self.x, self.y = p.width - 5.0, rng.uniform(0.2, 0.8) * p.height
            self.vx, self.vy = (-span_cross_x, rng.uniform(-1, 1)
                                 * p.height * 0.01 * p.speed_scale)
        elif side == 2:    # 下→上
            self.x, self.y = rng.uniform(0.2, 0.8) * p.width, p.height - 5.0
            self.vx, self.vy = (rng.uniform(-1, 1) * p.width * 0.01
                                 * p.speed_scale), -span_cross_y
        else:              # 左→右
            self.x, self.y = 5.0, rng.uniform(0.2, 0.8) * p.height
            self.vx, self.vy = (span_cross_x, rng.uniform(-1, 1)
                                 * p.height * 0.01 * p.speed_scale)
        # 基础尺寸（像素）：IR 帧上的等效亮斑 4-10px
        self.size = float(rng.uniform(4, 10))
        # 正弦机动
        self.turn_phase = float(rng.uniform(0, 2 * math.pi))
        self.turn_period = p.turn_period_s
        # 闪烁窗口（extreme 档激活）：场景中段随机 1.0s 消失
        self._blink_t0 = -1.0
        self._blink_len = 1.0 if p.duration_s > 90 else 0.0
        self._blink_armed = p.duration_s > 90

    def position_at(self, t: float, rng: np.random.Generator) -> tuple[float, float] | None:
        """t 时刻位置；闪烁窗口内返回 None。"""
        if self._blink_armed and self._blink_t0 < 0 and t > 40.0 and rng.random() < 0.01:
            self._blink_t0 = t
        if 0.0 <= self._blink_t0 <= t < self._blink_t0 + self._blink_len:
            return None
        phase = 2 * math.pi * (t / self.turn_period) + self.turn_phase
        px = self.x + self.vx * t + math.sin(phase) * abs(self.vx) * 0.12
        py = self.y + self.vy * t + math.sin(phase) * abs(self.vy) * 0.12
        return px, py


class Scenario:
    """生成合成回放帧 + 真值旁路（纯 numpy 渲染）。

    帧内容：高斯噪声背景（100±σ）+ 目标高斯亮斑（幅度 200）+ 椒盐杂波。
    真值旁路：[(x, y), ...] 每帧，仅评测用，不进 MQTT 消息。
    遮挡窗（params.occlusions，M2）：EO 视线被遮——帧上不画亮斑，真值仍连续
    （物理位置保留，雷达/声学模型继续可用；与 blink 的目标消失语义区分，msim.md §3）。
    暗淡窗（params.dim_windows，M3）：窗内亮斑峰值幅度 200 → amp（信号级衰减，
    低 SNR 难例源）。真值不变——检测器漏检由参数/模型决定，闭环 OTA 的靶子。
    """

    def __init__(self, params: ScenarioParams | None = None) -> None:
        from sim.scenario import EASY
        self.params = params or EASY
        self._rng = np.random.default_rng(self.params.seed)
        self._targets = [Target(self._rng, self.params) for _ in range(self.params.n_targets)]

    def frames_with_truth(self) -> Iterator[tuple[np.ndarray, str, int, list[tuple[float, float]]]]:
        """迭代 (帧 float32, ts_iso, frame_id, 真值列表)。"""
        p = self.params
        n_frames = int(p.duration_s * p.fps)
        bg = np.full((p.height, p.width), 100.0, dtype=np.float32)
        rng = self._rng
        for fi in range(n_frames):
            t = fi / p.fps
            frame = bg + rng.normal(0.0, p.noise_sigma, bg.shape).astype(np.float32)
            truth: list[tuple[float, float]] = []
            for tgt in self._targets:
                pos = tgt.position_at(t, rng)
                if pos is None:
                    continue
                x, y = pos
                if not (0 <= x < p.width and 0 <= y < p.height):
                    continue
                truth.append((float(x), float(y)))
                if any(t0 <= t < t1 for (t0, t1) in p.occlusions):
                    continue  # 遮挡：物理位置进真值，亮斑不渲染（EO 盲）
                sigma = max(1.5, tgt.size / 2.0)
                # 局部窗口渲染（3σ 截断）：32 位进程内存友好的逐目标小数组
                r = int(math.ceil(3 * sigma))
                x0, x1 = max(0, int(x) - r), min(p.width, int(x) + r + 1)
                y0, y1 = max(0, int(y) - r), min(p.height, int(y) + r + 1)
                gx, gy = np.meshgrid(np.arange(x0, x1, dtype=np.float64),
                                      np.arange(y0, y1, dtype=np.float64))
                amp = 200.0
                for (dt0, dt1, d_amp) in p.dim_windows:
                    if dt0 <= t < dt1:
                        amp = d_amp
                        break
                blob = amp * np.exp(-((gx - x) ** 2 + (gy - y) ** 2) / (2 * sigma ** 2))
                frame[y0:y1, x0:x1] += blob.astype(np.float32)
            # 椒盐杂波（假亮点，模拟误检源；率 = clutter_rate × 1000 像素/帧）
            n_clutter = int(rng.poisson(p.clutter_rate * 1000))
            if n_clutter:
                cy = rng.integers(0, p.height, n_clutter)
                cx = rng.integers(0, p.width, n_clutter)
                frame[cy, cx] += rng.uniform(180, 255, n_clutter).astype(np.float32)
            yield frame, iso_utc(EPOCH_START_S + t), fi, truth


__all__ = ["Scenario", "EPOCH_START_S", "iso_utc"]
