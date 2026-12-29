"""M2 融合引擎单测：v0.2 语义（逐传感器 OOSM / 逐量测 R / local→site / geo）。

覆盖：外参互逆（cloud↔sim 两表数值一致）、点迹坐标还原、逐量测 R 生效、
声学滞后量测不丢（传感器内序正常）、遮挡窗内多源补位（EO 断、radar 连）、
geo 换算往返、契约校验（track.geo / alert.reason=rf-emission）。
设计依据：fusion.md §8-§10、contracts-v1 §3a/§4a/§5。
"""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from cloud.fusion.engine import FusionEngine, _meas_r
from cloud.fusion.extrinsics import SENSOR_EXTRINSICS as CLOUD_EXT
from cloud.fusion.extrinsics import local_to_site as cloud_local_to_site
from cloud.fusion.geo import pixel_to_geo
from sim.msim import SENSOR_EXTRINSICS as SIM_EXT
from sim.msim import site_to_local
from sim.render import EPOCH_START_S, iso_utc
from tools.check_contracts import ContractError, validate

_EPOCH = datetime.fromtimestamp(EPOCH_START_S, tz=UTC)


def _detect(sensor_id: str, ts_s: float, dets: list[dict],
            frame: str = "site", triggers: list | None = None) -> dict:
    data: dict = {"frame_id": int(ts_s * 10),
                  "frame_ts": iso_utc(EPOCH_START_S + ts_s),
                  "detections": dets, "frame": frame}
    if triggers is not None:
        data["triggers"] = triggers
    return {
        "schema": "sf.v1", "type": "detect", "site": "testbed",
        "source": sensor_id, "ts": iso_utc(EPOCH_START_S + ts_s), "seq": 1,
        "data": data,
    }


def _pt_det(x: float, y: float, cov: tuple[float, float], tid: str = "R1",
            conf: float = 0.9) -> dict:
    return {"track_id": tid, "bbox": [x, y, 0.0, 0.0], "cls": "uav",
            "conf": conf, "tracker_status": "raw", "meas_cov": list(cov)}


def _bbox_det(x: float, y: float, w: float = 20.0, h: float = 20.0) -> dict:
    return {"track_id": "1", "bbox": [x - w / 2, y - h / 2, w, h], "cls": "uav",
            "conf": 0.9, "tracker_status": "confirmed"}


# ---- 外参两表一致性（cloud 副本 vs sim 真理源） ------------------------------

def test_extrinsics_tables_match() -> None:
    assert CLOUD_EXT == SIM_EXT


@pytest.mark.parametrize("sensor_id", ["radar-01", "acoustic-01"])
def test_cloud_site_transform_inverse_of_sim(sensor_id: str) -> None:
    """cloud.extrinsics.local_to_site 是 sim.site_to_local 的逆。

    v0.2 教训：此前本测试误从 sim.msim 导入 local_to_site（sim 自身互逆
    正确），跑在链路里的 cloud 副本从未被覆盖——旋转同向 bug 漏网，导致
    e2e 多源航迹碎片化。现在直测 cloud 侧函数。
    """
    ext = SIM_EXT[sensor_id]
    for p in [(100.0, 200.0), (1186.0, 1.0), (500.0, 700.0)]:
        q = site_to_local(p, ext)
        back = cloud_local_to_site(q, ext)
        assert back[0] == pytest.approx(p[0], abs=1e-9)
        assert back[1] == pytest.approx(p[1], abs=1e-9)


# ---- 逐量测 R ----------------------------------------------------------------

def test_meas_r_prefers_meas_cov() -> None:
    det = _pt_det(0, 0, (64.0, 2025.0))
    assert _meas_r(det) == (64.0, 2025.0)


def test_meas_r_eo_area_driven() -> None:
    # 20×20 → σ = 3 + 60/20 = 6 → R = 36（fusion.md §11 au410 校准）
    assert _meas_r(_bbox_det(0, 0, 20.0, 20.0)) == (36.0, 36.0)
    # 10×10 → σ = 3 + 6 = 9 → R = 81
    assert _meas_r(_bbox_det(0, 0, 10.0, 10.0)) == (81.0, 81.0)
    # 40×40 → σ = 3 + 1.5 = 4.5 → R = 20.25
    assert _meas_r(_bbox_det(0, 0, 40.0, 40.0)) == (20.25, 20.25)


