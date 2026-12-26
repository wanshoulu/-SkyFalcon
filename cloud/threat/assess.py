"""威胁评估规则 v1。设计：docs/02-tech-design/threat-assessment.md。

合规红线（AGENTS.md §0 / risk-register R01）：只产建议，永不产执行指令。
"""

from __future__ import annotations

from enum import StrEnum


class ThreatLevel(StrEnum):
    """威胁四级（contracts-v1 §5 level 枚举）。"""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


# advice 模板（threat-assessment.md §3）——固定文案，无执行参数
ADVICE_TEMPLATES: dict[ThreatLevel, str] = {
    ThreatLevel.LOW: "继续监视，无需行动",
    ThreatLevel.MEDIUM: "建议人工复核 EO/IR 画面确认目标属性",
    ThreatLevel.HIGH: "建议通知安保值班负责人，做好复核与上报准备",
    ThreatLevel.CRITICAL: "建议立即上报授权处置机构（按预案联系人），持续跟踪",
}

# 执行指令关键词黑名单（契约测试断言用，risk-register R01 细则）
FORBIDDEN_ADVICE_KEYWORDS = ("干扰", "jammer", "诱骗", "spoof", "摧毁", "打击",
                             "干扰频率", "频率下发", "laser", "kinetic")

# 距离轴分级阈值（视场半径倍数，threat-assessment.md §2 轴 A）
DIST_CRITICAL = 0.15
DIST_HIGH = 0.35
DIST_MEDIUM = 0.60


def classify_by_distance(dist_ratio: float) -> ThreatLevel:
    """距离轴：dist_ratio = 距最近保护核心距离 / 视场半径。纯函数。"""
    if dist_ratio < DIST_CRITICAL:
        return ThreatLevel.CRITICAL
    if dist_ratio < DIST_HIGH:
        return ThreatLevel.HIGH
    if dist_ratio < DIST_MEDIUM:
        return ThreatLevel.MEDIUM
    return ThreatLevel.LOW


class ThreatAssessor:
    """双轴（距离+运动学）评估 + 去抖。参数见 threat-assessment.md §4。M1 实现状态机。"""

    def __init__(self, core_points: list[tuple[float, float]],
                 approach_angle_deg: float = 30.0,
                 derank_delay_s: float = 3.0) -> None:
        self.core_points = core_points
        self.approach_angle_deg = approach_angle_deg
        self.derank_delay_s = derank_delay_s

    def assess(self, track) -> ThreatLevel:
        """输入融合航迹 → 输出威胁等级。M1 实现双轴取大+去抖。"""
        raise NotImplementedError("M1: two-axis rules + hysteresis")
