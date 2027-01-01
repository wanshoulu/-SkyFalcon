# TDD：威胁评估（threat-assess 规则 v1）

> v0.1（M0）。范围：`cloud/threat/`——融合航迹 → 威胁分级 → alert 消息。
> **合规声明：本模块只产出「建议」，永不产出执行指令（contracts-v1 §5 advice 约束）。**

## 1. 输入输出

- 输入：fusion 航迹内存态（位置、速度、质量、来源传感器）+ 场地配置（保护核心点集，M1 合成场景给定）。
- 输出：`sf/{site}/cloud/alert`（事件驱动：创建/升级/降级/解除）。

## 2. 规则 v1（可解释规则，非 ML——审计要求）

威胁分四级 low/medium/high/critical，按两条独立轴评估取大：

### 轴 A：距离（保护核心）

| 条件（像素系模拟） | 等级 |
|---|---|
| 距最近保护核心 < 0.15×视场半径 | critical |
| < 0.35×半径 | high |
| < 0.6×半径 | medium |
| 其余 | low |

### 轴 B：运动学 + 徘徊（v2 方向性判据）

| 条件 | 等级 |
|---|---|
| 朝向保护核心（速度矢量与指向核心矢量夹角 < 30°）且闭合速度 ≥ 高阈值 | 至少 high |
| 速度 ≥ 高阈值但不朝核心（横穿/远离） | 至少 medium（v2：方向性判据，高速横穿非持续逼近） |
| 速度 ≥ 中阈值 | 至少 medium |
| 徘徊（速度 < 15px/s 且位置漂移 < 40px，持续 > 10s） | 至少 medium |

业界对齐：Drones 2025 "3D Dynamic UAV Threat Assessment Using Approach
Directionality"——接近方向性（速度在「指向保护资产」方向的投影）为核心判据；
v1 纯速度大小分档（无方向）高估横穿/远离目标。

### 轴 C：低空（v2.1，仅 3D 轨）

| 条件 | 等级 |
|---|---|
| StereoTrack.u（相对站点高度）< 50m | 至少 medium |

低空飞行 = 隐蔽突防特征（雷达低空盲区 / 接近投送高度），业界对齐同篇
w_Δh（高度差）判据。2D 轨（FusedTrack）无 u 字段，经 `getattr` 跳过本轴
（不参与不降级）。

### 触发与去抖

- 分级变化（含首次创建）→ 发一条 alert（level 字段为新等级，reason 标注触发轴）；
- 升级即时发；降级/解除延迟 3s 确认（防抖动）；
- 解除：航迹删除或降级到 low 且持续 10s。

## 3. advice 生成（合规隔离点）

| level | advice 模板（M1 固定文案） |
|---|---|
| low | 继续监视，无需行动 |
| medium | 建议人工复核 EO/IR 画面确认目标属性 |
| high | 建议通知安保值班负责人，做好复核与上报准备 |
| critical | 建议立即上报授权处置机构（按预案联系人），持续跟踪 |

- `advice_payload`：M1 恒 null。M5 预留结构化建议（描述「请求何种授权支援」），**永不含频率/功率/坐标执行参数**（risk-register R01 细则）。

## 4. 关键参数

| 参数 | 默认 | 说明 |
|---|---|---|
| CORE_POINTS | 场景给定 | 保护核心像素坐标集 |
| APPROACH_ANGLE | 30° | 趋近判定夹角 |
| CLOSURE_SPEED | speed_high_px 同值 | 闭合速度阈值（px/s） |
| LOITER_SPEED / LOITER_T | 15px/s / 10s | 徘徊判定（v2） |
| LOITER_RADIUS | 40px | 徘徊位置漂移半径（v2） |
| LOW_ALT_M | 50m | 低空判据阈值，stereo 3D 轨（v2.1） |
| DERANK_DELAY | 3s | 降级确认延迟 |

v2（M5 任务链）补记：触发轴标注（距离/接近/徘徊进 `reason_detail`）；
评估器 per-track 状态防泄漏（`prune`，同 main.py last_levels 模式）。
后置拍板项：保护核心价值分级（core_points 加权，改动面大）。

v2.1（M5 任务链）补记：低空轴（轴 C，`LOW_ALT_M=50m`，stereo 3D 轨）；
反制建议 v1 `advice_for(level, axis_kind)`——主触发轴（approach >
loiter > low-alt > speed > distance）场景化建议文案，仍为纯文本
（合规红线不变：`advice_payload` 恒 null，M1 契约约束保持）；RL 仿真
辅助为 v2 后置方向。

审计 v1（M5 任务链第四项·全链路审计）：每条发布的 alert 落
append-only 审计 `data/alert-audit.jsonl`（`SF_ALERT_LOG` 可覆盖，
`cloud/threat/audit.py`）：输出（level/advice）+ 来源（ruleset +
判据参数快照 params——env 覆盖后的实际生效值）+ 证据帧（evidence：
state/geo/u/quality/sensor_ids，发布时刻定格）。审计先行于发布
（写盘失败即整体失败，HITL 审计同款原则）。与 `data/hitl-audit.jsonl`
（人工决策）按 alert_id 关联 → 全链路回放「证据帧→建议→人工决策」。
alert data 增补可选 `ruleset` 字段（contracts v1.6）：建议消息自证
规则版本。业界对齐：EU AI Act Art.12（事件自动记录、≥6 个月留存）
+ Buckler 审计轨迹四要素（输入快照/输出/来源版本/人工动作）+ NIST
SP 800-92（审计记录完整要素）。

## 5. 失效模式

| 失效 | 行为 | 对策 |
|---|---|---|
| 假航迹触发 critical | 误报（最伤信任） | 双层 confirm 上游已滤 + 规则 v2 引入航迹质量权重（quality<0.5 不升 critical） |
| 分级抖动 | alert 风暴 | 去抖（升级即发、降级延迟）+ alert 频率上限 1条/航迹/2s |

## 6. 与契约关系

输出 alert（contracts-v1 §5）；`level/reason/advice` 字段语义以本文为设计源头。
