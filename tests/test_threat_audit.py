"""系统侧告警审计测试（M5 全链路审计 v1）。

口径（threat-assessment.md 审计 v1 + contracts v1.6）：每条发布的
alert 落 append-only JSONL（输出 + ruleset + 参数快照 + 证据帧），
审计先行于发布（写盘失败即整体失败）；与 hitl-audit.jsonl 按
alert_id 关联成全链路。
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cloud.main import VIEW_RADIUS, build_assessor  # noqa: E402
from cloud.threat.assess import (  # noqa: E402
    RULESET_VERSION,
    ThreatAssessor,
    ThreatLevel,
)
from cloud.threat.audit import (  # noqa: E402
    append_alert_audit,
    params_snapshot,
    track_evidence,
)


class _T:  # 航迹桩（同 test_threat_geometry 口径 + 审计消费的属性）
    def __init__(self, x, y, vx=0.0, vy=0.0, tid="T1"):
        self.x, self.y, self.vx, self.vy, self.track_id = x, y, vx, vy, tid
        self.hits = 5
        self.quality = 0.82
        self.sensor_ids = {"eo-ir-02", "eo-ir-01"}
        self.geo = {"lat": 31.2, "lon": 121.5, "alt_m": 30.0}


class _T3D(_T):  # stereo 3D 轨桩：额外带 u（低空轴证据）
    def __init__(self, x, y, vx=0.0, vy=0.0, tid="S1", u=None):
        super().__init__(x, y, vx, vy, tid)
        self.u = u


def _payload(tid="T1", level="high"):
    return {
        "alert_id": "A20270101-0001", "track_id": tid, "level": level,
        "reason": "intrusion-geofence",
        "reason_detail": "级别 low→high, 速度 90px/s, hits 5; 距离 0.14R",
        "advice": "建议通知安保值班负责人，做好复核与上报准备",
        "advice_payload": None, "ruleset": RULESET_VERSION,
    }


def test_append_and_roundtrip(tmp_path, monkeypatch):
    """一条 alert 一行 JSONL：输出+来源+证据帧字段完整，JSON 可解析。"""
    log = tmp_path / "alert-audit.jsonl"
    monkeypatch.setenv("SF_ALERT_LOG", str(log))
    a = build_assessor()
    t = _T(960, 700, vx=0.0, vy=-90.0)  # 朝核心逼近 → approach 主轴
    a.assess(t)
    append_alert_audit("2027-01-01T00:00:00.000Z", _payload(), a, t)
    lines = log.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["alert_id"] == "A20270101-0001"
    assert rec["track_id"] == "T1"
    assert rec["level"] == "high"
    assert rec["ruleset"] == RULESET_VERSION
    assert rec["advice"]
    assert rec["axis_kind"] == "approach"
    assert rec["reason_detail"]
    # 证据帧：发布时刻定格的航迹快照
    assert rec["evidence"]["state"] == {"x": 960.0, "y": 700.0,
                                         "vx": 0.0, "vy": -90.0}
    assert rec["evidence"]["geo"]["alt_m"] == 30.0
    assert rec["evidence"]["sensor_ids"] == ["eo-ir-01", "eo-ir-02"]
    assert rec["evidence"]["u_m"] is None  # 2D 轨无高度
    # 参数快照：实际生效值（sim 默认场地）
    assert rec["params"]["view_radius"] == VIEW_RADIUS
    assert rec["params"]["low_alt_m"] == 50.0
    # 距离轴回放复算需要核心点（NIST AU-3 完整要素：依据什么参数）
    assert rec["params"]["core_points"] == [[960.0, 540.0]]


def test_append_only_two_alerts(tmp_path, monkeypatch):
    """append-only：两条告警两行，互不覆盖（含未评估轨 axis_kind 空串）。"""
    log = tmp_path / "alert-audit.jsonl"
    monkeypatch.setenv("SF_ALERT_LOG", str(log))
    a = build_assessor()
    t = _T(960, 700)
    a.assess(t)
    append_alert_audit("2027-01-01T00:00:01.000Z", _payload(), a, t)
    append_alert_audit("2027-01-01T00:00:02.000Z",
                       _payload(tid="T2", level="critical"),
                       a, _T(100, 100, tid="T2"))
    lines = log.read_text(encoding="utf-8").strip().splitlines()
    recs = [json.loads(x) for x in lines]
    assert [r["track_id"] for r in recs] == ["T1", "T2"]
    assert recs[0]["level"] == "high"
    assert recs[1]["level"] == "critical"


def test_params_snapshot_reflects_overrides():
    """参数快照 = 实际生效值（构造覆盖后随实例走，非模块默认）。"""
    a = ThreatAssessor(core_points=[(960, 540)], view_radius=410.0,
                       speed_high_px=60.0, low_alt_m=30.0)
    snap = params_snapshot(a)
    assert snap["view_radius"] == 410.0
    assert snap["speed_high_px"] == 60.0
    assert snap["low_alt_m"] == 30.0
    assert snap["core_points"] == [[960.0, 540.0]]
    assert set(snap) == {"core_points", "view_radius", "speed_high_px",
                         "speed_medium_px", "approach_angle_deg",
                         "derank_delay_s", "loiter_speed_px",
                         "loiter_radius_px", "loiter_t_s", "low_alt_m"}


def test_track_evidence_3d_u():
    """3D 轨 u 进证据帧（低空轴证据），数值定格。"""
    ev = track_evidence(_T3D(960, 700, tid="S1", u=35.0))
    assert ev["u_m"] == 35.0
    assert ev["hits"] == 5
    assert ev["quality"] == 0.82


def test_append_failure_propagates(tmp_path, monkeypatch):
    """写盘失败即整体失败（审计先行于发布——不产出无审计的告警）。"""
    monkeypatch.setenv("SF_ALERT_LOG", str(tmp_path))  # 目录不可 open("a")
    a = build_assessor()
    t = _T(960, 700)
    a.assess(t)
    with pytest.raises(OSError):
        append_alert_audit("2027-01-01T00:00:00.000Z", _payload(), a, t)


def test_alert_payload_carries_ruleset():
    """契约 v1.6：_alert_payload 输出自证规则版本（红线字段不回归）。"""
    from cloud.main import _alert_payload
    p = _alert_payload("T1", ThreatLevel.HIGH, "级别 low→high, 速度 90px/s")
    assert p["ruleset"] == RULESET_VERSION
    assert p["advice_payload"] is None  # 合规红线：恒 null
    # 老调用方口径不回归（reason/axis_kind 缺省路径）
    assert p["reason"] == "intrusion-geofence"
