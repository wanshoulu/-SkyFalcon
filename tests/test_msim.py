"""M2 多源仿真层单测：sim.msim 模型 + edge.msim_node 合并时间轴。

覆盖：外参往返恒等、雷达/声学/RF 流统计特性（σ/Pd/频率/滞后语义）、
seed 确定性、合并事件单调性、v1.1 契约合规（check_contracts 校验）。
设计依据：docs/02-tech-design/msim.md、fusion.md §8-§9。
"""

from __future__ import annotations

import numpy as np
import pytest

from edge.msim_node import _merged_events
from sim.msim import (
    ACOUSTIC_DEFAULT,
    RADAR_DEFAULT,
    SENSOR_EXTRINSICS,
    acoustic_stream,
    local_to_site,
    radar_stream,
    rf_stream,
    site_to_local,
)
from sim.render import EPOCH_START_S
from tools.check_contracts import ContractError, validate

N_FRAMES = 750  # 30s @ 25fps
FPS = 25


def _make_truth(present_after_s: float | None = None) -> np.ndarray:
    """合成真值：单目标匀速，可选中途离场。"""
    truth = np.zeros((N_FRAMES, 1, 3), dtype=np.float32)
    t_ax = np.arange(N_FRAMES) / FPS
    truth[:, 0, 0] = 1186.0 - 15.6 * t_ax
    truth[:, 0, 1] = 1.0 + 35.5 * t_ax
    truth[:, 0, 2] = 1.0
    if present_after_s is not None:
        truth[int(present_after_s * FPS):, 0, 2] = 0.0
    return truth


def _site_errs(msgs: list[dict], sensor_id: str, lag_s: float = 0.0,
               rate_hz: float = 5.0) -> np.ndarray:
    """把流消息的目标点迹映射回 site 系，与真值逐条比对（排除杂波）。"""
    truth = _make_truth()
    ext = SENSOR_EXTRINSICS[sensor_id]
    sigma = {"radar-01": RADAR_DEFAULT.sigma_px,
             "acoustic-01": ACOUSTIC_DEFAULT.sigma_px}[sensor_id]
    errs: list[tuple[float, float]] = []
    for i, m in enumerate(msgs):
        for det in m["detections"]:
            lx = det["bbox"][0] + sigma  # 足迹中心（w=2σ）
            ly = det["bbox"][1] + sigma
            sx, sy = local_to_site((lx, ly), ext)
            t_meas = i / rate_hz - lag_s
            fi = int(round(t_meas * FPS))
            if fi < 0 or fi >= N_FRAMES:
                continue
            tx, ty = truth[fi, 0, 0], truth[fi, 0, 1]
            if (tx - sx) ** 2 + (ty - sy) ** 2 < (6 * sigma) ** 2:  # 排除杂波
                errs.append((sx - tx, sy - ty))
    return np.asarray(errs)


def _envelope(source: str, data: dict) -> dict:
    return {"schema": "sf.v1", "type": "detect", "site": "testbed",
            "source": source, "ts": "2026-01-01T00:00:00.500Z", "seq": 1,
            "data": data}


# ---- 外参（fusion.md §9） -------------------------------------------------

@pytest.mark.parametrize("sensor_id", ["radar-01", "acoustic-01"])
def test_extrinsic_roundtrip_identity(sensor_id: str) -> None:
    """site→local→site 往返恒等（与 cloud 融合引擎注册表互逆）。"""
    ext = SENSOR_EXTRINSICS[sensor_id]
    for p in [(100.0, 200.0), (1186.0, 1.0), (960.0, 540.0), (0.0, 1080.0)]:
        q = site_to_local(p, ext)
        back = local_to_site(q, ext)
        assert back[0] == pytest.approx(p[0], abs=1e-9)
        assert back[1] == pytest.approx(p[1], abs=1e-9)


# ---- 雷达流 -----------------------------------------------------------------

def test_radar_rate_and_cov() -> None:
    msgs = list(radar_stream(_make_truth(), FPS, EPOCH_START_S))
    assert len(msgs) == 150  # 30s × 5Hz
    assert all(m["meas_type"] == "point" and m["frame"] == "local"
               for m in msgs)
    for m in msgs:
        for det in m["detections"]:
            assert det["meas_cov"] == [64.0, 64.0]
            assert det["tracker_status"] == "raw"


def test_radar_noise_stats() -> None:
    msgs = list(radar_stream(_make_truth(), FPS, EPOCH_START_S))
    errs = _site_errs(msgs, "radar-01")
    assert len(errs) > 120  # Pd=0.9 → ~135
    mean = errs.mean(axis=0)
    std = errs.std(axis=0)
    assert abs(mean[0]) < 3.0 and abs(mean[1]) < 3.0  # 无偏（σ=8）
    assert 6.0 < std[0] < 10.5 and 6.0 < std[1] < 10.5
    # 杂波存在性：总点迹 > 目标点迹
    n_total = sum(len(m["detections"]) for m in msgs)
    assert n_total > len(errs)


def test_radar_target_absent_no_dets() -> None:
    truth = _make_truth(present_after_s=15.0)
    msgs = list(radar_stream(truth, FPS, EPOCH_START_S))
    # 15s 后只剩杂波（≈0.5/s × 15s ≈ 7）；15s 前目标点迹 ≈ 0.9×75
    n_after = sum(len(m["detections"]) for m in msgs[75:])
    n_before = sum(len(m["detections"]) for m in msgs[:75])
    assert n_before > 55
    assert n_after < 20


