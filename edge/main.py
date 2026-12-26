"""隼脑入口：串起回放→检测→跟踪→发布。

用法（M1）：
    python -m edge.main --data ../data/scenario_easy --speed 4

环境变量（deploy/compose 用）：
    SF_BROKER_HOST / SF_BROKER_PORT / SF_REPLAY_SPEED / SF_DATA_PREFIX
"""

from __future__ import annotations

import argparse
import logging
import os
import time

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("edge.main")


def run(data_prefix: str | None = None, broker_host: str | None = None,
        broker_port: int | None = None, replay_speed: float | None = None,
        sensor_id: str = "eo-ir-01", site: str = "testbed") -> None:
    """M1：ReplaySource → BlobDetector → IoUTracker → MqttPublisher 循环。"""
    from edge.detect.detector import BlobDetector
    from edge.publish.mqtt_pub import MqttPublisher
    from edge.source.replay import ChunkedReplaySource
    from edge.track.tracker import IoUTracker, TrackStatus

    data_prefix = data_prefix or os.environ.get("SF_DATA_PREFIX")
    if not data_prefix:
        raise SystemExit("需要 --data 或 SF_DATA_PREFIX 指向 prerender 产物前缀")
    host = broker_host or os.environ.get("SF_BROKER_HOST", "127.0.0.1")
    port = broker_port or int(os.environ.get("SF_BROKER_PORT", "1883"))
    speed = (replay_speed if replay_speed is not None
             else float(os.environ.get("SF_REPLAY_SPEED", "1.0")))

    source = ChunkedReplaySource(prefix=data_prefix, replay_speed=speed)
    detector = BlobDetector()
    tracker = IoUTracker()
    pub = MqttPublisher(host=host, port=port, site=site, sensor_id=sensor_id)
    log.info("edge 起流: %s @ %sx → %s:%s", data_prefix, speed, host, port)

    n_frames = 0
    n_dets = 0
    t0 = time.monotonic()
    for frame in source.frames():
        dets = detector.detect(frame.image)
        tracks = tracker.update(dets)
        payload = [
            {
                "track_id": str(t.track_id),
                "bbox": [t.bbox[0], t.bbox[1], t.bbox[2], t.bbox[3]],
                "cls": "uav",
                "conf": 0.9,
                "tracker_status": t.status.value,
            }
            for t in tracks
            if t.status in (TrackStatus.CONFIRMED, TrackStatus.COASTING)
        ]
        pub.publish_frame(ts=frame.ts, frame_id=frame.frame_id,
                          detections=payload)
        n_frames += 1
        n_dets += len(payload)
        if n_frames % 250 == 0:
            rate = n_frames / (time.monotonic() - t0)
            log.info("已发 %d 帧 (%.1f fps 墙钟), 活跃轨 %d",
                     n_frames, rate, len(payload))
    pub.close()
    log.info("回放完成: %d 帧, %d 检测帧载荷, 用时 %.1fs",
             n_frames, n_dets, time.monotonic() - t0)


def main() -> None:
    ap = argparse.ArgumentParser(description="SkyFalcon edge 回放节点")
    ap.add_argument("--data", default=None,
                    help="prerender 产物前缀 (如 data/scenario_easy)")
    ap.add_argument("--host", default=None, help="broker host")
    ap.add_argument("--port", type=int, default=None, help="broker port")
    ap.add_argument("--speed", type=float, default=None,
                    help="回放加速倍率")
    ap.add_argument("--sensor-id", default="eo-ir-01")
    ap.add_argument("--site", default="testbed")
    args = ap.parse_args()
    run(data_prefix=args.data, broker_host=args.host, broker_port=args.port,
        replay_speed=args.speed, sensor_id=args.sensor_id, site=args.site)


if __name__ == "__main__":
    main()