def test_meas_r_rejects_bad_cov_fallback() -> None:
    det = _pt_det(0, 0, (64.0, 2025.0))
    det["meas_cov"] = [-1.0, 9.0]  # 非法 → 回退面积驱动（bbox 0×0 → area clamp）
    r = _meas_r(det)
    assert r[0] > 0 and r[1] > 0


# ---- 回放会话回跳：冻结航迹清空（v0.3 修复） ----------------------------------

def test_session_reset_clears_frozen_tracks() -> None:
    """回放循环重启（ts 跳回起点）→ reset_time() 冻结轨全清。

    v0.3 前回归：reset_time 只清 OOSM 基准，旧轨 last_update 相对新
    时间轴在「未来」，miss_s < 0 → 永不满足 delete_after_s → 每轮回放
    冻结一批死轨（演示栈实测 18 分钟堆 115 条鬼影，云端持续 publish
    回大屏）。修复语义：会话 = 新世界，航迹全清；track_id 全局单调
    保留（契约 §4），新会话起新 id。
    """
    eng = FusionEngine()
    # 第一轮：4 帧确认一条轨
    for i, x in enumerate((100.0, 105.0, 110.0, 115.0)):
        eng.feed_detect(_detect("eo-ir-01", i * 0.2, [_bbox_det(x, 100.0)]))
    first = eng.active_tracks()
    assert [t.track_id for t in first] == ["T1"]

    # 回放重启：主循环检测 ts 大幅回跳（SESSION_RESET_S）→ reset_time
    eng.reset_time()
    assert eng.active_tracks() == [], "冻结轨应全清"

    # 新会话：目标重飞 → 新轨，id 单调（> 旧 id）
    for i, x in enumerate((200.0, 205.0, 210.0, 215.0)):
        tracks = eng.feed_detect(
            _detect("eo-ir-01", 0.04 + i * 0.2, [_bbox_det(x, 300.0)]))
    assert [t.track_id for t in tracks] == ["T2"]
    assert int(tracks[0].track_id[1:]) > 1, "track_id 必须全局单调"


def test_frozen_track_without_reset_never_expires() -> None:
    """回归护栏：不 reset 时，ts 倒流后旧轨 miss_s<0 永不过期。

    这条测试钉住根因行为（消亡条件对负 miss_s 失效），证明
    reset_time 清空是必要修复而非风格选择。
    """
    eng = FusionEngine(delete_after_s=1.5)
    for i, x in enumerate((100.0, 105.0, 110.0)):
        eng.feed_detect(_detect("eo-ir-01", 10.0 + i * 0.2, [_bbox_det(x, 100.0)]))
    # ts 回跳（新轮 0.04s 起）但未 reset：旧轨 last_update=10.4s 在未来
    eng.feed_detect(_detect("eo-ir-01", 0.04, [_bbox_det(500.0, 500.0)]))
    eng.feed_detect(_detect("eo-ir-01", 2.0, [_bbox_det(505.0, 505.0)]))
    # T1 冻结未被 delete_after_s 出清（miss_s 负 → 条件永不成立）
    assert any(t.track_id == "T1" for t in eng.active_tracks())


# ---- 逐传感器 OOSM 与声学滞后 ------------------------------------------------

def test_acoustic_lag_not_dropped() -> None:
    """声学 ts 落后全局（0.2s）但按传感器内序到达 → 融合（不 OOSM 丢）。"""
    eng = FusionEngine()
    # EO 3 帧确认航迹（t=0.0/0.04/0.08）
    for t in (0.0, 0.04, 0.08):
        eng.feed_detect(_detect("eo-ir-01", t, [_bbox_det(1000.0, 500.0)]))
    # 声学 t=4.0 消息（量测时刻 3.8）
    eng.feed_detect(_detect("acoustic-01", 3.8,
                            [_pt_det(940.0, 632.0, (2025.0, 2025.0), tid="A1")],
                            frame="local"))
    # 同传感器再来一条更早 ts → OOSM 丢（传感器内乱序）
    n_before = eng._last_ts["acoustic-01"]  # noqa: SLF001
    eng.feed_detect(_detect("acoustic-01", 3.6, [_pt_det(0, 0, (1, 1))],
                            frame="local"))
    assert eng._last_ts["acoustic-01"] == n_before  # noqa: SLF001
    # EO 航迹仍存在（声学滞后未触发删除）
    assert any(t.track_id == "T1" for t in eng.active_tracks())


