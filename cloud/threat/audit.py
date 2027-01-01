"""系统侧告警审计（M5 全链路审计 v1）：证据帧 + 规则版本落盘。

业界基准（2027-01-01 调研）：
- EU AI Act Art.12/19：高风险 AI 系统须技术上允许自动记录事件（logs）
  覆盖系统生命周期，留存 ≥6 个月——append-only JSONL 为落地形态；
- Buckler《Audit Trail Explainability》审计轨迹四要素：输入（定格
  快照）+ 输出 + 来源（规则/配置版本）+ 人工动作——本模块补前半环
  「证据帧→建议」，人工决策环由 cloud/board/hitl.py 承接；
- NIST SP 800-92 / FedRAMP AU-3：审计记录须含完整要素
  （何时 / 何事 / 依据什么版本与参数）。

闭环：本文件（alert-audit.jsonl，证据帧→建议）与 hitl-audit.jsonl
（人工决策）按 alert_id 关联 → 全链路回放。board 内存窗口滚动 100 条
+ 重启复位——持久真值在此。审计先行于发布（写盘失败即整体失败，
与 HITL 审计先行于内存变更同款原则）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from cloud.threat.assess import ThreatAssessor


def audit_file() -> Path:
    """审计日志路径（每次读取环境变量，测试/多部署隔离——SF_HITL_LOG 同款）。"""
    return Path(os.environ.get("SF_ALERT_LOG", "data/alert-audit.jsonl"))


def params_snapshot(assessor: ThreatAssessor) -> dict[str, Any]:
    """判据参数快照：实际生效值（env 覆盖后）——「exact configuration」。

    ruleset 版本对应代码常量，但构造参数可被部署 env 覆盖
    （SF_VIEW_RADIUS 等）——版本号 + 参数快照双保险，回放可精确复算。
    """
    return {
        "core_points": [list(c) for c in assessor.core_points],
        "view_radius": assessor.view_radius,
        "speed_high_px": assessor.speed_high_px,
        "speed_medium_px": assessor.speed_medium_px,
        "approach_angle_deg": assessor.approach_angle_deg,
        "derank_delay_s": assessor.derank_delay_s,
        "loiter_speed_px": assessor.loiter_speed_px,
        "loiter_radius_px": assessor.loiter_radius_px,
        "loiter_t_s": assessor.loiter_t_s,
        "low_alt_m": assessor.low_alt_m,
    }


def track_evidence(track: Any) -> dict[str, Any]:
    """航迹证据帧快照（发布时刻定格）：评估输入的证据留痕。

    兼容 2D/3D 轨（u 仅 StereoTrack 有——同 assess 低空轴 getattr 口径）。
    """
    return {
        "state": {"x": round(track.x, 3), "y": round(track.y, 3),
                  "vx": round(track.vx, 3), "vy": round(track.vy, 3)},
        "geo": getattr(track, "geo", None),
        "u_m": getattr(track, "u", None),
        "hits": getattr(track, "hits", None),
        "quality": round(track.quality, 3),
        "sensor_ids": sorted(track.sensor_ids),
    }


def append_alert_audit(ts: str, payload: dict[str, Any],
                       assessor: ThreatAssessor, track: Any) -> None:
    """append-only JSONL：每条发布的 alert 一行（系统侧半环）。"""
    record: dict[str, Any] = {
        "ts": ts,
        "alert_id": payload.get("alert_id", ""),
        "track_id": payload.get("track_id", ""),
        "level": payload.get("level", ""),
        "reason": payload.get("reason", ""),
        "reason_detail": payload.get("reason_detail", ""),
        "axis_kind": assessor.axis_kind.get(payload.get("track_id", ""), ""),
        "advice": payload.get("advice", ""),
        "ruleset": payload.get("ruleset", ""),
        "params": params_snapshot(assessor),
        "evidence": track_evidence(track),
    }
    path = audit_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
