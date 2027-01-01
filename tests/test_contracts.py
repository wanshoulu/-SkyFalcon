"""契约测试：sf.v1 各消息的正反例校验。对应 tools/check_contracts.py。

运行：在 skyfalcon 仓库根或其父目录执行 `pytest`（conftest 已处理 sys.path）。
"""

from __future__ import annotations

import copy

from tools.check_contracts import (  # noqa: E402
    SAMPLES,
    SAMPLES_V12,
    SAMPLES_V15,
    ContractError,
    validate,
)


def _bad(sample_name: str, mutate) -> dict:
    msg = copy.deepcopy(SAMPLES[sample_name])
    mutate(msg)
    return msg


def _bad_v12(sample_name: str, mutate) -> dict:
    msg = copy.deepcopy(SAMPLES_V12[sample_name])
    mutate(msg)
    return msg


def test_samples_validate() -> None:
    for name, sample in SAMPLES.items():
        validate(sample)  # 不抛即通过
        assert sample["type"] == name


def test_samples_v12_validate() -> None:
    """v1.2（M3）：hard/ota/ota_ack 样例全过校验。"""
    for name, sample in SAMPLES_V12.items():
        validate(sample)
        assert sample["type"] == name


def test_samples_v15_validate() -> None:
    """v1.5（M4 三维空间建模）：est/pos_3d 样例全过校验。"""
    for name, sample in SAMPLES_V15.items():
        validate(sample)
        assert sample["type"] == "track"
        _ = name  # noqa: B007 —— dict 键仅用于失败定位


def test_track_d_prefix_accepted() -> None:
    """v1.5 §4c：双站 3D 航迹 D{int} 编址合法（track + alert）。"""
    msg = copy.deepcopy(SAMPLES_V15["track_pos3d_stereo"])
    validate(msg)  # D1 合法

    alert = copy.deepcopy(SAMPLES["alert"])
    alert["data"]["track_id"] = "D1"
    validate(alert)


def test_track_bad_prefix_rejected() -> None:
    """非 T/D 前缀（如 X1）仍被拒绝。"""
    msg = copy.deepcopy(SAMPLES["track"])
    msg["data"]["track_id"] = "X1"
    try:
        validate(msg)
    except ContractError as e:
        assert "track_id" in str(e)
    else:
        raise AssertionError("should reject track_id prefix X")


def test_track_bad_est_range_rejected() -> None:
    """est.range_m 越界（> 5000m）被拒绝。"""
    msg = copy.deepcopy(SAMPLES_V15["track_est_mono"])
    msg["data"]["est"]["range_m"] = 9000.0
    try:
        validate(msg)
    except ContractError as e:
        assert "range_m" in str(e)
    else:
        raise AssertionError("should reject est.range_m out of bounds")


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


def test_alert_bad_ruleset_type() -> None:
    """v1.6：ruleset 须为字符串（缺省合法，存在则类型受限）。"""
    msg = _bad("alert", lambda m: m["data"].__setitem__("ruleset", 2.1))
    try:
        validate(msg)
    except ContractError as e:
        assert "ruleset" in str(e)
    else:
        raise AssertionError("should reject non-string ruleset")


def test_alert_ruleset_optional_backward_compat() -> None:
    """v1.6：缺省 ruleset 的老 alert 消息仍合法（≤v1.5 向后兼容）。"""
    msg = _bad("alert", lambda m: m["data"].pop("ruleset"))
    validate(msg)  # 不抛即通过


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


def test_hard_bad_trigger() -> None:
    msg = _bad_v12("hard", lambda m: m["data"].__setitem__("trigger", "manual"))
    try:
        validate(msg)
    except ContractError as e:
        assert "trigger" in str(e)
    else:
        raise AssertionError("should reject unknown hard trigger")


def test_ota_bad_sigma_range() -> None:
    msg = _bad_v12("ota", lambda m: m["data"]["params"].__setitem__("detect_sigma", 0.5))
    try:
        validate(msg)
    except ContractError as e:
        assert "detect_sigma" in str(e)
    else:
        raise AssertionError("should reject ota detect_sigma out of range")


def test_ota_unknown_param() -> None:
    msg = _bad_v12("ota", lambda m: m["data"]["params"].__setitem__("min_blob_px", 3))
    try:
        validate(msg)
    except ContractError as e:
        assert "unknown detector param" in str(e)
    else:
        raise AssertionError("should reject unknown ota param key")


def test_ota_bad_version() -> None:
    msg = _bad_v12("ota", lambda m: m["data"].__setitem__("model_version", "v2"))
    try:
        validate(msg)
    except ContractError as e:
        assert "model_version" in str(e)
    else:
        raise AssertionError("should reject ota model_version not m-{n}")


def test_ota_ack_bad_applied() -> None:
    msg = _bad_v12("ota_ack", lambda m: m["data"].__setitem__("applied", "yes"))
    try:
        validate(msg)
    except ContractError as e:
        assert "applied" in str(e)
    else:
        raise AssertionError("should reject non-bool applied")
