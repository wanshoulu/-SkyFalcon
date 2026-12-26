"""隼脑入口：串起回放→检测→跟踪→发布。M1 实现（骨架阶段仅声明管线顺序）。"""

from __future__ import annotations


def run() -> None:
    """M1：ReplaySource → BlobDetector → IoUTracker → MqttPublisher 循环。

    骨架占位；实现后由 deploy/compose 的 edge 服务调用（REPLAY_SPEED 环境变量）。
    """
    raise NotImplementedError("M1: wire the pipeline loop")
