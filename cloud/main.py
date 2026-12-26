"""云巢入口：串起 bridge → fusion → threat → board。M1 实现。

架构（单进程，asyncio 主循环 + paho 回调线程）：

  edge detect ──MQTT──> CloudBus.inbox ──主循环──> FusionEngine
                                                     │ 2Hz 聚合
                                              ThreatAssessor
                                                     │
                                          track/alert 消息 ──> board.ingest
                                                     │
                                              CloudBus.publish_*
"""

from __future__ import annotations

import asyncio
import os
import queue
import time
from datetime import datetime
from typing import Any

from cloud.bridge.mqtt_sub import CloudBus
from cloud.fusion.engine import FusedTrack, FusionEngine
from cloud.threat.assess import (
    ADVICE_TEMPLATES,
    FORBIDDEN_ADVICE_KEYWORDS,
    ThreatAssessor,
    ThreatLevel,
)

# M1 场地约定（threat-assessment.md §2）：核心区 = 画面中心
CORE_POINTS = [(320.0, 240.0)]

TRACK_HZ = 2.0        # 融合航迹发布节拍（契约 §1）
HEARTBEAT_S = 1.0     # 心跳周期


def _now_iso() -> str:
    from datetime import UTC, datetime
    t = datetime.now(UTC)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def _ts_to_epoch(ts: str) -> float:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


# 回放会话回跳容差（数据集秒）。正常运行抖动为 ms 级；
# edge 容器 restart 策略下回放完成后自动重启，时间戳跳回起点（>30s 回跳）。
SESSION_RESET_S = 5.0


def _track_payload(t: FusedTrack, last_update_iso: str) -> dict[str, Any]:
    """FusedTrack → 契约 §4 data payload。"""
    return {
        "track_id": t.track_id,
        "state": {"x": round(t.x, 3), "y": round(t.y, 3),
                  "vx": round(t.vx, 3), "vy": round(t.vy, 3)},
        "covariance_diag": [0.0, 0.0, 0.0, 0.0],  # M1 简化：滤波器协方差不外发
        "last_update": last_update_iso,
        "sensor_ids": sorted(t.sensor_ids),
        "quality": round(t.quality, 3),
    }


def _alert_payload(tid: str, level: ThreatLevel, detail: str) -> dict[str, Any]:
    """契约 §5 data payload。合规红线：advice 只文本、payload 恒 null。"""
    advice = ADVICE_TEMPLATES[level]
    assert not any(kw in advice for kw in FORBIDDEN_ADVICE_KEYWORDS)
    return {
        "alert_id": "",  # 调用方补
        "track_id": tid,
        "level": level.value,
        "reason": "intrusion-geofence",
        "reason_detail": detail,
        "advice": advice,
        "advice_payload": None,
    }


