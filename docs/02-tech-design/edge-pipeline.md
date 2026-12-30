# TDD：边缘管线（隼脑）

> v0.1（M0）。范围：`edge/` 模块——回放源→检测→跟踪→MQTT 发布。

## 1. 输入输出

- 输入：合成回放帧序列（`sim/scenario.py` 产物，numpy uint8 灰度帧 + 帧时间戳 + 真值旁路文件）。
- 输出：`sf/{site}/edge/{sensor_id}/detect` MQTT 消息（契约 v1）。

## 2. 管线流程

```
ReplaySource ──帧(t)──▶ Detector ──bbox列表──▶ IoUTracker ──航迹态──▶ Publisher ──MQTT──▶ EMQX
     │                                            │
     └── 真值旁路（仅评测用，不进消息）              └── 帧缓存（断网环形缓冲，M3 激活）
```

### 2.1 ReplaySource（`edge/source/replay.py`）

- 职责：按数据集时间轴吐帧（不是墙钟）；`REPLAY_SPEED` 可加速。
- 帧时间戳：`ts = epoch_start + frame_idx / fps`，epoch_start 由场景文件给定。
- 接口：`frames() -> Iterator[Frame(np.ndarray, ts, frame_id)]`。

### 2.2 Detector（`edge/detect/detector.py`）

- M1 实现：经典 CV 亮点检测——背景帧（场景前 N 帧中值）做差 → 阈值二值化 → 连通域 → 质心+包围盒。依赖：纯 numpy（零深度学习依赖，离线可跑）。
- 模拟失效：按 `miss_rate` 随机丢检（评测难度参数注入点）。
- 接口：`detect(frame: np.ndarray) -> list[Detection(bbox, conf, cls="uav")]`。
- 换装口：M1.5 接 YOLOv8n/v11n（TensorRT 可选）时只替换本类实现，管线其余不动。

### 2.3 IoUTracker（`edge/track/tracker.py`）

- 算法：IoU + 速度预测关联（ByteTrack 思想的极简实现，避免 AGPL 依赖）：
  1. 每航迹 Kalman-lite（匀速模型）预测下一帧 bbox；
  2. 检测与预测 IoU 贪心匹配（IoU>0.3）；
  3. 未匹配检测 → tentative 航迹（连续 3 帧命中且出生以来平均速度
     ≥ `min_confirm_speed_px` → confirmed；速度门限 0 = 关闭）；
  4. 未匹配航迹 → coasting（预测外推，>8 帧 → 删除）。
- 状态机：`tentative → confirmed → coasting → (deleted)`。
- 输出：每帧每目标 `{track_id, bbox, conf, tracker_status}`。

速度门限语义（au410 实测驱动的 v1.3）：确认判据用「出生以来平均
速度」（净位移/帧数），不是 EMA 瞬时速度。原因：EMA 有收敛滞后，
航迹断链重开（detection miss → coast → 新 tentative 轨）后进入慢速
相时，EMA 从 0 收敛、持续低于门限 → 该相全程不发布（144550 段
e2e continuity 80%→73%）。净位移平均：匀速目标第 1 帧起即等于真实
速度（无滞后）；iid 质心抖动自抵消（平均速度 σ/√n 随时间衰减），
静态杂波（持续静止亮源）任意多帧都不确认。五段实测（gate 0.8）：
false_tracks 640→141（-78%），continuity 持平（仅 200510 -0.4pp）。

静态驱逐（v1.4，2026-12-30）：确认时的一次性速度检查可被抖动串
击穿——103046 段实测静态热斑质心 2 帧净漂 ≥1.6px 即满足 0.8 门限，
确认后假轨存活 57-91 帧（大屏持续显示假航迹）。对策：确认 ≠ 永久
放行，确认后持续复核——寿命 ≥ `static_evict_frames`（默认 45 帧）
且出生以来平均速度 < 门限 × 0.25（0.8 → 0.2 px/帧）→ 立即删除
（不走 coasting——外推发布会让大屏继续显示）。阈值 0.25× 依据：
au410 实测静态假轨寿命均值速度 ≤0.15 px/帧，最慢真轨 0.51 px/帧
（悬停相），0.2 居中留双侧余量。门限 0（合成场景）→ 驱逐关闭，
口径不变。实测（103046 段，gate 0.8 + evict 45）：大屏全程单航迹
（真目标），假轨零存活；单位测试覆盖驱逐/慢速真轨存活/门限联动
/速度缓存清理四例（`tests/test_speed_gate.py`）。

### 2.4 Publisher（`edge/publish/mqtt_pub.py`）

- paho-mqtt，QoS1；每帧一条 detect 消息（含全部目标）；`seq` 单调递增。
- 断网缓存（M3 激活，接口预留）：环形缓冲 + 重放。
- 浮点序列化 3 位小数。

## 3. 关键参数

| 参数 | 默认 | 敏感度 | 说明 |
|---|---|---|---|
| DETECT_THRESH | 场景自适应（μ+3σ） | 高 | 亮度阈值 |
| IOU_MATCH | 0.3 | 中 | 关联门槛 |
| CONFIRM_FRAMES | 3 | 中 | tentative→confirmed |
| COAST_FRAMES | 8 | 高 | 航迹删除延迟（漏检容忍） |
| MIN_CONFIRM_SPEED_PX | 0（合成）/ 0.8（au410） | 高 | 静态杂波抑制：确认时出生以来平均速度门槛 |
| STATIC_EVICT_FRAMES | 45 | 中 | v1.4 静态驱逐复核起点：寿命≥此值且平均速度<门限×0.25 → 删除 |

## 4. 失效模式

| 失效 | 行为 | 对策 |
|---|---|---|
| 杂波亮点误检 | 假航迹 | tracker confirm 门槛过滤 + fusion 质量评估 |
| 目标机动大 | IoU 匹配失败 → coasting | 速度预测容忍 + COAST_FRAMES |
| 帧背压（消费慢） | 回放阻塞或丢帧 | 回放源与管线解耦（队列，M1 单线程顺序即可） |

## 5. 与契约关系

输出即 detect 消息（contracts-v1 §3）；`tracker_status` 直接映射 `confirmed/tentative/coasting`。
