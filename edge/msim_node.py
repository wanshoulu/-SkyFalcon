"""多源传感器仿真节点（M2）：雷达/声学/RF 三流按数据集时间轴并发发布。

用法：
    python -m edge.msim_node --data ../data/scenario_m2 --speed 4

设计：docs/02-tech-design/msim.md §4。
- 真值输入 = prerender {stem}_truth.npy（单一真理源，与 EO 共用数据集时间轴）。
- pacing：t0_wall 锚点 + 合并事件时间轴，target_wall = t0_wall + t / speed。
- 传感量测由 sim.msim 纯模型生成；本节点只做调度与发布（v1.1 extra 字段）。
- 锚点漂移说明：与 edge.main 各自独立取 time.time() 锚（进程启动差 <1s）；
  融合按 ts（数据集时间轴）关联不受影响；--sync-eo 为 M2.5 预留，未实现。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("edge.msim_node")

# 帧时间轴常量（数据集 epoch；真值与量测共用）
FPS_DEFAULT = 25


def _parse_iso(ts: str) -> datetime:
    """contracts-v1 §2 的 UTC ISO-8601 → datetime。"""
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)  # noqa: UP017


def _load_truth(data_prefix: str | Path) -> tuple[np.ndarray, dict[str, Any], float]:
    """读 {stem}_truth.npy 与 {stem}_meta.json，返回 (truth, meta, epoch_start_s)。"""
    prefix = Path(data_prefix)
    meta_path = prefix.parent / (prefix.name + "_meta.json")
    with open(meta_path, encoding="utf-8") as fh:
        meta = json.load(fh)
    truth = np.load(prefix.parent / (prefix.name + "_truth.npy"))
    return truth, meta, float(meta["epoch_start_s"])


def _merged_events(truth: np.ndarray, fps: int, epoch_start_s: float
                   ) -> list[tuple[float, str, dict[str, Any]]]:
    """三流物化并按消息时刻 t 合并排序（t 来自 frame_ts 解析，声学含滞后）。"""
    from sim.msim import acoustic_stream, radar_stream, rf_stream

    events: list[tuple[float, str, dict[str, Any]]] = []
    for sid, stream in (
        ("radar-01", radar_stream(truth, fps, epoch_start_s)),
        ("acoustic-01", acoustic_stream(truth, fps, epoch_start_s)),
        ("rf-01", rf_stream(truth, fps, epoch_start_s)),
    ):
        epoch_dt = datetime.fromtimestamp(epoch_start_s, tz=UTC)
        for msg in stream:
            t = (_parse_iso(msg["frame_ts"]) - epoch_dt).total_seconds()
            events.append((t, sid, msg))
    events.sort(key=lambda e: e[0])
    return events


def run(data_prefix: str | None = None, broker_host: str | None = None,
        broker_port: int | None = None, replay_speed: float | None = None,
        site: str = "testbed") -> None:
    """M2：三传感流 → 合并时间轴 → 逐事件按墙钟节奏发布。"""
    from edge.mqtt_bus import Bus

    data_prefix = data_prefix or os.environ.get("SF_MSIM_DATA") or os.environ.get("SF_DATA_PREFIX")
    if not data_prefix:
        raise SystemExit("需要 --data 或 SF_MSIM_DATA 指向 prerender 产物前缀")
    host = broker_host or os.environ.get("SF_BROKER_HOST", "127.0.0.1")
    port = broker_port or int(os.environ.get("SF_BROKER_PORT", "1883"))
    speed = (replay_speed if replay_speed is not None
             else float(os.environ.get("SF_REPLAY_SPEED", "1.0")))

    truth, meta, epoch_start_s = _load_truth(data_prefix)
    fps = int(meta.get("fps", FPS_DEFAULT))
    occl = meta.get("occlusions", [])
    log.info("msim 起流: %s (%d帧@%dfps, occlusions=%s) @ %sx → %s:%s",
             data_prefix, truth.shape[0], fps, occl, speed, host, port)

    events = _merged_events(truth, fps, epoch_start_s)
    if not events:
        log.warning("事件流为空（truth 空?）——直接退出")
        return

    sensor_ids = sorted({sid for _, sid, _ in events})
    buses = {sid: Bus(site=site, sensor_id=sid, broker_host=host, port=port)
             for sid in sensor_ids}

    stats = {sid: {"msgs": 0, "nonempty": 0} for sid in sensor_ids}
    t0_wall = time.monotonic()
    for t, sid, msg in events:
        target = t0_wall + t / speed
        now = time.monotonic()
        if now < target:
            time.sleep(target - now)
        if sid == "rf-01":
            extra: dict[str, Any] = {"triggers": msg.get("triggers", [])}
        else:
            extra = {"meas_type": msg["meas_type"], "frame": msg["frame"]}
        buses[sid].publish_detect(frame_id=msg["frame_id"],
                                  frame_ts=msg["frame_ts"],
                                  detections=msg["detections"], extra=extra)
        stats[sid]["msgs"] += 1
        if msg["detections"] or msg.get("triggers"):
            stats[sid]["nonempty"] += 1

    for bus in buses.values():
        bus.close()
    dur = time.monotonic() - t0_wall
    for sid in sensor_ids:
        log.info("%s 完成: %d 消息 (%d 非空)", sid,
                 stats[sid]["msgs"], stats[sid]["nonempty"])
    log.info("msim 回放完成: %d 事件, 墙钟 %.1fs (理论 %.1fs)",
             len(events), dur, events[-1][0] / speed + 1.0 / speed)


def main() -> None:
    ap = argparse.ArgumentParser(description="SkyFalcon 多源传感器仿真节点 (M2)")
    ap.add_argument("--data", default=None,
                    help="prerender 产物前缀 (如 data/scenario_m2)")
    ap.add_argument("--host", default=None, help="broker host")
    ap.add_argument("--port", type=int, default=None, help="broker port")
    ap.add_argument("--speed", type=float, default=None, help="回放加速倍率")
    ap.add_argument("--site", default="testbed")
    args = ap.parse_args()
    run(data_prefix=args.data, broker_host=args.host, broker_port=args.port,
        replay_speed=args.speed, site=args.site)


if __name__ == "__main__":
    main()


__all__ = ["run", "_load_truth", "_merged_events"]