# ---- 声学流 -----------------------------------------------------------------

def test_acoustic_lag_semantics() -> None:
    msgs = list(acoustic_stream(_make_truth(), FPS, EPOCH_START_S))
    assert len(msgs) == 150
    # ts 滞后：第 k 条 frame_ts = epoch + k/5 − 0.2（k≥1 后 ≥0）
    from datetime import UTC, datetime

    from edge.msim_node import _parse_iso
    epoch = datetime.fromtimestamp(EPOCH_START_S, tz=UTC)
    t0 = (_parse_iso(msgs[0]["frame_ts"]) - epoch).total_seconds()
    assert t0 == pytest.approx(-0.2, abs=1e-6)
    t5 = (_parse_iso(msgs[5]["frame_ts"]) - epoch).total_seconds()
    assert t5 == pytest.approx(5.0 / 5.0 - 0.2, abs=1e-6)
    # 取值对齐：量测误差相对 truth(t − lag) 无偏
    errs = _site_errs(msgs, "acoustic-01", lag_s=ACOUSTIC_DEFAULT.lag_s)
    assert len(errs) > 90  # Pd=0.8 → ~117
    mean = errs.mean(axis=0)
    std = errs.std(axis=0)
    assert abs(mean[0]) < 15.0 and abs(mean[1]) < 15.0  # σ=45 → 3σ/√117
    assert 35.0 < std[0] < 56.0 and 35.0 < std[1] < 56.0
    # cov 大（粗定位）
    for m in msgs:
        for det in m["detections"]:
            assert det["meas_cov"] == [2025.0, 2025.0]


# ---- RF 流 ------------------------------------------------------------------

def test_rf_stream_shape() -> None:
    msgs = list(rf_stream(_make_truth(), FPS, EPOCH_START_S))
    assert len(msgs) == 30  # 30s × 1Hz
    assert all(m["detections"] == [] for m in msgs)
    trig = [t for m in msgs for t in m["triggers"]]
    assert len(trig) >= 25  # P=0.95
    for t in trig:
        assert 2402.0 <= t["freq_mhz"] <= 2483.0
        assert 15.0 <= t["power_dbm"] <= 25.0
        assert t["band"] == "ism-2g4"


def test_rf_no_trigger_when_absent() -> None:
    truth = _make_truth(present_after_s=10.0)
    msgs = list(rf_stream(truth, FPS, EPOCH_START_S))
    n_after = sum(1 for m in msgs[10:] if m["triggers"])
    assert n_after == 0


# ---- 确定性与合并时间轴 ------------------------------------------------------

def test_seed_determinism() -> None:
    truth = _make_truth()
    a = list(radar_stream(truth, FPS, EPOCH_START_S))
    b = list(radar_stream(truth, FPS, EPOCH_START_S))
    assert a == b
    c = list(acoustic_stream(truth, FPS, EPOCH_START_S))
    d = list(acoustic_stream(truth, FPS, EPOCH_START_S))
    assert c == d


def test_merged_events_monotonic_and_lagged() -> None:
    events = _merged_events(_make_truth(), FPS, EPOCH_START_S)
    assert len(events) == 150 + 150 + 30
    ts_seq = [t for t, _, _ in events]
    assert ts_seq == sorted(ts_seq)  # 单调（允许持平）
    # 声学事件滞后：k=5 的声学事件 t = 0.8，应晚于 k=4 的雷达事件 t = 0.8？——
    # 合并后不比较同 k；改验证 acoustic 首事件为全局最小（t = −0.2）
    assert events[0][1] == "acoustic-01"
    assert events[0][0] == pytest.approx(-0.2, abs=1e-6)
    # sensor_id 集合
    assert {sid for _, sid, _ in events} == {"radar-01", "acoustic-01", "rf-01"}


# ---- v1.1 契约合规 -----------------------------------------------------------

def test_streams_contract_validate() -> None:
    truth = _make_truth()
    for sid, stream in (("radar-01", radar_stream(truth, FPS, EPOCH_START_S)),
                        ("acoustic-01", acoustic_stream(truth, FPS, EPOCH_START_S)),
                        ("rf-01", rf_stream(truth, FPS, EPOCH_START_S))):
        for m in stream:
            data: dict = {"frame_id": m["frame_id"], "frame_ts": m["frame_ts"],
                          "detections": m["detections"]}
            if sid == "rf-01":
                data["triggers"] = m["triggers"]
            else:
                data["meas_type"] = m["meas_type"]
                data["frame"] = m["frame"]
            validate(_envelope(sid, data))  # 不抛即通过


def test_contract_rejects_bad_trigger() -> None:
    truth = _make_truth()
    m = next(iter(rf_stream(truth, FPS, EPOCH_START_S)))
    data = {"frame_id": m["frame_id"], "frame_ts": m["frame_ts"],
            "detections": [], "triggers": [{"freq_mhz": 9000.0,
                                            "power_dbm": 18.0,
                                            "band": "ism-2g4"}]}
    with pytest.raises(ContractError):
        validate(_envelope("rf-01", data))
