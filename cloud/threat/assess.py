"""威胁评估规则 v2。设计：docs/02-tech-design/threat-assessment.md。

合规红线（AGENTS.md §0 / risk-register R01）：只产建议，永不产执行指令。

v2（M5 任务链）：运动学轴升级 + 徘徊判据 + 触发轴标注，忠实落地设计
文档 §2 轴 B 的原有定义（v1 只实现了速度大小分档）。业界对齐：Drones
2025 "3D Dynamic UAV Threat Assessment Using Approach Directionality"
（接近方向性为核心判据）+ 蜂群态势感知实践（速度-目标连线夹角联合判据）。
"""

from __future__ import annotations

import math
import time
from enum import StrEnum


class ThreatLevel(StrEnum):
    """威胁四级（contracts-v1 §5 level 枚举）。"""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


# 规则版本标识（M5 全链路审计，contracts v1.6 alert.data.ruleset）：
# 判据/阈值/建议文案有实质演进时递增（v2.1 = 低空轴 + 主轴建议）——
# 审计回放按此追溯「这条建议按哪个版本规则算出」。
RULESET_VERSION = "threat-v2.1"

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

# 徘徊判据默认参数（threat-assessment.md §2 轴 B / §4）：悬停侦察类
# 行为——速度低 + 位置漂移小于半径，持续 loiter_t_s → 至少 medium。
LOITER_SPEED_PX = 15.0    # 徘徊速度上限（px/s，分辨率耦合）
LOITER_RADIUS_PX = 40.0   # 徘徊位置漂移半径（px）
LOITER_T_S = 10.0         # 徘徊持续时间门槛（设计文档定标）

# 低空突防判据（v2.1 轴 C，M5）：stereo 3D 轨 u（相对站点高度，米）
# < low_alt_m → 至少 medium。业界对齐 w_Δh 判据（Drones 2025 高度差轴）：
# 低空飞行是隐蔽突防特征（雷达低空盲区 / 接近投送高度）。2D 轨无 u
# 字段（getattr 兼容），不参与本轴。
LOW_ALT_M = 50.0


# 触发轴感知建议文案（M5 反制建议 v1：可解释规则）——合规红线
# （risk-register R01）：只描述「请求何种授权支援/人工动作」，永不产
# 执行指令、无频率/功率/坐标执行参数；advice_payload 恒 null（契约
# §5 M1 约束保持）。RL 仿真辅助为 v2 后置方向。
_ADVICE_APPROACH = {
    ThreatLevel.MEDIUM: "目标正向保护核心方向逼近，建议人工复核 EO/IR 画面确认意图",
    ThreatLevel.HIGH: "目标正持续逼近保护核心，建议通知安保值班负责人并预置上报流程",
    ThreatLevel.CRITICAL: "目标逼近保护核心，建议立即上报授权处置机构（按预案联系人），持续跟踪",
}
_ADVICE_LOITER = {
    ThreatLevel.MEDIUM: "目标低速徘徊疑似侦察行为，建议人工复核 EO/IR 画面确认意图",
    ThreatLevel.HIGH: "目标在核心区附近徘徊，建议通知安保值班负责人并确认处置预案",
    ThreatLevel.CRITICAL: "目标在核心区徘徊，建议立即上报授权处置机构（按预案联系人），持续跟踪",
}
_ADVICE_LOW_ALT = {
    ThreatLevel.MEDIUM: "目标保持低空飞行（突防特征），建议人工复核确认高度与意图",
    ThreatLevel.HIGH: "低空目标接近保护核心，建议通知安保值班负责人，关注高度与航向变化",
    ThreatLevel.CRITICAL: "低空目标进入核心区，建议立即上报授权处置机构（按预案联系人），持续跟踪",
}
_AXIS_ADVICE_TABLES = {
    "approach": _ADVICE_APPROACH,
    "loiter": _ADVICE_LOITER,
    "low-alt": _ADVICE_LOW_ALT,
}


