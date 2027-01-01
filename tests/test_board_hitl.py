"""人在回路（M5 HITL v1）测试：复核动作 API、状态机、审计、移交包、SSE 广播。

业界基准：ISA-18.2/IEC 62682 ACKED 状态机；ICAO 分级响应升级阈值；
DoD 3000.09 / EU AI Act Art.14 人工监督须可改判（dismiss=override）。
合规守卫：移交包与 advice 同黑名单口径（risk-register R01）。
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from cloud.board import auth, hitl
from cloud.board.server import create_app
from cloud.threat.assess import FORBIDDEN_ADVICE_KEYWORDS, ThreatLevel, advice_for


@pytest.fixture(autouse=True)
def _hitl_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离审计日志 + 鉴权旁路（与 test_board.py 口径一致）。"""
    monkeypatch.setenv("SF_AUTH", "off")
    monkeypatch.setenv("SF_SECRET", "test-secret-hitl")
    monkeypatch.setenv("SF_HITL_LOG", str(tmp_path / "hitl-audit.jsonl"))
    return tmp_path


def _alert_msg(aid: str = "A20270101-0001", track_id: str = "T1") -> dict[str, Any]:
    return {
        "schema": "sf.v1", "type": "alert", "ts": "2027-01-01T00:00:01.000Z",
        "data": {
            "alert_id": aid, "track_id": track_id, "level": "high",
            "reason": "intrusion-geofence",
            "reason_detail": "距离保护核心 < 150m; 接近 95px/s@0°",
            "advice": "建议人工复核EO/IR确认", "advice_payload": None,
        },
    }


def _track_msg(tid: str = "T1") -> dict[str, Any]:
    return {
        "type": "track",
        "data": {
            "track_id": tid,
            "state": {"x": 100.0, "y": 200.0, "vx": 3.0, "vy": 1.5},
            "quality": 0.9, "last_update": "2027-01-01T00:00:01.000Z",
            "hits": 5, "sensor_ids": ["eo-ir-01"],
            "geo": {"lat": 39.9, "lon": 116.4, "alt_m": 52.0},
        },
    }


def _ingest(c: TestClient, msg: dict[str, Any]) -> None:
    loop = asyncio.get_event_loop()
    loop.run_until_complete(c.app.state.ingest(msg, 1.0))


def _audit_lines() -> list[dict[str, Any]]:
    path = hitl.audit_file()
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()
            if x.strip()]


def test_action_unknown_alert_returns_404() -> None:
    with TestClient(create_app()) as c:
        r = c.post("/api/alerts/A-NOPE/action", json={"action": "ack"})
        assert r.status_code == 404


def test_action_rejects_unknown_action() -> None:
    with TestClient(create_app()) as c:
        _ingest(c, _alert_msg())
        r = c.post("/api/alerts/A20270101-0001/action",
                    json={"action": "detonate"})
        assert r.status_code == 422
        assert not _audit_lines()  # 拒绝的动作不进审计


def test_ack_records_review_and_audit() -> None:
    with TestClient(create_app()) as c:
        _ingest(c, _alert_msg())
        r = c.post("/api/alerts/A20270101-0001/action", json={"action": "ack"})
        assert r.status_code == 200
        review = r.json()["review"]
        assert review["status"] == "ack"
        assert review["by"] == "anonymous"  # SF_AUTH=off 口径
        # /api/alerts 条目就地标注
        alerts = c.get("/api/alerts").json()
        assert alerts[-1]["review"]["status"] == "ack"
        # 审计：每动作一行，含操作员与告警标识
        lines = _audit_lines()
        assert len(lines) == 1
        assert lines[0]["user"] == "anonymous"
        assert lines[0]["alert_id"] == "A20270101-0001"
        assert lines[0]["action"] == "ack"
        assert lines[0]["level"] == "high"


def test_dismiss_can_revise_ack_full_audit_trail() -> None:
    """EU AI Act Art.14 人工监督可改判（override）：ack → dismiss 合法。"""
    with TestClient(create_app()) as c:
        _ingest(c, _alert_msg())
        c.post("/api/alerts/A20270101-0001/action", json={"action": "ack"})
        r = c.post("/api/alerts/A20270101-0001/action",
                   json={"action": "dismiss", "note": "鸟群误判"})
        assert r.status_code == 200
        assert r.json()["review"]["status"] == "dismiss"
        assert c.get("/api/alerts").json()[-1]["review"]["note"] == "鸟群误判"
        # 改判全留痕：审计 2 行、顺序保留
        lines = _audit_lines()
        assert [x["action"] for x in lines] == ["ack", "dismiss"]
        assert lines[1]["note"] == "鸟群误判"


def test_escalate_is_terminal_state() -> None:
    """escalate 终态：升级移交后系统内不再受理任何复核动作。"""
    with TestClient(create_app()) as c:
        _ingest(c, _alert_msg())
        c.post("/api/alerts/A20270101-0001/action", json={"action": "ack"})
        r = c.post("/api/alerts/A20270101-0001/action",
                   json={"action": "escalate"})
        assert r.status_code == 200
        assert r.json()["review"]["status"] == "escalate"
        for act in ("ack", "dismiss", "escalate"):
            assert c.post("/api/alerts/A20270101-0001/action",
                          json={"action": act}).status_code == 409
        # 审计 3 行：ack → escalate →（两个被拒动作不进审计）
        assert [x["action"] for x in _audit_lines()] == ["ack", "escalate"]