def test_multisensor_fusion_merge() -> None:
    """EO + radar 双源同目标 → 单一融合航迹、双 sensor_ids。"""
    eng = FusionEngine()
    for i in range(6):  # 0.24s，EO 25fps 6 帧
        t = i * 0.04
        x = 1000.0 + 40.0 * t
        eng.feed_detect(_detect("eo-ir-01", t, [_bbox_det(x, 500.0)]))
    # radar 5Hz：目标真值在 site (1186,1) 附近 → local 点迹
    p_local = site_to_local((1010.0, 500.0), SIM_EXT["radar-01"])
    eng.feed_detect(_detect("radar-01", 0.24,
                            [_pt_det(p_local[0], p_local[1], (64.0, 64.0))],
                            frame="local"))
    tracks = eng.active_tracks()
    assert len(tracks) == 1, "双源应融成一条航迹"
    assert tracks[0].sensor_ids == {"eo-ir-01", "radar-01"}
    # 融合位置接近真值（radar 点迹还原到 site 系）
    assert tracks[0].x == pytest.approx(1010.0, abs=30.0)
    assert tracks[0].y == pytest.approx(500.0, abs=30.0)


# ---- 遮挡鲁棒性（EO 断、radar 维持） -----------------------------------------

def test_occlusion_radar_sustains_track() -> None:
    """EO 盲 4s（msim.md 遮挡窗）期间 radar 5Hz 点迹维持航迹不死。"""
    eng = FusionEngine(confirm_hits=3)
    # 起始：EO 确认航迹（t=0..0.6）
    for i in range(15):
        t = i * 0.04
        x = 1000.0 + 40.0 * t
        eng.feed_detect(_detect("eo-ir-01", t, [_bbox_det(x, 500.0)]))
    # EO 停（遮挡 10-14s 模拟）：radar 5Hz 从 0.8 到 4.0s 持续
    for k in range(1, 17):
        t = 0.8 + k * 0.2
        true = (1000.0 + 40.0 * t, 500.0)
        p_local = site_to_local(true, SIM_EXT["radar-01"])
        eng.feed_detect(_detect("radar-01", t,
                                [_pt_det(p_local[0], p_local[1], (64.0, 64.0))],
                                frame="local"))
    tracks = eng.active_tracks()
    assert len(tracks) == 1, "radar 单独维持航迹"
    assert "radar-01" in tracks[0].sensor_ids
    # 位置跟住真值
    assert tracks[0].x == pytest.approx(1000.0 + 40.0 * 4.0, abs=50.0)


# ---- geo 换算 ----------------------------------------------------------------

def test_pixel_to_geo_center_and_offset() -> None:
    # 视场中心 → 站点坐标
    g = pixel_to_geo(960.0, 540.0)
    assert g["lat"] == pytest.approx(39.9042, abs=1e-9)
    assert g["lon"] == pytest.approx(116.4074, abs=1e-9)
    assert g["alt_m"] == 50.0
    # 北移 100px = 5m → Δlat ≈ 5/111320
    g2 = pixel_to_geo(960.0, 440.0)
    assert g2["lat"] > g["lat"]
    assert (g2["lat"] - g["lat"]) == pytest.approx(5.0 / 111320.0, abs=1e-7)
    # 东移 100px = 5m → Δlon ≈ 5/(111320·cos39.9)
    g3 = pixel_to_geo(1060.0, 540.0)
    assert g3["lon"] > g["lon"]


# ---- 契约校验（track.geo / alert rf-emission） --------------------------------

def test_track_geo_contract_valid() -> None:
    g = pixel_to_geo(1186.0, 1.0)
    msg = {
        "schema": "sf.v1", "type": "track", "site": "testbed",
        "source": "fusion-01", "ts": iso_utc(EPOCH_START_S + 5.0), "seq": 1,
        "data": {
            "track_id": "T18", "state": {"x": 1.0, "y": 2.0, "vx": 3.0, "vy": 4.0},
            "covariance_diag": [0, 0, 0, 0],
            "last_update": iso_utc(EPOCH_START_S + 5.0),
            "sensor_ids": ["radar-01", "acoustic-01"],
            "quality": 0.9,
            "geo": g,
        },
    }
    validate(msg)