def advice_for(level: ThreatLevel, axis_kind: str | None) -> str:
    """建议文案 = 级别 × 主触发轴（threat-assessment.md §3 + M5）。

    approach/loiter/low-alt 主轴 → 场景化文案；距离/速度主轴与
    low 级 → M1 固定模板（口径不变）。
    """
    if level is ThreatLevel.LOW or axis_kind is None:
        return ADVICE_TEMPLATES[level]
    return _AXIS_ADVICE_TABLES.get(axis_kind, {}).get(level,
                                                      ADVICE_TEMPLATES[level])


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
    """四判据评估 + 去抖。参数见 threat-assessment.md §4。

    - 距离轴：到最近核心距离 / 视场半径四档；
    - 运动学轴（v2）：高速档需朝核心——速度与「指向核心」方向夹角 <
      approach_angle_deg 且闭合速度 ≥ speed_high_px 才 high；纯速度
      大小（横穿/远离）封顶 medium（方向性判据，业界对齐）；
    - 徘徊轴（v2）：低速 + 位置漂移 < loiter_radius_px 持续 ≥
      loiter_t_s → 至少 medium；
    - 低空轴（v2.1）：3D 轨 u < low_alt_m → 至少 medium（仅
      StereoTrack 有 u 字段，FusedTrack 经 getattr 跳过本轴）。
    """

    def __init__(self, core_points: list[tuple[float, float]],
                 view_radius: float,
                 speed_high_px: float = 80.0,
                 speed_medium_px: float = 30.0,
                 approach_angle_deg: float = 30.0,
                 derank_delay_s: float = 3.0,
                 loiter_speed_px: float = LOITER_SPEED_PX,
                 loiter_radius_px: float = LOITER_RADIUS_PX,
                 loiter_t_s: float = LOITER_T_S,
                 low_alt_m: float = LOW_ALT_M) -> None:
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
        self.loiter_speed_px = loiter_speed_px
        self.loiter_radius_px = loiter_radius_px
        self.loiter_t_s = loiter_t_s
        self.low_alt_m = low_alt_m
        # 去抖状态：track_id → (当前级别, 升级时间戳)
        self._state: dict[str, tuple[ThreatLevel, float]] = {}
        # 徘徊跟踪：track_id → (起始时刻, 起始 x, 起始 y)
        self._loiter: dict[str, tuple[float, float, float]] = {}
        # 触发轴标注（threat-assessment.md §2「reason 标注触发轴」）：
        # track_id → 最近一次评估的触发轴描述，alert reason_detail 消费
        self.axis_reason: dict[str, str] = {}
        # 主触发轴（M5 反制建议 v1）：track_id → approach/loiter/
        # low-alt/speed/distance，advice_for(level, kind) 消费
        self.axis_kind: dict[str, str] = {}

    def assess(self, track) -> ThreatLevel:
        """输入融合航迹 → 输出威胁等级。三判据取大 + 升级立即/降级延迟。

        兼容 FusedTrack（2D）/ StereoTrack（3D，属性同构）——v2 仍只读
        x/y/vx/vy/track_id；3D 高度轴为后续拍板项（业界 w_Δh 判据）。
        """
        if not self.core_points:
            return ThreatLevel.LOW
        # 距离轴：到最近核心的欧氏距离 / 视场半径
        cx, cy = min(
            self.core_points,
            key=lambda c: (track.x - c[0]) ** 2 + (track.y - c[1]) ** 2)
        dist = ((track.x - cx) ** 2 + (track.y - cy) ** 2) ** 0.5
        dist_ratio = dist / self.view_radius
        lvl_dist = classify_by_distance(dist_ratio)

        now = time.monotonic()
        speed = (track.vx ** 2 + track.vy ** 2) ** 0.5

        # 运动学轴 v2：接近分量（速度在「指向核心」方向的投影，>0 逼近）
        lvl_kin = ThreatLevel.LOW
        kin_note = ""
        kin_kind = ""
        if speed > 0.0 and dist > 0.0:
            closure = (track.vx * (cx - track.x) + track.vy * (cy - track.y)
                       ) / dist
            cosang = max(-1.0, min(1.0, closure / speed))
            ang = math.degrees(math.acos(cosang))
            if ang < self.approach_angle_deg and closure >= self.speed_high_px:
                lvl_kin = ThreatLevel.HIGH
                kin_note = f"接近 {closure:.0f}px/s@{ang:.0f}°"
                kin_kind = "approach"
            elif speed >= self.speed_high_px:
                # 高速但不朝核心（横穿/远离）→ 封顶 medium：方向性判据，
                # 高速横穿目标数秒离场，非持续逼近（v1 为无方向 high）
                lvl_kin = ThreatLevel.MEDIUM
                kin_note = f"高速 {speed:.0f}px/s 偏离 {ang:.0f}°"
                kin_kind = "speed"
            elif speed >= self.speed_medium_px:
                lvl_kin = ThreatLevel.MEDIUM
                kin_note = f"速度 {speed:.0f}px/s"
                kin_kind = "speed"

        # 徘徊轴（v2）：低速 + 位置漂移 < 半径，持续 ≥ loiter_t_s。
        # 时间基 = 墙钟 monotonic（与去抖同口径）：回放提速 >1 时徘徊
        # 判据偏保守（少报警），方向可接受。
        lvl_loiter = ThreatLevel.LOW
        loiter_note = ""
        if speed < self.loiter_speed_px:
            lo = self._loiter.get(track.track_id)
            drift = (math.inf if lo is None else
                     ((track.x - lo[1]) ** 2 + (track.y - lo[2]) ** 2) ** 0.5)
            if lo is None or drift >= self.loiter_radius_px:
                self._loiter[track.track_id] = (now, track.x, track.y)
            elif now - lo[0] >= self.loiter_t_s:
                lvl_loiter = ThreatLevel.MEDIUM
                loiter_note = f"徘徊 {now - lo[0]:.0f}s"
        else:
            self._loiter.pop(track.track_id, None)

        # 低空轴（v2.1）：仅 3D 轨（StereoTrack.u，相对站点高度米）。
        # 2D 轨（FusedTrack）无 u 字段 → getattr None，不参与本轴。
        lvl_alt = ThreatLevel.LOW
        alt_note = ""
        u = getattr(track, "u", None)
        if u is not None and u < self.low_alt_m:
            lvl_alt = ThreatLevel.MEDIUM
            alt_note = f"低空 {u:.0f}m"

        # 四判据取大
        rank = {"low": 0, "medium": 1, "high": 2, "critical": 3}
        raw = max(lvl_dist, lvl_kin, lvl_loiter, lvl_alt,
                  key=lambda lv: rank[lv.value])

        # 主触发轴（advice_for 消费）：逼近 > 徘徊 > 低空 > 速度 > 距离
        # （行为/逼近类判据比几何背景更有战术解释力）
        kind = (kin_kind if kin_kind == "approach"
                else "loiter" if loiter_note
                else "low-alt" if alt_note
                else kin_kind if kin_kind
                else "distance")
        self.axis_kind[track.track_id] = kind

        # 触发轴标注（reason_detail 消费）：距离恒列（首要判据背景），
        # 运动/徘徊/低空仅列非 low 判据
        notes = [f"距离 {dist_ratio:.2f}R"]
        if kin_note:
            notes.append(kin_note)
        if loiter_note:
            notes.append(loiter_note)
        if alt_note:
            notes.append(alt_note)
        self.axis_reason[track.track_id] = "; ".join(notes)

        # 去抖：升级立即生效，降级需持续 derank_delay_s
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

    def prune(self, active_ids: set[str]) -> None:
        """裁剪已消亡航迹的状态（防 7×24 回放下 dict 无限增长）。

        main.py 在 active 集变化时调用（last_levels 同款防泄漏模式）。
        航迹 id 单调递增不复用，裁剪后 tid 重现按新轨处理。
        """
        for tid in list(self._state):
            if tid not in active_ids:
                self._state.pop(tid, None)
                self._loiter.pop(tid, None)
                self.axis_reason.pop(tid, None)
                self.axis_kind.pop(tid, None)
