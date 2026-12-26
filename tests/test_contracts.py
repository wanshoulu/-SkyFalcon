"""契约测试：sf.v1 四种消息的正反例校验。对应 tools/check_contracts.py。

运行：在 skyfalcon 仓库根或其父目录执行 `pytest`（conftest 已处理 sys.path）。
"""

from __future__ import annotations

import copy

from tools.check_contracts import SAMPLES, ContractError, validate  # noqa: E402


def _bad(sample_name: str, mutate) -> dict:
    msg = copy.deepcopy(SAMPLES[sample_name])
    mutate(msg)
    return msg


def test_samples_validate() -> None:
    for name, sample in SAMPLES.items():
        validate(sample)  # 不抛即通过
        assert sample["type"] == name


def test_detect_bad_ts() -> None:
    msg = _bad("detect", lambda m: m["data"].__setitem__("frame_ts", "2026-12-26 01:29:41"))
    try:
        validate(msg)
    except ContractError as e:
        assert "ISO-8601" in str(e)
    else:
        raise AssertionError("should reject non-ISO ts")


def test_detect_bad_bbox() -> None:
    msg = _bad("detect", lambda m: m["data"]["detections"][0].__setitem__("bbox", [1, 2, 0, 3]))
    try:
        validate(msg)
    except ContractError as e:
        assert "bbox" in str(e)
    else:
        raise AssertionError("should reject bbox w=0")


def test_detect_bad_conf() -> None:
    msg = _bad("detect", lambda m: m["data"]["detections"][0].__setitem__("conf", 1.5))
    try:
        validate(msg)
    except ContractError as e:
        assert "conf" in str(e)
    else:
        raise AssertionError("should reject conf>1")


def test_track_bad_id() -> None:
    msg = _bad("track", lambda m: m["data"].__setitem__("track_id", "17"))
    try:
        validate(msg)
    except ContractError as e:
        assert "track_id" in str(e)
    else:
        raise AssertionError("should reject track_id without T prefix")


def test_alert_bad_level() -> None:
    msg = _bad("alert", lambda m: m["data"].__setitem__("level", "severe"))
    try:
        validate(msg)
    except ContractError as e:
        assert "level" in str(e)
    else:
        raise AssertionError("should reject unknown level")


def test_alert_forbidden_advice() -> None:
    msg = _bad("alert", lambda m: m["data"].__setitem__("advice", "建议开启干扰压制"))
    try:
        validate(msg)
    except ContractError as e:
        assert "forbidden keyword" in str(e)
    else:
        raise AssertionError("compliance: advice with execution keyword must be rejected")


def test_alert_payload_not_null() -> None:
    msg = _bad("alert", lambda m: m["data"].__setitem__("advice_payload", {"freq": 2400}))
    try:
        validate(msg)
    except ContractError as e:
        assert "advice_payload" in str(e)
    else:
        raise AssertionError("compliance: advice_payload must be null in M1")


def test_heartbeat_bad_lag() -> None:
    msg = _bad("heartbeat", lambda m: m["data"].__setitem__("lag_ms", -1))
    try:
        validate(msg)
    except ContractError:
        pass
    else:
        raise AssertionError("should reject negative lag_ms")


def test_envelope_bad_schema_version() -> None:
    msg = _bad("track", lambda m: m.__setitem__("schema", "sf.v0"))
    try:
        validate(msg)
    except ContractError as e:
        assert "schema" in str(e)
    else:
        raise AssertionError("should reject wrong schema version")