async def run(host: str = "127.0.0.1", port: int = 1883,
              site: str = "testbed", board_port: int = 8300) -> None:
    """M1：MQTT 消费循环 + 融合 + 威胁 + 大屏服务（uvicorn）。"""
    import uvicorn

    from cloud.board.server import create_app

    bus = CloudBus(host=host, port=port, site=site)
    fusion = FusionEngine()
    assessor = ThreatAssessor(core_points=CORE_POINTS)
    app = create_app()
    ingest = app.state.ingest

    # 大屏先起（独立 task）
    server = uvicorn.Server(uvicorn.Config(
        app, host="0.0.0.0", port=board_port, log_level="warning"))
    server_task = asyncio.create_task(server.serve())

    bus.start()
    print(f"[cloud] bus started ({host}:{port}), board on :{board_port}")

    # 状态
    last_publish = 0.0
    last_heartbeat = 0.0
    last_levels: dict[str, ThreatLevel] = {}
    alert_seq = 0
    n_frames = 0
    frames_t0 = time.monotonic()
    replay_epoch_start: float | None = None  # 数据集时间轴 → 墙钟映射
    last_msg_epoch: float | None = None
    session_no = 1

    try:
        while True:
            loop = asyncio.get_event_loop()
            try:
                # block 最多 0.2s；空转时让位给 board/uvicorn task
                msg = await loop.run_in_executor(
                    None, bus.inbox.get, True, 0.2)
            except queue.Empty:
                await asyncio.sleep(0)  # yield 给 server task
                continue
            wall_now = time.monotonic()
            if msg["type"] != "detect":
                continue
            # 回放延迟口径（契约 §2a）：
            # detect 帧时间戳 frame_ts 反映数据集时间轴（真实物理时间），
            # 回放加速因子 REPLAY_SPEED 下：
            #   wall_of(ts) = wall_start + (ts - ts_start) / REPLAY_SPEED
            # E2E lag = wall_now - wall_of(frame_ts)，恒 ≥ 0（真实延迟）。
            frame_ts = msg["data"].get("frame_ts", msg["ts"])
            msg_epoch = _ts_to_epoch(frame_ts)
            # 会话检测：相对「上一帧」大幅回跳 = edge 回放重启 →
            # 重置时间轴映射与融合时间基准，否则 lag 映射失真
            # （旧 wall_epoch 钉死 → lag 爆炸）且融合 OOSM 丢弃。
            if (replay_epoch_start is not None
                    and last_msg_epoch is not None
                    and msg_epoch < last_msg_epoch - SESSION_RESET_S):
                session_no += 1
                print(f"[cloud] replay session #{session_no}: "
                      f"time jumped back, re-epoch")
                replay_epoch_start = msg_epoch
                wall_epoch_start = wall_now
                fusion.reset_time()
                await app.state.reset_lag()
            last_msg_epoch = msg_epoch
            if replay_epoch_start is None:
                replay_epoch_start = msg_epoch
                wall_epoch_start = wall_now
            replay_speed = float(os.environ.get("SF_REPLAY_SPEED", "1.0"))
            mapped_wall = wall_epoch_start + \
                (msg_epoch - replay_epoch_start) / replay_speed
            replay_lag_ms = (wall_now - mapped_wall) * 1000.0
            n_frames += 1

            # track.last_update 用数据集时间轴（frame_ts；契约 §2a），
            # 保证大屏/评测可反推帧索引。
            last_update_iso = frame_ts
            tracks = fusion.feed_detect(msg)

            # 航迹级威胁评估 → 级别变化发 alert
            for t in tracks:
                level = assessor.assess(t)
                prev = last_levels.get(t.track_id)
                if prev is not None and level != prev and level.value != "low":
                    alert_seq += 1
                    speed = (t.vx ** 2 + t.vy ** 2) ** 0.5
                    detail = (f"级别 {prev.value}→{level.value}, "
                              f"速度 {speed:.0f}px/s, hits {t.hits}")
                    payload = _alert_payload(t.track_id, level, detail)
                    payload["alert_id"] = f"A{_now_iso()[:10].replace('-', '')}-{alert_seq:04d}"
                    ts = _now_iso()
                    bus.publish_alert(payload, ts)
                    await ingest({"schema": "sf.v1", "type": "alert",
                                  "ts": ts, "data": payload}, replay_lag_ms)
                last_levels[t.track_id] = level

            # 2Hz 聚合发布 track
            if wall_now - last_publish >= 1.0 / TRACK_HZ:
                last_publish = wall_now
                ts = _now_iso()
                payloads = [_track_payload(t, last_update_iso) for t in tracks]
                bus.publish_track(payloads, ts)
                for p in payloads:
                    await ingest({"schema": "sf.v1", "type": "track",
                                  "ts": ts, "data": p}, replay_lag_ms)

            # 1Hz 心跳
            if wall_now - last_heartbeat >= HEARTBEAT_S:
                last_heartbeat = wall_now
                fps = n_frames / max(1e-9, wall_now - frames_t0)
                bus.publish_heartbeat(replay_lag_ms, fps, _now_iso())

    finally:
        bus.stop()
        server.should_exit = True
        await asyncio.wait_for(server_task, timeout=5.0)


def main() -> None:
    host = os.environ.get("SF_BROKER_HOST", "127.0.0.1")
    port = int(os.environ.get("SF_BROKER_PORT", "1883"))
    site = os.environ.get("SF_SITE", "testbed")
    board_port = int(os.environ.get("SF_BOARD_PORT", "8300"))
    asyncio.run(run(host, port, site, board_port))


if __name__ == "__main__":
    main()


if __name__ == "__main__":
    main()
