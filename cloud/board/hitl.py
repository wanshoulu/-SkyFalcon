"""人在回路（M5）：告警复核动作、审计日志、授权机构移交包。

业界基准（2027-01-01 调研）：
- ISA-18.2 / IEC 62682（GB/T 41261）告警状态机：未确认 → 已确认（ACKED），
  确认记录操作员 + 时间戳——ack/dismiss/escalate 三动作同源扩展；
- ICAO《Protection of Civil Aviation Infrastructure Against Unmanned
  Aircraft》：分级响应协议 + 明确升级阈值——escalate 即升级移交；
- DoD Directive 3000.09 / EU AI Act Art.14：人工监督须可覆盖/改判
  （dismiss 改判 = override，防自动化偏见）。
合规红线（AGENTS.md §0 + risk-register R01）：移交包与 advice 同口径——
只描述「请求授权机构何种支援」，永不含执行参数；黑名单同检。
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cloud.threat.assess import FORBIDDEN_ADVICE_KEYWORDS

# 动作枚举（M5 v1）。ack=人工复核确认；dismiss=误报改判；escalate=升级
# 移交授权机构（终态——系统侧流程结束，处置决定在系统外）。
ACTIONS = ("ack", "dismiss", "escalate")


def _now_iso() -> str:
    t = datetime.now(UTC)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def audit_file() -> Path:
    """审计日志路径（每次读取环境变量，便于测试/多部署隔离）。"""
    return Path(os.environ.get("SF_HITL_LOG", "data/hitl-audit.jsonl"))


def track_snapshot(track: dict[str, Any] | None) -> dict[str, Any]:
    """升级时刻的航迹证据快照（决策证据定格，非移交包生成时的实时态）。"""
    if not track:
        return {}
    return {
        "state": track.get("state"),
        "geo": track.get("geo"),
        "quality": track.get("quality"),
        "last_update": track.get("last_update"),
        "sensor_ids": track.get("sensor_ids"),
    }


def apply_action(alert: dict[str, Any], action: str, user: str, note: str,
                 track: dict[str, Any] | None) -> dict[str, Any]:
    """动作 → review 记录（由 server 就地标注到告警条目上）。"""
    review: dict[str, Any] = {
        "status": action, "by": user, "ts": _now_iso(), "note": note or ""}
    if action == "escalate":
        review["snapshot"] = track_snapshot(track)
    return review


def append_audit(user: str, alert: dict[str, Any],
                 review: dict[str, Any]) -> None:
    """append-only JSONL：每动作一行（改判全留痕）。

    审计为持久真值——内存 review 随 100 条告警窗口滚动消失，
    重启后状态复位但历史决策可查。
    """
    record: dict[str, Any] = {
        "ts": review["ts"], "user": user,
        "alert_id": alert.get("alert_id", ""),
        "track_id": alert.get("track_id", ""),
        "level": alert.get("level", ""),
        "action": review["status"], "note": review.get("note", ""),
    }
    if "snapshot" in review:
        record["snapshot"] = review["snapshot"]
    path = audit_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def handover_package(alert: dict[str, Any]) -> str:
    """授权机构移交包（纯文本，值班员线下转交：电话/传真/复制）。

    合规红线：与 advice 同口径——不含频率/功率/坐标类执行参数；
    FORBIDDEN_ADVICE_KEYWORDS 运行时 assert 与 _alert_payload 管线同款
    （reason_detail/advice 均为透传字段，守卫不能只靠测试约定）。
    """
    review = alert.get("review") or {}
    snap = review.get("snapshot") or {}
    st = snap.get("state") or {}
    geo = snap.get("geo") or {}
    lines = [
        "SkyFalcon 反无人机系统 · 授权机构移交包",
        "=" * 56,
        f"移交告警: {alert.get('alert_id', '')}",
        f"告警级别: {alert.get('level', '')}",
        f"触发航迹: {alert.get('track_id', '')}",
        f"触发原因: {alert.get('reason', '')} — {alert.get('reason_detail', '')}",
        f"系统建议: {alert.get('advice', '')}",
        f"升级操作: {review.get('by', '')} @ {review.get('ts', '')}",
    ]
    if snap:
        lines += [
            f"航迹证据: 位置({st.get('x')}, {st.get('y')})px "
            f"速度({st.get('vx')}, {st.get('vy')})px/s",
            f"          估计地理 {geo.get('lat')}, {geo.get('lon')}, "
            f"高度 {geo.get('alt_m')}m",
            f"          传感器 {', '.join(snap.get('sensor_ids') or [])} "
            f"质量 {snap.get('quality')}",
        ]
    lines += [
        "-" * 56,
        "处置决定与执行由授权机构作出。",
        "本系统仅提供态势感知与建议，不含任何执行参数。",
    ]
    text = "\n".join(lines)
    assert not any(kw in text for kw in FORBIDDEN_ADVICE_KEYWORDS), \
        "移交包文本触犯执行关键词黑名单（R01）"
    return text