def test_escalate_snapshot_captures_live_track_evidence() -> None:
    """升级时刻航迹证据快照（决策证据定格，board.md §9）。"""
    with TestClient(create_app()) as c:
        _ingest(c, _track_msg())
        _ingest(c, _alert_msg())
        r = c.post("/api/alerts/A20270101-0001/action",
                   json={"action": "escalate"})
        snap = r.json()["review"]["snapshot"]
        assert snap["state"]["x"] == 100.0
        assert snap["geo"]["lat"] == 39.9
        assert snap["sensor_ids"] == ["eo-ir-01"]
        # 快照进审计（持久真值）
        assert _audit_lines()[0]["snapshot"]["geo"]["alt_m"] == 52.0


def test_package_requires_escalate_then_renders() -> None:
    with TestClient(create_app()) as c:
        _ingest(c, _track_msg())
        _ingest(c, _alert_msg())
        c.post("/api/alerts/A20270101-0001/action", json={"action": "ack"})
        # 未升级无移交包
        assert c.get("/api/alerts/A20270101-0001/package").status_code == 409
        c.post("/api/alerts/A20270101-0001/action",
               json={"action": "escalate"})
        r = c.get("/api/alerts/A20270101-0001/package")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/plain")
        text = r.text
        # 要素：告警标识/航迹证据/系统建议/授权机构声明
        assert "A20270101-0001" in text
        assert "100.0" in text and "39.9" in text
        assert "建议人工复核EO/IR确认" in text
        assert "授权机构" in text
        assert not any(kw in text for kw in FORBIDDEN_ADVICE_KEYWORDS)


def test_handover_package_blacklist_all_level_axis_combos() -> None:
    """黑名单守卫（R01）：全组合级别 × 主轴的建议文案进移交包均无违禁词。"""
    assert FORBIDDEN_ADVICE_KEYWORDS  # 黑名单非空（防意外清空）
    axes = (None, "approach", "loiter", "low-alt", "speed", "distance")
    for level in ThreatLevel:
        for axis in axes:
            alert = _alert_msg()["data"]
            alert["advice"] = advice_for(level, axis)
            alert["review"] = hitl.apply_action(
                alert, "escalate", "op", "", None)
            text = hitl.handover_package(alert)
            assert not any(kw in text for kw in FORBIDDEN_ADVICE_KEYWORDS), \
                f"{level}/{axis} 违禁: {text}"


def test_action_requires_login_when_auth_on(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SF_AUTH=on：匿名动作 401；登录后动作成功且操作员入审计。"""
    monkeypatch.setenv("SF_AUTH", "on")
    monkeypatch.setenv("SF_USERS_FILE", str(tmp_path / "users.json"))
    monkeypatch.setenv("SF_SECRET_FILE", str(tmp_path / "secret.key"))
    auth.save_users({"admin": {"password": auth.hash_password("pw-12345")}})
    with TestClient(create_app()) as c:
        _ingest(c, _alert_msg())
        r = c.post("/api/alerts/A20270101-0001/action",
                   json={"action": "ack"})
        assert r.status_code == 401
        assert c.get("/api/alerts/A20270101-0001/package").status_code == 401
        c.post("/api/login",
               json={"username": "admin", "password": "pw-12345"})
        r = c.post("/api/alerts/A20270101-0001/action",
                   json={"action": "ack"})
        assert r.status_code == 200
        assert r.json()["review"]["by"] == "admin"
        assert _audit_lines()[-1]["user"] == "admin"


def test_sse_broadcasts_alert_status() -> None:
    """SSE 广播契约（board.md §9）：动作后 alert_status 帧实时推送。"""
    from contextlib import asynccontextmanager

    import uvicorn

    def make_app():
        app = create_app()

        @asynccontextmanager
        async def lifespan(_: object):
            async def do() -> None:
                await asyncio.sleep(0.1)
                await app.state.ingest(_alert_msg(), 12.0)
            asyncio.get_running_loop().create_task(do())
            yield

        app.router.lifespan_context = lifespan  # type: ignore[attr-defined]
        return app

    app = make_app()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    try:
        es = urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/events", timeout=8)
        # 先建立 SSE 订阅，再从另一连接发动作 → alert_status 必经实时流
        time.sleep(0.3)
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/alerts/A20270101-0001/action",
            method="POST",
            data=json.dumps({"action": "ack"}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            assert resp.status == 200
        status: dict[str, Any] | None = None
        t0 = time.monotonic()
        while time.monotonic() - t0 < 6:
            line = es.readline()
            if not line:
                break
            s2 = line.decode(errors="replace").strip()
            if s2.startswith("data: "):
                msg = json.loads(s2[6:])
                if msg["type"] == "alert_status":
                    status = msg["data"]
                    break
        assert status, "SSE 未收到 alert_status 帧"
        assert status["alert_id"] == "A20270101-0001"
        assert status["status"] == "ack"
        assert status["by"] == "anonymous"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