def test_alert_rf_emission_contract_valid() -> None:
    msg = {
        "schema": "sf.v1", "type": "alert", "site": "testbed",
        "source": "fusion-01", "ts": iso_utc(EPOCH_START_S + 6.0), "seq": 1,
        "data": {
            "alert_id": "A20260101-0001", "track_id": "T3", "level": "high",
            "reason": "rf-emission",
            "reason_detail": "级别 low→high; RF 触发 ism-2g4 2440MHz 18dBm",
            "advice": "建议通知安保值班负责人，做好复核与上报准备",
            "advice_payload": None,
        },
    }
    validate(msg)


def test_alert_geo_bad_rejected() -> None:
    msg = {
        "schema": "sf.v1", "type": "track", "site": "testbed",
        "source": "fusion-01", "ts": iso_utc(EPOCH_START_S + 5.0), "seq": 1,
        "data": {
            "track_id": "T18", "state": {"x": 1.0, "y": 2.0, "vx": 3.0, "vy": 4.0},
            "covariance_diag": [0, 0, 0, 0],
            "last_update": iso_utc(EPOCH_START_S + 5.0),
            "sensor_ids": ["radar-01"], "quality": 0.9,
            "geo": {"lat": 200.0, "lon": 0.0, "alt_m": 50.0},  # 非法 lat
        },
    }
    with pytest.raises(ContractError):
        validate(msg)


# ---- msim 流驱动引擎的端到端单元级链路 ----------------------------------------

def test_full_streams_fusion_single_track() -> None:
    """三源流（eo 简化 bbox + radar + acoustic）→ 单航迹、三 sensor_ids。

    三源消息按 frame_ts 时间交织喂引擎（真实消费序），而非分批串行。
    """
    from datetime import datetime

    from sim.msim import acoustic_stream, radar_stream

    truth = _make_truth()
    eng = FusionEngine()

    def _ts(m: dict) -> datetime:
        return datetime.fromisoformat(
            m["frame_ts"].replace("Z", "+00:00"))

    # EO：真值直接当 bbox（无噪声）
    eo_msgs = []
    for fi in range(0, 750, 5):  # 5fps 抽帧（轻量）
        t = fi / 25.0
        row = truth[fi, 0]
        if row[2] > 0.5:
            eo_msgs.append((t, [_bbox_det(row[0], row[1])]))

    events: list[tuple[float, str, list[dict], str]] = []
    for t, dets in eo_msgs:
        events.append((t, "eo-ir-01", dets, "site"))
    for m in radar_stream(truth, 25, EPOCH_START_S):
        events.append((_stream_ts_s(m), "radar-01", m["detections"], "local"))
    for m in acoustic_stream(truth, 25, EPOCH_START_S):
        events.append((_stream_ts_s(m), "acoustic-01", m["detections"], "local"))
    events.sort(key=lambda e: (e[0], e[1]))

    for t, sensor_id, dets, frame in events:
        if dets:
            eng.feed_detect(_detect(sensor_id, t, dets, frame))
    # 最终航迹集合：主航迹 + 可能的少量杂波短命轨（<3 hits 不输出）
    tracks = eng.active_tracks()
    assert tracks, "应有融合航迹输出"
    main = max(tracks, key=lambda t: t.hits)
    assert main.sensor_ids >= {"eo-ir-01", "radar-01", "acoustic-01"}, \
        f"主航迹应三源融合: {main.sensor_ids}"
    # 主航迹位置跟住真值终点
    fin = truth[-1, 0]
    assert main.x == pytest.approx(fin[0], abs=60.0)
    assert main.y == pytest.approx(fin[1], abs=60.0)


def _make_truth() -> np.ndarray:
    truth = np.zeros((750, 1, 3), dtype=np.float32)
    t_ax = np.arange(750) / 25.0
    truth[:, 0, 0] = 1186.0 - 15.6 * t_ax
    truth[:, 0, 1] = 1.0 + 35.5 * t_ax
    truth[:, 0, 2] = 1.0
    return truth


def _stream_ts_s(m: dict) -> float:
    """msim 流消息 frame_ts（ISO）→ 距 epoch 的秒数。"""
    from datetime import datetime

    ts = datetime.fromisoformat(m["frame_ts"].replace("Z", "+00:00"))
    return ts.timestamp() - EPOCH_START_S
