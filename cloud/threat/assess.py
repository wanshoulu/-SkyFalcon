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
    """双轴（距离+运动学）评估 + 去抖。参数见 threat-assessment.md §4。"""

    def __init__(self, core_points: list[tuple[float, float]],
                 view_radius: float,
                 speed_high_px: float = 80.0,
                 speed_medium_px: float = 30.0,
                 approach_angle_deg: float = 30.0,
                 derank_delay_s: float = 3.0) -> None:
        self.core_points = core_points
        # 视场半径（像素）：距离轴分母。必传——此前硬编码 400（M1
        # 640×480 时代残留）导致 sim 1920×1080 下 dist_ratio 被放大
        # 2.75 倍，距离轴威胁等级系统性失真（Trae 审查 #1，v1.4 修复）。
        self.view_radius = view_radius
        # 运动学轴阈值（px/s）——分辨率耦合参数，随场地几何下发
        self.speed_high_px = speed_high_px
        self.speed_medium_px = speed_medium_px
        self.approach_angle_deg = approach_angle_deg
        self.derank_delay_s = derank_delay_s
        # 去抖状态：track_id → (当前级别, 升级时间戳)
        self._state: dict[str, tuple[ThreatLevel, float]] = {}

    def assess(self, track) -> ThreatLevel:
        """输入融合航迹 → 输出威胁等级。双轴取大 + 升级立即/降级延迟。"""
        # 距离轴：到最近核心的欧氏距离 / 视场半径
        if not self.core_points:
            return ThreatLevel.LOW
        dist = min((track.x - cx) ** 2 + (track.y - cy) ** 2
                   for cx, cy in self.core_points) ** 0.5
        dist_ratio = dist / self.view_radius
        lvl_dist = classify_by_distance(dist_ratio)

        # 运动学轴：速度 + 朝核心分量（接近速度）
        speed = (track.vx ** 2 + track.vy ** 2) ** 0.5
        if speed >= self.speed_high_px:
            lvl_kin = ThreatLevel.HIGH
        elif speed >= self.speed_medium_px:
            lvl_kin = ThreatLevel.MEDIUM
        else:
            lvl_kin = ThreatLevel.LOW

        # 双轴取大
        rank = {"low": 0, "medium": 1, "high": 2, "critical": 3}
        raw = max(lvl_dist, lvl_kin, key=lambda lv: rank[lv.value])

        # 去抖：升级立即生效，降级需持续 derank_delay_s
        import time
        now = time.monotonic()
        prev = self._state.get(track.track_id)
        if prev is None:
            self._state[track.track_id] = (raw, now)
            return raw
        cur, since = prev
        if rank[raw.value] > rank[cur.value]:
            self._state[track.track_id] = (raw, now)  # 升级立即
            return raw
        if rank[raw.value] < rank[cur.value]:
            if now - since >= self.derank_delay_s:
                self._state[track.track_id] = (raw, now)  # 降级确认
                return raw
            return cur  # 降级延迟内维持
        self._state[track.track_id] = (raw, since)
        return raw
