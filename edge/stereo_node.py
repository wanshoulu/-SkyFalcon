"""EO 站组仿真节点（M4 R2→R3）：N 站像素流按数据集时间轴发布。

用法：
    python -m edge.stereo_node                    # R2 双站基线（默认）
    python -m edge.stereo_node --sites eo-a,eo-b,eo-c   # R3 三站组网

与 msim_node 同构（合并时间轴 + 墙钟节奏 + v1.1 extra 字段）；区别：
真值由 sim.stereo 纯模型现场生成（场景自带 3D 真值，不依赖
prerender 产物），站网外参与 cloud/fusion/stereo.py 同值。
"""

from __future__ import annotations

import argparse
import logging
import os
import time
from datetime import UTC, datetime
from typing import Any

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("edge.stereo_node")


def _parse_iso(ts: str) -> datetime:
    """contracts-v1 §2 的 UTC ISO-8601 → datetime。"""
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)  # noqa: UP017


def _merged_events(params: Any) -> list[tuple[float, str, dict[str, Any]]]:
    """站组流物化并按消息时刻 t 合并排序（同 msim_node._merged_events）。"""
    from sim.render import EPOCH_START_S
    from sim.stereo import stereo_stream, truth3d

    truth = truth3d(params)
    epoch_dt = datetime.fromtimestamp(EPOCH_START_S, tz=UTC)
    events: list[tuple[float, str, dict[str, Any]]] = []
    for cam in params.sites:
        for msg in stereo_stream(truth, params.fps, EPOCH_START_S, cam, params):
            t = (_parse_iso(msg["frame_ts"]) - epoch_dt).total_seconds()
            events.append((t, cam, msg))
    events.sort(key=lambda e: e[0])
    return events


def run(broker_host: str | None = None, broker_port: int | None = None,
        replay_speed: float | None = None, site: str = "testbed",
        duration_s: float | None = None, seed: int | None = None,
        sites: tuple[str, ...] | None = None) -> None:
    """站组流 → 合并时间轴 → 逐事件按墙钟节奏发布。"""
    from edge.mqtt_bus import Bus
    from sim.stereo import StereoParams

    host = broker_host or os.environ.get("SF_BROKER_HOST", "127.0.0.1")
    port = broker_port or int(os.environ.get("SF_BROKER_PORT", "1883"))
    speed = (replay_speed if replay_speed is not None
             else float(os.environ.get("SF_REPLAY_SPEED", "1.0")))
    base = StereoParams()
    params = StereoParams(
        duration_s=duration_s if duration_s is not None else base.duration_s,
        seed=seed if seed is not None else base.seed,
        sites=sites if sites is not None else base.sites)

    events = _merged_events(params)
    if not events:
        log.warning("事件流为空——直接退出")
        return
    log.info("stereo 起流: %ds 场景 (%d 事件, %d 站 %s) @ %sx → %s:%s",
             int(params.duration_s), len(events), len(params.sites),
             "/".join(params.sites), speed, host, port)

    buses = {cam: Bus(site=site, sensor_id=cam, broker_host=host, port=port)
             for cam in params.sites}
    stats = {cam: {"msgs": 0, "nonempty": 0} for cam in buses}
    t0_wall = time.monotonic()
    for t, cam, msg in events:
        target = t0_wall + t / speed
        now = time.monotonic()
        if now < target:
            time.sleep(target - now)
        buses[cam].publish_detect(
            frame_id=msg["frame_id"], frame_ts=msg["frame_ts"],
            detections=msg["detections"],
            extra={"meas_type": msg["meas_type"], "frame": msg["frame"]})
        stats[cam]["msgs"] += 1
        if msg["detections"]:
            stats[cam]["nonempty"] += 1

    for bus in buses.values():
        bus.close()
    dur = time.monotonic() - t0_wall
    for cam in buses:
        log.info("%s 完成: %d 消息 (%d 非空)", cam,
                 stats[cam]["msgs"], stats[cam]["nonempty"])
    log.info("stereo 回放完成: %d 事件, 墙钟 %.1fs (理论 %.1fs)",
             len(events), dur, events[-1][0] / speed + 0.1)


def main() -> None:
    ap = argparse.ArgumentParser(description="SkyFalcon EO 站组仿真节点 (M4 R2/R3)")
    ap.add_argument("--host", default=None, help="broker host")
    ap.add_argument("--port", type=int, default=None, help="broker port")
    ap.add_argument("--speed", type=float, default=None, help="回放加速倍率")
    ap.add_argument("--site", default="testbed")
    ap.add_argument("--duration", type=float, default=None,
                    help="场景时长（秒，默认 30）")
    ap.add_argument("--seed", type=int, default=None, help="噪声种子")
    ap.add_argument("--sites", default=None,
                    help="逗号分隔参与站（默认 eo-a,eo-b；三站组网 "
                         "eo-a,eo-b,eo-c）")
    args = ap.parse_args()
    sites = None
    if args.sites:
        sites = tuple(s.strip() for s in args.sites.split(",") if s.strip())
        from sim.stereo import STEREO_RIG
        bad = [s for s in sites if s not in STEREO_RIG]
        if bad:
            ap.error(f"未注册的站: {bad}（注册表: {sorted(STEREO_RIG)}）")
    run(broker_host=args.host, broker_port=args.port, replay_speed=args.speed,
        site=args.site, duration_s=args.duration, seed=args.seed, sites=sites)


if __name__ == "__main__":
    main()


__all__ = ["run", "_merged_events"]
