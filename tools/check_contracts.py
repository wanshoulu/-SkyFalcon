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
TYPES = ("detect", "track", "alert", "heartbeat")
LEVELS = ("low", "medium", "high", "critical")
TRACKER_STATUSES = ("confirmed", "tentative", "coasting")
CLS_M1 = ("uav",)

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
    if not re.match(r"^T\d+$", data["track_id"]):
        raise ContractError(f"{where}: track_id must match 'T{{n}}' got '{data['track_id']}'")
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
    if not re.match(r"^T\d+$", data["track_id"]):
        raise ContractError(f"{where}: track_id must match 'T{{n}}'")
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


_CHECKERS = {
    "detect": check_detect,
    "track": check_track,
    "alert": check_alert,
    "heartbeat": check_heartbeat,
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
        },
    },
    "heartbeat": {
        "schema": "sf.v1", "type": "heartbeat", "site": "testbed", "source": "fusion-01",
        "ts": TS, "seq": 4321,
        "data": {"lag_ms": 12, "fps": 25},
    },
}


def main(argv: list[str]) -> int:
    """CLI：无参数校验内置样例；给路径则校验该 JSON 文件。"""
    if not argv:
        failed = 0
        for name, sample in SAMPLES.items():
            try:
                validate(sample)
                print(f"[ok] {name} sample")
            except ContractError as e:
                failed += 1
                print(f"[FAIL] {name} sample: {e}")
        return 1 if failed else 0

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
