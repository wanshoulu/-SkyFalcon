"""契约校验器：对 sf.v1 四种消息做 schema + 语义校验（纯标准库）。

对应文档：docs/01-architecture/contracts-v1.md（字段语义一一对应）。
被 tests/test_contracts.py 覆盖。变更流程：先改文档 → 再改本文件 → 再补测试。

用法：
    python tools/check_contracts.py            # 校验全部内置样例
    python tools/check_contracts.py msg.json   # 校验单个消息文件
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# ---------- 契约常量（contracts-v1） ----------

SCHEMA_VERSION = "sf.v1"
TYPES = ("detect", "track", "alert", "heartbeat", "hard", "ota", "ota_ack")
LEVELS = ("low", "medium", "high", "critical")
TRACKER_STATUSES = ("confirmed", "tentative", "coasting", "raw")
CLS_M1 = ("uav",)

# v1.1 增补（contracts-v1 §3a/§4a）：全部可选，缺省即 M1 语义
MEAS_TYPES = ("bbox", "point")
FRAMES = ("site", "local")
RF_BANDS = ("ism-2g4", "ism-5g8")
RF_FREQ_MHZ = (900.0, 6000.0)
RF_POWER_DBM = (-20.0, 40.0)

# v1.2 增补（contracts-v1 §6a/§6b/§6c）：M3 边云闭环三消息
HARD_TRIGGERS = ("track-lost", "miss-streak")
OTA_SIGMA_RANGE = (1.5, 4.0)
OTA_MIN_AREA_RANGE = (2, 16)
OTA_SPEED_GATE_RANGE = (0.0, 2.0)

# v1.5 增补（contracts-v1 §4b/§4c）：M4 三维空间建模（可选，缺省=既有语义）
EST_METHODS = ("mono-geometry",)
POS3D_METHODS = ("stereo",)
RANGE_M_BOUNDS = (0.5, 5000.0)     # 单目尺寸先验测距合理域（米）
SIGMA_M_BOUNDS = (0.1, 1000.0)     # 1σ 不确定度合理域（米）
ANGLE_DEG_BOUNDS = (-90.0, 90.0)   # az/el 半球域（度）
SIZE_PRIOR_BOUNDS = (0.05, 5.0)    # 目标尺寸先验（米）
ENU_M_BOUNDS = (-10000.0, 10000.0) # ENU 坐标域（米）

TS_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,3})?Z$"
)

# advice 执行指令关键词黑名单（risk-register R01 细则；与 cloud.threat.assess 保持一致）
FORBIDDEN_ADVICE_KEYWORDS = (
    "干扰", "jammer", "诱骗", "spoof", "摧毁", "打击", "laser", "kinetic",
)


class ContractError(Exception):
    """契约违规：消息字段/语义不符合 contracts-v1。"""


# ---------- 字段级校验 ----------

def _require(d: dict, key: str, types: tuple, where: str) -> None:
    if key not in d:
        raise ContractError(f"{where}: missing field '{key}'")
    v = d[key]
    if not isinstance(v, types):
        raise ContractError(f"{where}: field '{key}' type {type(v).__name__} != {types}")
    if isinstance(types, tuple) and str in types and isinstance(v, str) and not v:
        raise ContractError(f"{where}: field '{key}' empty string")


def _check_ts(value: str, where: str) -> None:
    if not isinstance(value, str) or not TS_PATTERN.match(value):
        raise ContractError(f"{where}: ts '{value}' not UTC ISO-8601 (Z)")


def _check_enum(value: str, allowed: tuple, where: str, field: str) -> None:
    if value not in allowed:
        raise ContractError(f"{where}: {field} '{value}' not in {allowed}")


def _check_bbox(bbox: list, where: str) -> None:
    if not isinstance(bbox, list) or len(bbox) != 4:
        raise ContractError(f"{where}: bbox must be [x,y,w,h]")
    if not all(isinstance(v, (int, float)) for v in bbox):
        raise ContractError(f"{where}: bbox values must be numeric")
    if bbox[2] <= 0 or bbox[3] <= 0:
        raise ContractError(f"{where}: bbox w/h must be > 0")


# ---------- envelope 校验（contracts-v1 §2） ----------

def check_envelope(msg: dict) -> None:
    where = "envelope"
    _require(msg, "schema", (str,), where)
    _require(msg, "type", (str,), where)
    _require(msg, "site", (str,), where)
    _require(msg, "source", (str,), where)
    _require(msg, "ts", (str,), where)
    _require(msg, "seq", (int,), where)
    _require(msg, "data", (dict,), where)
    if msg["schema"] != SCHEMA_VERSION:
        raise ContractError(f"{where}: schema '{msg['schema']}' != '{SCHEMA_VERSION}'")
    _check_enum(msg["type"], TYPES, where, "type")
    _check_ts(msg["ts"], where)
    if msg["seq"] < 0:
        raise ContractError(f"{where}: seq must be >= 0")


# ---------- 各类型 data 校验 ----------

def check_detect(msg: dict) -> None:
    where = "detect.data"
    data = msg["data"]
    _require(data, "frame_id", (int,), where)
    _require(data, "frame_ts", (str,), where)
    _require(data, "detections", (list,), where)
    _check_ts(data["frame_ts"], where)
    # v1.1 可选字段（缺省 = bbox / site，M1 语义）
    if "meas_type" in data:
        _check_enum(data["meas_type"], MEAS_TYPES, where, "meas_type")
    if "frame" in data:
        _check_enum(data["frame"], FRAMES, where, "frame")
    if "triggers" in data:
        if not isinstance(data["triggers"], list):
            raise ContractError(f"{where}: triggers must be a list")
        for i, tr in enumerate(data["triggers"]):
            w = f"detect.triggers[{i}]"
            _require(tr, "freq_mhz", (int, float), w)
            _require(tr, "power_dbm", (int, float), w)
            _require(tr, "band", (str,), w)
            if not RF_FREQ_MHZ[0] <= tr["freq_mhz"] <= RF_FREQ_MHZ[1]:
                raise ContractError(f"{w}: freq_mhz out of {RF_FREQ_MHZ}")
            if not RF_POWER_DBM[0] <= tr["power_dbm"] <= RF_POWER_DBM[1]:
                raise ContractError(f"{w}: power_dbm out of {RF_POWER_DBM}")
            _check_enum(tr["band"], RF_BANDS, w, "band")
    for i, det in enumerate(data["detections"]):
        w = f"detect.detections[{i}]"
        _require(det, "track_id", (str,), w)
        _require(det, "bbox", (list,), w)
        _require(det, "cls", (str,), w)
        _require(det, "conf", (int, float), w)
        _require(det, "tracker_status", (str,), w)
        _check_bbox(det["bbox"], w)
        _check_enum(det["cls"], CLS_M1, w, "cls")
        _check_enum(det["tracker_status"], TRACKER_STATUSES, w, "tracker_status")
        if "meas_cov" in det:
            mc = det["meas_cov"]
            if not isinstance(mc, list) or len(mc) != 2 or not all(
                isinstance(v, (int, float)) and v > 0 for v in mc
            ):
                raise ContractError(f"{w}: meas_cov must be [cxx, cyy] > 0 (px^2)")
        if not 0.0 <= det["conf"] <= 1.0:
            raise ContractError(f"{w}: conf out of [0,1]")


def check_track(msg: dict) -> None:
    where = "track.data"
    data = msg["data"]
    _require(data, "track_id", (str,), where)
    _require(data, "state", (dict,), where)
    _require(data, "covariance_diag", (list,), where)
    _require(data, "last_update", (str,), where)
    _require(data, "sensor_ids", (list,), where)
    _require(data, "quality", (int, float), where)
    if not re.match(r"^[TD]\d+$", data["track_id"]):
        raise ContractError(
            f"{where}: track_id must match 'T{{n}}' or 'D{{n}}' (v1.5 3D) "
            f"got '{data['track_id']}'")
    state = data["state"]
    for k in ("x", "y", "vx", "vy"):
        _require(state, k, (int, float), f"{where}.state")
    cov = data["covariance_diag"]
    if len(cov) != 4 or not all(isinstance(v, (int, float)) and v >= 0 for v in cov):
        raise ContractError(f"{where}: covariance_diag must be 4 non-negative numbers")
    _check_ts(data["last_update"], where)
    if not isinstance(data["sensor_ids"][0] if data["sensor_ids"] else "", str):
        raise ContractError(f"{where}: sensor_ids must be strings")
    if not 0.0 <= data["quality"] <= 1.0:
        raise ContractError(f"{where}: quality out of [0,1]")
    if "geo" in data:
        geo = data["geo"]
        if not isinstance(geo, dict):
            raise ContractError(f"{where}: geo must be an object")
        _require(geo, "lat", (int, float), f"{where}.geo")
        _require(geo, "lon", (int, float), f"{where}.geo")
        _require(geo, "alt_m", (int, float), f"{where}.geo")
        if not -90.0 <= geo["lat"] <= 90.0:
            raise ContractError(f"{where}.geo: lat out of [-90,90]")
        if not -180.0 <= geo["lon"] <= 180.0:
            raise ContractError(f"{where}.geo: lon out of [-180,180]")
    # v1.5 §4b：est（单目几何估计，可选）
    if "est" in data:
        est = data["est"]
        if not isinstance(est, dict):
            raise ContractError(f"{where}: est must be an object")
        _require(est, "method", (str,), f"{where}.est")
        _check_enum(est["method"], EST_METHODS, f"{where}.est", "method")
        for k in ("range_m", "range_sigma_m", "az_deg", "el_deg", "size_prior_m"):
            _require(est, k, (int, float), f"{where}.est")
        if not RANGE_M_BOUNDS[0] <= est["range_m"] <= RANGE_M_BOUNDS[1]:
            raise ContractError(
                f"{where}.est: range_m out of {RANGE_M_BOUNDS}")
        if not SIGMA_M_BOUNDS[0] <= est["range_sigma_m"] <= SIGMA_M_BOUNDS[1]:
            raise ContractError(
                f"{where}.est: range_sigma_m out of {SIGMA_M_BOUNDS}")
        if not ANGLE_DEG_BOUNDS[0] <= est["az_deg"] <= ANGLE_DEG_BOUNDS[1]:
            raise ContractError(
                f"{where}.est: az_deg out of {ANGLE_DEG_BOUNDS}")
        if not ANGLE_DEG_BOUNDS[0] <= est["el_deg"] <= ANGLE_DEG_BOUNDS[1]:
            raise ContractError(
                f"{where}.est: el_deg out of {ANGLE_DEG_BOUNDS}")
        if not SIZE_PRIOR_BOUNDS[0] <= est["size_prior_m"] <= SIZE_PRIOR_BOUNDS[1]:
            raise ContractError(
                f"{where}.est: size_prior_m out of {SIZE_PRIOR_BOUNDS}")
    # v1.5 §4c：pos_3d（双站三角化 3D 航迹，可选）
    if "pos_3d" in data:
        p3 = data["pos_3d"]
        if not isinstance(p3, dict):
            raise ContractError(f"{where}: pos_3d must be an object")
        _require(p3, "method", (str,), f"{where}.pos_3d")
        _check_enum(p3["method"], POS3D_METHODS, f"{where}.pos_3d", "method")
        for k in ("e", "n", "u"):
            _require(p3, k, (int, float), f"{where}.pos_3d")
            if not ENU_M_BOUNDS[0] <= p3[k] <= ENU_M_BOUNDS[1]:
                raise ContractError(
                    f"{where}.pos_3d: {k} out of {ENU_M_BOUNDS}")
        sig = p3["sigma"]
        if (not isinstance(sig, list) or len(sig) != 3 or not all(
                isinstance(v, (int, float)) and v > 0 for v in sig)):
            raise ContractError(
                f"{where}.pos_3d: sigma must be 3 positive numbers (m)")


def check_alert(msg: dict) -> None:
    where = "alert.data"
    data = msg["data"]
    _require(data, "alert_id", (str,), where)
    _require(data, "track_id", (str,), where)
    _require(data, "level", (str,), where)
    _require(data, "reason", (str,), where)
    _require(data, "reason_detail", (str,), where)
    _require(data, "advice", (str,), where)
    if "advice_payload" in data and data["advice_payload"] is not None:
        raise ContractError(f"{where}: advice_payload must be null in M1 (compliance isolation)")
    if not re.match(r"^A\d{8}-\d{4}$", data["alert_id"]):
        raise ContractError(f"{where}: alert_id must match 'A{{YYYYMMDD}}-{{seq4}}'")
    _check_enum(data["level"], LEVELS, where, "level")
    if not re.match(r"^[TD]\d+$", data["track_id"]):
        raise ContractError(f"{where}: track_id must match 'T{{n}}' or 'D{{n}}' (v1.5 3D)")
    # v1.6：规则版本标识（可选——缺省合法，≤v1.5 消息向后兼容）
    if "ruleset" in data:
        _require(data, "ruleset", (str,), where)
    # 合规黑名单（risk-register R01）：advice 不得含执行指令关键词
    advice = data["advice"]
    for kw in FORBIDDEN_ADVICE_KEYWORDS:
        if kw in advice:
            raise ContractError(f"{where}: advice contains forbidden keyword '{kw}' (compliance)")


def check_heartbeat(msg: dict) -> None:
    where = "heartbeat.data"
    data = msg["data"]
    _require(data, "lag_ms", (int, float), where)
    _require(data, "fps", (int, float), where)
    if data["lag_ms"] < 0:
        raise ContractError(f"{where}: lag_ms must be >= 0")


def check_hard(msg: dict) -> None:
    where = "hard.data"
    data = msg["data"]
    _require(data, "frame_id", (int,), where)
    _require(data, "frame_ts", (str,), where)
    _require(data, "trigger", (str,), where)
    _require(data, "coasting_tracks", (int,), where)
    _require(data, "published_tracks", (int,), where)
    _require(data, "detector_params", (dict,), where)
    _check_ts(data["frame_ts"], where)
    _check_enum(data["trigger"], HARD_TRIGGERS, where, "trigger")
    if data["coasting_tracks"] < 0 or data["published_tracks"] < 0:
        raise ContractError(f"{where}: track counts must be >= 0")
    _check_detector_params(data["detector_params"], where)


def _check_detector_params(params: dict, where: str) -> None:
    """detect 参数快照/OTA 下发共用的参数域校验（§6a/§6b）。"""
    for key in params:
        if key not in ("detect_sigma", "min_area_px",
                       "min_confirm_speed_px"):
            raise ContractError(f"{where}: unknown detector param '{key}'")
    if "detect_sigma" in params:
        v = params["detect_sigma"]
        if not isinstance(v, (int, float)) or not (
                OTA_SIGMA_RANGE[0] <= v <= OTA_SIGMA_RANGE[1]):
            raise ContractError(f"{where}: detect_sigma out of {OTA_SIGMA_RANGE}")
    if "min_area_px" in params:
        v = params["min_area_px"]
        if not isinstance(v, int) or not (
                OTA_MIN_AREA_RANGE[0] <= v <= OTA_MIN_AREA_RANGE[1]):
            raise ContractError(f"{where}: min_area_px out of {OTA_MIN_AREA_RANGE}")
    if "min_confirm_speed_px" in params:
        v = params["min_confirm_speed_px"]
        if not isinstance(v, (int, float)) or not (
                OTA_SPEED_GATE_RANGE[0] <= v <= OTA_SPEED_GATE_RANGE[1]):
            raise ContractError(
                f"{where}: min_confirm_speed_px out of {OTA_SPEED_GATE_RANGE}")


def check_ota(msg: dict) -> None:
    where = "ota.data"
    data = msg["data"]
    _require(data, "model_version", (str,), where)
    _require(data, "params", (dict,), where)
    _require(data, "rollout_pct", (int,), where)
    _require(data, "hard_count", (int,), where)
    _require(data, "training_note", (str,), where)
    if not re.match(r"^m-\d+$", data["model_version"]):
        raise ContractError(f"{where}: model_version must match 'm-{{n}}'")
    _check_detector_params(data["params"], where)
    if not 0 < data["rollout_pct"] <= 100:
        raise ContractError(f"{where}: rollout_pct must be in (0, 100]")
    if data["hard_count"] < 0:
        raise ContractError(f"{where}: hard_count must be >= 0")


def check_ota_ack(msg: dict) -> None:
    where = "ota_ack.data"
    data = msg["data"]
    _require(data, "model_version", (str,), where)
    _require(data, "applied", (bool,), where)
    _require(data, "from_version", (str,), where)
    if not re.match(r"^m-\d+$", data["model_version"]):
        raise ContractError(f"{where}: model_version must match 'm-{{n}}'")
    if data["from_version"] != "m-0" and not re.match(
            r"^m-\d+$", data["from_version"]):
        raise ContractError(f"{where}: from_version must match 'm-{{n}}' or 'm-0'")
    if "frame_id" in data and not isinstance(data["frame_id"], int):
        raise ContractError(f"{where}: frame_id must be int")


_CHECKERS = {
    "detect": check_detect,
    "track": check_track,
    "alert": check_alert,
    "heartbeat": check_heartbeat,
    "hard": check_hard,
    "ota": check_ota,
    "ota_ack": check_ota_ack,
}


def validate(msg: dict) -> None:
    """校验一条 sf.v1 消息。通过则无返回；违规抛 ContractError。"""
    if not isinstance(msg, dict):
        raise ContractError("message must be a JSON object")
    check_envelope(msg)
    _CHECKERS[msg["type"]](msg)


# ---------- 内置样例（文档示例的实现化） ----------

TS = "2026-12-26T01:29:41.000Z"

SAMPLES: dict[str, dict] = {
    "detect": {
        "schema": "sf.v1", "type": "detect", "site": "testbed", "source": "eo-ir-01",
        "ts": TS, "seq": 12345,
        "data": {
            "frame_id": 20401, "frame_ts": TS,
            "detections": [
                {"track_id": "7", "bbox": [120.0, 88.5, 24.0, 18.0], "cls": "uav",
                 "conf": 0.87, "tracker_status": "confirmed"},
            ],
        },
    },
    "track": {
        "schema": "sf.v1", "type": "track", "site": "testbed", "source": "fusion-01",
        "ts": TS, "seq": 7102,
        "data": {
            "track_id": "T17",
            "state": {"x": 120.5, "y": 88.2, "vx": 12.3, "vy": -4.1},
            "covariance_diag": [12.5, 9.1, 0.5, 0.3],
            "last_update": TS,
            "sensor_ids": ["eo-ir-01"],
            "quality": 0.91,
        },
    },
    "alert": {
        "schema": "sf.v1", "type": "alert", "site": "testbed", "source": "fusion-01",
        "ts": TS, "seq": 9987,
        "data": {
            "alert_id": "A20261226-0001", "track_id": "T17", "level": "high",
            "reason": "intrusion-geofence", "reason_detail": "距离保护核心 < 150m",
            "advice": "建议通知安保值班负责人，做好复核与上报准备",
            "advice_payload": None,
            "ruleset": "threat-v2.1",
        },
    },
    "heartbeat": {
        "schema": "sf.v1", "type": "heartbeat", "site": "testbed", "source": "fusion-01",
        "ts": TS, "seq": 4321,
        "data": {"lag_ms": 12, "fps": 25},
    },
}

# v1.2 增补样例（M3 边云闭环；缺省不发 = M1/M2 语义，与 v1.0 样例互为兼容回归）
SAMPLES_V12: dict[str, dict] = {
    "hard": {
        "schema": "sf.v1", "type": "hard", "site": "testbed", "source": "eo-ir-01",
        "ts": TS, "seq": 300,
        "data": {
            "frame_id": 402, "frame_ts": TS,
            "trigger": "track-lost",
            "coasting_tracks": 1, "published_tracks": 0,
            "detector_params": {"detect_sigma": 3.0, "min_area_px": 4},
        },
    },
    "ota": {
        "schema": "sf.v1", "type": "ota", "site": "testbed", "source": "ota-01",
        "ts": TS, "seq": 12,
        "data": {
            "model_version": "m-2",
            "params": {"detect_sigma": 2.4, "min_area_px": 4},
            "rollout_pct": 100,
            "hard_count": 13,
            "training_note": "recall 0.10->0.77, far_tracks +0",
        },
    },
    "ota_ack": {
        "schema": "sf.v1", "type": "ota_ack", "site": "testbed",
        "source": "eo-ir-01",
        "ts": TS, "seq": 305,
        "data": {
            "model_version": "m-2", "applied": True,
            "from_version": "m-1", "frame_id": 410,
        },
    },
}


# v1.5 增补样例（M4 三维空间建模；缺省不发 = 既有语义，兼容回归）
SAMPLES_V15: dict[str, dict] = {
    "track_est_mono": {
        "schema": "sf.v1", "type": "track", "site": "testbed",
        "source": "fusion-01",
        "ts": TS, "seq": 7104,
        "data": {
            "track_id": "T19",
            "state": {"x": 1000.5, "y": 520.2, "vx": -15.4, "vy": 35.2},
            "covariance_diag": [8.1, 8.3, 2.2, 2.5],
            "last_update": TS,
            "sensor_ids": ["eo-ir-01"],
            "quality": 0.84,
            "geo": {"lat": 39.9031, "lon": 116.4080, "alt_m": 46.2},
            "est": {
                "method": "mono-geometry", "range_m": 48.2,
                "range_sigma_m": 9.6, "az_deg": 12.3, "el_deg": -4.5,
                "size_prior_m": 0.35,
            },
        },
    },
    "track_pos3d_stereo": {
        "schema": "sf.v1", "type": "track", "site": "testbed",
        "source": "fusion-01",
        "ts": TS, "seq": 7105,
        "data": {
            "track_id": "D1",
            "state": {"x": 960.0, "y": 540.0, "vx": 12.0, "vy": -6.0},
            "covariance_diag": [8.0, 8.0, 2.0, 2.0],
            "last_update": TS,
            "sensor_ids": ["eo-a", "eo-b"],
            "quality": 0.9,
            "pos_3d": {
                "e": 12.3, "n": -45.6, "u": 58.7,
                "sigma": [3.1, 2.8, 4.2], "method": "stereo",
            },
        },
    },
}


def _validate_all_builtin() -> int:
    failed = 0
    for name, sample in {**SAMPLES, **SAMPLES_V11, **SAMPLES_V12,
                         **SAMPLES_V15}.items():
        try:
            validate(sample)
            print(f"[ok] {name} sample")
        except ContractError as e:
            failed += 1
            print(f"[FAIL] {name} sample: {e}")
    return failed

# v1.1 增补样例（M2 多源；缺省字段 = M1 语义，与上面 v1.0 样例互为兼容回归）
SAMPLES_V11: dict[str, dict] = {
    "detect_radar_point": {
        "schema": "sf.v1", "type": "detect", "site": "testbed", "source": "radar-01",
        "ts": TS, "seq": 501,
        "data": {
            "frame_id": 500, "frame_ts": TS,
            "meas_type": "point", "frame": "local",
            "detections": [
                {"track_id": "R500", "bbox": [812.0, 331.0, 8.0, 8.0], "cls": "uav",
                 "conf": 0.86, "tracker_status": "raw", "meas_cov": [64.0, 64.0]},
            ],
        },
    },
    "detect_rf_trigger": {
        "schema": "sf.v1", "type": "detect", "site": "testbed", "source": "rf-01",
        "ts": TS, "seq": 61,
        "data": {
            "frame_id": 60, "frame_ts": TS,
            "detections": [],
            "triggers": [{"freq_mhz": 2442.5, "power_dbm": 18.6, "band": "ism-2g4"}],
        },
    },
    "track_geo": {
        "schema": "sf.v1", "type": "track", "site": "testbed", "source": "fusion-01",
        "ts": TS, "seq": 7103,
        "data": {
            "track_id": "T18",
            "state": {"x": 812.5, "y": 331.2, "vx": -15.4, "vy": 35.2},
            "covariance_diag": [8.1, 8.3, 2.2, 2.5],
            "last_update": TS,
            "sensor_ids": ["radar-01", "acoustic-01"],
            "quality": 0.84,
            "geo": {"lat": 39.9031, "lon": 116.4080, "alt_m": 50.0},
        },
    },
}


def main(argv: list[str]) -> int:
    """CLI：无参数校验内置样例；给路径则校验该 JSON 文件。"""
    if not argv:
        return 1 if _validate_all_builtin() else 0

    path = Path(argv[0])
    if not path.exists():
        print(f"[FAIL] no such file: {path}")
        return 2
    try:
        msg = json.loads(path.read_text(encoding="utf-8"))
        validate(msg)
        print(f"[ok] {path} validates against sf.v1 ({msg.get('type')})")
        return 0
    except (json.JSONDecodeError, ContractError) as e:
        print(f"[FAIL] {path}: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
