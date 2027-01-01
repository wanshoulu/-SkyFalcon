"""隼脑入口：串起回放→检测→跟踪→发布。M3：+难例上报 +OTA +断网 journal。

用法（M1）：
    python -m edge.main --data ../data/scenario_easy --speed 4

环境变量（deploy/compose 用）：
    SF_BROKER_HOST / SF_BROKER_PORT / SF_REPLAY_SPEED / SF_DATA_PREFIX
    SF_EDGE_STATE_DIR（M3：OTA 参数/journal 落盘目录，默认 edge/_state）
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from pathlib import Path

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("edge.main")


def run(data_prefix: str | None = None, broker_host: str | None = None,
        broker_port: int | None = None, replay_speed: float | None = None,
        sensor_id: str = "eo-ir-01", site: str = "testbed") -> None:
    """M1 管线 + M3 闭环：难例上报 / OTA / 断网 journal。"""
    from edge.detect.detector import BlobDetector
    from edge.detect.validator import SemanticValidator
    from edge.journal import EdgeJournal
    from edge.mqtt_bus import Bus
    from edge.ota import OtaApplier
    from edge.publish.mqtt_pub import TOPIC_TEMPLATE, build_detect_envelope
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
    # 静态杂波抑制：au410 实测 0.8 px/帧（recall 持平,假轨 -58%）;
    # 合成场景默认 0（口径不变）。环境变量可覆盖（compose/测试）。
    tracker = IoUTracker(min_confirm_speed_px=float(
        os.environ.get("SF_MIN_CONFIRM_SPEED_PX", "0.0")))
    # M4 路线②：候选级语义过滤（au410 实测 thr=0.2 假轨 -90%、
    # continuity 无损；默认 0=关，合成场景口径不变）。
    semantic_thr = float(os.environ.get("SF_SEMANTIC_THR", "0.0"))
    validator = SemanticValidator() if semantic_thr > 0.0 else None
    state_dir = Path(os.environ.get("SF_EDGE_STATE_DIR",
                                    Path(__file__).parent / "_state"))
    journal = EdgeJournal(state_dir)

    def on_reconnected() -> None:
        # Trae #2 连带修复：断网恢复后立即冲刷 journal（此前只在
        # 进程启动时 drain——「断网自治」只覆盖了断网期间不丢，
        # 没覆盖恢复后及时补发）。
        n = journal.drain(publish_env)
        if n:
            log.info("重连后 journal 冲刷 %d 条", n)

    bus = Bus(site=site, sensor_id=sensor_id, broker_host=host, port=port,
              on_reconnected=on_reconnected)

    # ---- M3：OTA 应用器（参数生效 = 热重建检测器）--------------------------
    def rebuild_detector(params: dict) -> None:
        nonlocal detector
        detector = BlobDetector(
            detect_sigma=float(params.get("detect_sigma", 3.0)),
            min_area_px=int(params.get("min_area_px", 4)))
        # 杂波抑制门限 OTA 可下发（0 = 关闭）
        tracker.min_confirm_speed_px = float(
            params.get("min_confirm_speed_px", 0.0))
        # 语义过滤阈值 OTA 可下发（0 = 关闭；>0 时惰性构建验证器）
        nonlocal validator, semantic_thr
        semantic_thr = float(params.get("semantic_thr", semantic_thr))
        if semantic_thr > 0.0 and validator is None:
            validator = SemanticValidator()
        log.info("OTA 生效: %s", params)

    ota_applier = OtaApplier(state_dir=state_dir, sensor_id=sensor_id,
                             apply_params=rebuild_detector,
                             current_params=lambda: {
                                 "detect_sigma": detector.detect_sigma,
                                 "min_area_px": detector.min_area_px})

    def publish_env(topic: str, env: dict, qos: int = 1) -> bool:
        return bus.publish_env(topic, env, qos=qos)

    def on_ota(client, userdata, msg):
        log.info("[diag] on_ota fired, topic=%s len=%d",
                 msg.topic, len(msg.payload))
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            log.warning("[diag] ota payload parse failed")
            return
        if payload.get("type") != "ota":
            log.info("[diag] ota type mismatch: %s", payload.get("type"))
            return
        try:
            ack_data = ota_applier.apply_ota(payload["data"])
        except Exception:  # noqa: BLE001 临时诊断
            log.exception("[diag] apply_ota raised")
            return
        if ack_data is not None:
            bus.publish_ack(ack_data)  # 公开方法（Trae #17 封装泄漏）
            log.info("ota_ack 发出: %s", ack_data)

    bus.subscribe(f"sf/{site}/cloud/ota", on_ota)

    # 启动补发回执（重启后云端对账；从未收过 OTA 则跳过）
    startup_ack = ota_applier.startup_ack_data()
    if startup_ack is not None:
        bus.publish_ack(startup_ack)
        log.info("启动补发 ota_ack: %s", startup_ack)

    # 断网 journal：恢复时冲刷积压（publish 走 bus 的同 topic）
    n_flushed = journal.drain(publish_env)
    if n_flushed:
        log.info("journal 恢复冲刷 %d 条", n_flushed)

    log.info("edge 起流: %s @ %sx → %s:%s", data_prefix, speed, host, port)

    n_frames = 0
    n_dets = 0
    miss_streak_n = 0  # M3：难例上报节拍（coasting 期间每 15 帧一次）
    hard_seq = 0
    t0 = time.monotonic()
    for frame in source.frames():
        dets = detector.detect(frame.image)
        if validator is not None and semantic_thr > 0.0:
            dets = validator.filter(frame.image, dets, semantic_thr)
        tracks = tracker.update(dets)
        # ---- M3：难例上报（track-lost / miss-streak 触发）----------------
        coasting = [t for t in tracks if t.status == TrackStatus.COASTING]
        newly_lost = [t for t in coasting if t.coast_lost == 1]
        if newly_lost or (coasting and miss_streak_n >= 15):
            miss_streak_n = 0
            hard_seq += 1
            published = [t for t in tracks
                         if t.status in (TrackStatus.CONFIRMED,
                                         TrackStatus.COASTING)]
            hard_env = {
                "schema": "sf.v1", "type": "hard", "site": site,
                "source": sensor_id, "ts": frame.ts, "seq": hard_seq,
                "data": {
                    "frame_id": frame.frame_id, "frame_ts": frame.ts,
                    "trigger": "track-lost" if newly_lost else "miss-streak",
                    "coasting_tracks": len(coasting),
                    "published_tracks": len(published),
                    "detector_params": {
                        "detect_sigma": detector.detect_sigma,
                        "min_area_px": detector.min_area_px},
                },
            }
            publish_env(f"sf/{site}/edge/{sensor_id}/hard", hard_env, qos=1)
        elif coasting:
            miss_streak_n += 1
        else:
            miss_streak_n = 0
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
        # M3：detect 帧发布失败 → journal 落盘（断网缓冲，恢复时 drain）
        env = build_detect_envelope(site, sensor_id, frame.ts,
                                    bus.next_seq(), {
            "frame_id": frame.frame_id,
            "frame_ts": frame.ts,  # 契约 §3：数据集时间轴
            "detections": payload,
        })
        if not publish_env(TOPIC_TEMPLATE.format(site=site,
                                                 sensor_id=sensor_id),
                           env, qos=1):
            journal.record(env, TOPIC_TEMPLATE.format(site=site,
                                                      sensor_id=sensor_id),
                           qos=1)
        n_frames += 1
        n_dets += len(payload)
        if n_frames % 250 == 0:
            rate = n_frames / (time.monotonic() - t0)
            log.info("已发 %d 帧 (%.1f fps 墙钟), 活跃轨 %d",
                     n_frames, rate, len(payload))
    bus.close()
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
