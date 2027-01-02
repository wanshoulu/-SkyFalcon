"""云巢入口：串起 bridge → fusion → threat → board + OTA。M1/M3 实现。

架构（单进程，asyncio 主循环 + paho 回调线程）：

  edge detect ──MQTT──> CloudBus.inbox ──主循环──> FusionEngine
                                                     │ 2Hz 聚合
                                              ThreatAssessor
                                                     │
                                          track/alert 消息 ──> board.ingest
                                                      │
                                               CloudBus.publish_*
  M3: hard/ota_ack ──> OtaManager ──> ota 下发（bus.publish_ota）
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
from cloud.fusion.stereo import STEREO_RIG, StereoFusion
from cloud.fusion.stereo import track_payload as stereo_payload
from cloud.ota_manager import OtaManager
from cloud.threat.assess import (
    DIST_CRITICAL,
    DIST_HIGH,
    DIST_MEDIUM,
    FORBIDDEN_ADVICE_KEYWORDS,
    RULESET_VERSION,
    ThreatAssessor,
    ThreatLevel,
    advice_for,
)
from cloud.threat.audit import append_alert_audit

# 场地约定（threat-assessment.md §2 + fusion.md §10 标定）：
# 核心区 = 画面中心（sim 1920×1080）；M1 的 (320,240)/400 是 640×480 时代
# 残留 —— M2 修正为真实几何（目标穿越中心时可触发 critical）。
CORE_POINTS = [(960.0, 540.0)]
VIEW_RADIUS = 1100.0    # 1920×1080 半对角线 √(960²+540²) ≈ 1101


def build_assessor() -> ThreatAssessor:
    """威胁评估器装配（可测）。

    场地几何默认 sim 1920×1080（CORE_POINTS/VIEW_RADIUS）；部署到
    其他分辨率（如 au410 640×512）时用环境变量覆盖：
      SF_CORE_POINTS='[[320,256]]'（JSON，像素坐标）
      SF_VIEW_RADIUS=410.0
    距离轴分母 = 视场半径（threat-assessment.md §2）——不随场地
    传递会系统性失真（Trae 审查 #1：此前 assess 内硬编码 400）。
    """
    import json

    core: list[tuple[float, float]] = CORE_POINTS
    radius = VIEW_RADIUS
    if os.environ.get("SF_CORE_POINTS"):
        raw = json.loads(os.environ["SF_CORE_POINTS"])
        core = [(float(x), float(y)) for x, y in raw]
    if os.environ.get("SF_VIEW_RADIUS"):
        radius = float(os.environ["SF_VIEW_RADIUS"])
    return ThreatAssessor(core_points=core, view_radius=radius)


def geometry_payload(assessor: ThreatAssessor) -> dict[str, Any]:
    """判据几何快照（E 三维 geofence）：board /api/geometry 数据源。

    展示与判据同源——tier 阈值直引 assess 常量（改判据分档后两视图
    自动同步）；ceil_m 取低空判据高度（立体警戒空域的低空带）。
    """
    from cloud.fusion.geo import SITE_CALIB

    return {
        "core_px": [list(c) for c in assessor.core_points],
        "view_radius_px": assessor.view_radius,
        "tiers": [{"level": "critical", "ratio": DIST_CRITICAL},
                  {"level": "high", "ratio": DIST_HIGH},
                  {"level": "medium", "ratio": DIST_MEDIUM}],
        "ceil_m": assessor.low_alt_m,
        "m_per_px": SITE_CALIB["m_per_px"],
        "img_center_px": list(SITE_CALIB["center_px"]),
    }

TRACK_HZ = 2.0        # 融合航迹发布节拍（契约 §1）
HEARTBEAT_S = 1.0     # 心跳周期
RF_ALERT_WINDOW_S = 2.0  # alert 判 rf-emission 的触发新鲜度窗（数据集秒）


def _now_iso() -> str:
    from datetime import UTC, datetime
    t = datetime.now(UTC)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def _ts_to_epoch(ts: str) -> float:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


# 回放会话回跳容差（数据集秒）。正常运行抖动为 ms 级；
# edge 容器 restart 策略下回放完成后自动重启，时间戳跳回起点（>30s 回跳）。
SESSION_RESET_S = 5.0


def _ts_iso_utc(dt: datetime) -> str:
    """datetime → 契约 §2 UTC ISO-8601（Z，毫秒）。"""
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _track_payload(t: FusedTrack, last_update_iso: str) -> dict[str, Any]:
    """FusedTrack → 契约 §4 data payload（v1.1 §4a geo + v1.5 §4b est）。"""
    from cloud.fusion.geo import pixel_to_geo
    from cloud.fusion.mono import altitude_offset, estimate

    # v1.5 §4b：有 EO bbox 尺寸 → 单目几何估计（契约声明：示意级）
    est = estimate(t.x, t.y, t.last_h_px) if t.last_h_px > 0 else None
    geo = pixel_to_geo(t.x, t.y,
                       alt_m=None if est is None
                       else pixel_to_geo(t.x, t.y)["alt_m"] + altitude_offset(est))
    return {
        "track_id": t.track_id,
        "state": {"x": round(t.x, 3), "y": round(t.y, 3),
                  "vx": round(t.vx, 3), "vy": round(t.vy, 3)},
        # 契约 §4：P 对角真实输出（审查 #7；元素序 {x,y,vx,vy}）
        "covariance_diag": [round(v, 3) for v in t.cov_diag],
        "last_update": last_update_iso,
        "sensor_ids": sorted(t.sensor_ids),
        "quality": round(t.quality, 3),
        "geo": geo,
        **({"est": est} if est is not None else {}),
    }


def _alert_payload(tid: str, level: ThreatLevel, detail: str,
                   reason: str = "intrusion-geofence",
                   axis_kind: str | None = None) -> dict[str, Any]:
    """契约 §5 data payload。合规红线：advice 只文本、payload 恒 null。

    M5 反制建议 v1：advice_for 按主触发轴细化文案（approach/loiter/
    low-alt → 场景化「请求何种人工动作」；距离/速度主轴 → M1 固定模板）。
    M5 全链路审计：ruleset 版本自证（contracts v1.6 增补，可选字段）。
    """
    advice = advice_for(level, axis_kind)
    assert not any(kw in advice for kw in FORBIDDEN_ADVICE_KEYWORDS)
    return {
        "alert_id": "",  # 调用方补
        "track_id": tid,
        "level": level.value,
        "reason": reason,
        "reason_detail": detail,
        "advice": advice,
        "advice_payload": None,
        "ruleset": RULESET_VERSION,
    }


def _rf_reason(rf_ctx: dict[str, Any] | None, msg_epoch: float) -> tuple[str, str]:
    """RF 触发新鲜（≤RF_ALERT_WINDOW_S）→ reason "rf-emission"（契约 §5）。

    返回 (reason, 追加 detail 片段)；无新鲜 RF 证据时 ("intrusion-geofence", "")。
    """
    if rf_ctx and abs(msg_epoch - rf_ctx["epoch"]) <= RF_ALERT_WINDOW_S:
        detail = (f"; RF 触发 {rf_ctx['band']} {rf_ctx['freq_mhz']:.0f}MHz "
                  f"{rf_ctx['power_dbm']:.0f}dBm")
        return "rf-emission", detail
    return "intrusion-geofence", ""


async def run(host: str = "127.0.0.1", port: int = 1883,
              site: str = "testbed", board_port: int = 8300) -> None:
    """M1/M3：MQTT 消费循环 + 融合 + 威胁 + 大屏 + OTA 闭环。"""
    import uvicorn

    from cloud.board import auth
    from cloud.board.server import create_app

    # 首次启动 bootstrap admin（SF_AUTH=off 时内部跳过）
    auth.bootstrap_admin()

    bus = CloudBus(host=host, port=port, site=site)
    fusion = FusionEngine()
    stereo = StereoFusion()   # 双站 3D 支路（v1.5 §4c；eo-a/eo-b 消息路由）
    assessor = build_assessor()
    ota = OtaManager(
        data_prefix=os.environ.get("SF_DATA_PREFIX"),
        hard_min=int(os.environ.get("SF_OTA_HARD_MIN", "3")),
        false_track_tolerance=int(os.environ.get(
            "SF_OTA_FALSE_TRACK_TOLERANCE", "2")),
        min_gain_pp=float(os.environ.get("SF_OTA_MIN_GAIN_PP", "5.0")),
        state_path=os.environ.get("SF_OTA_STATE"),
    )
    app = create_app()
    app.state.ota_snapshot = ota.snapshot  # board /api/ota 数据源
    app.state.geometry_snapshot = lambda: geometry_payload(assessor)  # /api/geometry
    ingest = app.state.ingest

    # 大屏先起（独立 task）
    server = uvicorn.Server(uvicorn.Config(
        app, host="0.0.0.0", port=board_port, log_level="warning"))
    server_task = asyncio.create_task(server.serve())

    bus.start()
    print(f"[cloud] bus started ({host}:{port}), board on :{board_port}")

    # 状态
    last_publish_epoch: float | None = None  # track 发布门控（数据集秒）
    last_heartbeat = 0.0
    last_levels: dict[str, ThreatLevel] = {}
    alert_seq = 0
    n_frames = 0
    frames_t0 = time.monotonic()
    replay_epoch_start: float | None = None  # 数据集时间轴 → 墙钟映射
    last_msg_epoch: float | None = None
    speed_est: float | None = None   # 实际回放倍率估计（状态条 G #13）
    last_meta_epoch: float | None = None
    last_meta_wall: float | None = None
    last_frame_ts: str | None = None  # 最新 detect 帧的数据集时间（ISO）
    session_no = 1
    rf_ctx: dict[str, Any] | None = None  # 最近 RF 触发上下文（alert 判据）
    ota_task: asyncio.Task | None = None   # 聚合寻优任务（单飞）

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
            if msg["type"] == "hard":
                ota.record_hard(msg["data"])
                # 难例计数后立即评估触发（不依赖后续 detect 帧——
                # 纯 hard 流也闭环；detect 分支 continue 会让纯难例
                # 场景的触发检查永远走不到）
                if (ota.should_retrain() and
                        (ota_task is None or ota_task.done())):
                    ota.retraining = True
                    ota_task = asyncio.create_task(
                        _push_ota(ota, bus, _now_iso()))
                continue
            if msg["type"] == "ota_ack":
                ota.record_ack(msg["data"])
                continue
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
                stereo.reset_time()
                last_publish_epoch = None  # 新会话重新对齐发布节拍
                await app.state.reset_lag()
            last_msg_epoch = msg_epoch
            if replay_epoch_start is None:
                replay_epoch_start = msg_epoch
                wall_epoch_start = wall_now
            replay_speed = float(os.environ.get("SF_REPLAY_SPEED", "1.0"))
            mapped_wall = wall_epoch_start + \
                (msg_epoch - replay_epoch_start) / replay_speed
            replay_lag_ms = (wall_now - mapped_wall) * 1000.0
            # 实际回放倍率估计（态势状态条 G #13）：数据集时间推进率
            # Δt_data/Δt_wall 的 EMA——不信任 SF_REPLAY_SPEED 声明值
            # （edge --speed 与 cloud env 可能不一致，推导值自愈口径
            # 分裂）。回跳（session reset）或异常样本直接丢弃。
            if (last_meta_epoch is not None and last_meta_wall is not None
                    and wall_now > last_meta_wall):
                inst = (msg_epoch - last_meta_epoch) / (wall_now - last_meta_wall)
                if 0.0 < inst < 50.0:
                    speed_est = inst if speed_est is None else \
                        0.8 * speed_est + 0.2 * inst
            last_meta_epoch = msg_epoch
            last_meta_wall = wall_now
            last_frame_ts = frame_ts
            n_frames += 1

            # track.last_update 用数据集时间轴（frame_ts；契约 §2a），
            # 保证大屏/评测可反推帧索引。v0.2 修复：用航迹自身的
            # last_update（最后一次量测时刻，多源下逐航迹独立），不再
            # 统一打当前消息的 frame_ts——否则 coasting 航迹的静默期
            # 被发布时刻掩盖，遮挡/丢源语义失真。
            # 双站 EO（eo-a/eo-b，契约 §4c）走 3D 融合支路；其余进 2D 引擎。
            # 两引擎 active 集并集发布（feed_detect 返回值即 active 集）。
            if msg.get("source") in STEREO_RIG:
                stereo.feed_detect(msg)
            else:
                fusion.feed_detect(msg)
            tracks = fusion.active_tracks()
            stereo_tracks = stereo.active_tracks()

            # RF 触发上下文刷新（v1.1 §3a triggers；alert 判据用）
            for trig in msg["data"].get("triggers", []):
                rf_ctx = {"epoch": msg_epoch, **trig}

            # 航迹级威胁评估 → 级别变化发 alert
            for t in (*tracks, *stereo_tracks):
                level = assessor.assess(t)
                prev = last_levels.get(t.track_id)
                if prev is not None and level != prev and level.value != "low":
                    alert_seq += 1
                    speed = (t.vx ** 2 + t.vy ** 2) ** 0.5
                    reason, rf_extra = _rf_reason(rf_ctx, msg_epoch)
                    # v2：触发轴标注（threat-assessment.md §2「reason
                    # 标注触发轴」）——距离/接近/徘徊判据进 reason_detail
                    axis = assessor.axis_reason.get(t.track_id, "")
                    detail = (f"级别 {prev.value}→{level.value}, "
                              f"速度 {speed:.0f}px/s, hits {t.hits}"
                              f"; {axis}{rf_extra}")
                    payload = _alert_payload(t.track_id, level, detail, reason,
                                              assessor.axis_kind.get(t.track_id))
                    payload["alert_id"] = f"A{_now_iso()[:10].replace('-', '')}-{alert_seq:04d}"
                    ts = _now_iso()
                    # M5 全链路审计：证据帧+规则版本落盘，审计先行于发布
                    # （写盘失败即整体失败——HITL 审计同款原则）
                    append_alert_audit(ts, payload, assessor, t)
                    bus.publish_alert(payload, ts)
                    await ingest({"schema": "sf.v1", "type": "alert",
                                  "ts": ts, "data": payload}, replay_lag_ms)
                last_levels[t.track_id] = level
            # last_levels 防泄漏：航迹消亡后 id 不复用（两引擎 id 单调
            # 递增），残留 entry 只进不出——7×24 回放下随轮次无限增长
            # （stereo 每轮新 D 序号，约 1-2 万 entry/天）。按当前活跃集
            # 裁剪；coast 中的航迹仍在 active_tracks() 内，不受影响。
            active_ids = {t.track_id for t in (*tracks, *stereo_tracks)}
            if len(active_ids) < len(last_levels):
                for tid in list(last_levels):
                    if tid not in active_ids:
                        del last_levels[tid]
                # v2：评估器内部状态（去抖/徘徊/轴标注）同款防泄漏
                assessor.prune(active_ids)

            # 2Hz 聚合发布 track。契约 §1 的 2Hz 指数据集时间轴节拍；
            # v0.2 修复：此前用墙钟门控，回放提速 speed>1 时输出分辨率
            # 随 speed 退化（4x 回放 → 0.5Hz 数据集时间），评测对系统
            # 真实输出能力欠采样。实机 speed=1 时两口径等价。
            if (last_publish_epoch is None
                    or msg_epoch - last_publish_epoch >= 1.0 / TRACK_HZ):
                last_publish_epoch = msg_epoch
                push_ts = _now_iso()
                publish_ts = push_ts
                payloads = [
                    _track_payload(
                        t, _ts_iso_utc(t.last_update)
                        if t.last_update is not None else publish_ts)
                    for t in tracks] + [stereo_payload(st)
                                        for st in stereo_tracks]
                bus.publish_track(payloads, push_ts)
                for p in payloads:
                    await ingest({"schema": "sf.v1", "type": "track",
                                  "ts": push_ts, "data": p}, replay_lag_ms)

            # 1Hz 心跳
            if wall_now - last_heartbeat >= HEARTBEAT_S:
                last_heartbeat = wall_now
                fps = n_frames / max(1e-9, wall_now - frames_t0)
                bus.publish_heartbeat(replay_lag_ms, fps, _now_iso())
                # 态势状态条注入（G #13）：数据源=fusion 寻优前缀、
                # 帧数/fps=detect 消费口径、倍率=推导值、数据集时间
                # =最新 frame_ts——值班员一眼看清「现在在演什么」
                app.state.update_meta(
                    source=ota.data_prefix, frames=n_frames,
                    fps=round(fps, 1), speed_est=speed_est,
                    data_ts=last_frame_ts)

            # M3 增量学习闭环：难例 → 云端聚合寻优（to_thread 隔离，
            # 不阻塞检测流消费；单飞：上一轮未完成不重复触发）。
            # hard 分支已有同款触发（纯难例流也闭环）；此处覆盖
            # detect 流路径（难例计数早已越过门槛的常态场景）。
            if (ota.should_retrain() and
                    (ota_task is None or ota_task.done())):
                ota.retraining = True
                push_ts = _now_iso()

                ota_task = asyncio.create_task(_push_ota(ota, bus, push_ts))

    finally:
        bus.stop()
        server.should_exit = True
        await asyncio.wait_for(server_task, timeout=5.0)


async def _push_ota(ota: OtaManager, bus: CloudBus, push_ts: str) -> None:
    """难例聚合 → 网格寻优（线程池隔离）→ OTA 下发。"""
    try:
        result = await asyncio.to_thread(ota.retrain)
    except Exception:  # noqa: BLE001 —— 寻优失败不拖死消费循环
        import traceback
        print("[cloud] OTA retrain 异常:")
        traceback.print_exc()
        result = None
    finally:
        ota.retraining = False
    if result is not None:
        try:
            bus.publish_ota(result, push_ts)
            print(f"[cloud] OTA {result['model_version']} pushed: "
                  f"{result['training_note']}")
        except Exception:  # noqa: BLE001
            import traceback
            print("[cloud] OTA publish 异常:")
            traceback.print_exc()

def main() -> None:
    host = os.environ.get("SF_BROKER_HOST", "127.0.0.1")
    port = int(os.environ.get("SF_BROKER_PORT", "1883"))
    site = os.environ.get("SF_SITE", "testbed")
    board_port = int(os.environ.get("SF_BOARD_PORT", "8300"))
    asyncio.run(run(host, port, site, board_port))


if __name__ == "__main__":
    main()
