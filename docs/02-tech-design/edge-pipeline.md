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
  3. 未匹配检测 → tentative 航迹（连续 3 帧命中 → confirmed）；
  4. 未匹配航迹 → coasting（预测外推，>8 帧 → 删除）。
- 状态机：`tentative → confirmed → coasting → (deleted)`。
- 输出：每帧每目标 `{track_id, bbox, conf, tracker_status}`。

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

## 4. 失效模式

| 失效 | 行为 | 对策 |
|---|---|---|
| 杂波亮点误检 | 假航迹 | tracker confirm 门槛过滤 + fusion 质量评估 |
| 目标机动大 | IoU 匹配失败 → coasting | 速度预测容忍 + COAST_FRAMES |
| 帧背压（消费慢） | 回放阻塞或丢帧 | 回放源与管线解耦（队列，M1 单线程顺序即可） |

## 5. 与契约关系

输出即 detect 消息（contracts-v1 §3）；`tracker_status` 直接映射 `confirmed/tentative/coasting`。
