# TDD：云端融合跟踪（云巢 fusion）

> v0.1（M0）。范围：`cloud/fusion/`——MQTT 消费 → Stone Soup 融合 → track 消息发布。

## 1. 输入输出

- 输入：`sf/{site}/edge/+/detect`（多传感器，M1 单源）。
- 输出：`sf/{site}/cloud/track`（2Hz 聚合）+ 供 threat-assess 的航迹内存态。

## 2. 选型

Stone Soup（DSTL，MIT 许可，工业级多目标融合跟踪框架）：滤波/关联/管理组件齐全，M2 多源关联直接受益。备选自研——放弃（重复造轮子且 M2 JPDA 复杂度高）。

## 3. M1 最小管线

```
MQTT sub ──detect帧──▶ Detection 转换 ──▶ Tracker(Kalman + NN关联) ──▶ 航迹内存态 ──▶ 2Hz 聚合发布
                          (bbox中心+尺寸     stonesoup LinearKalmanFilter        track 消息
                           → 量测模型)       + NearestNeighbour 关联
```

### 3.1 量测模型

- 状态向量：`[x, y, vx, vy]`（像素系，匀速模型）；
- 量测：`[x, y]`（bbox 中心），量测噪声 R 由 bbox 面积驱动（远小目标噪声大）：`R = diag(σ², σ²)`，`σ = 1 + 40/√area`。

### 3.2 关联

- M1：最近邻（距离门限 = 马氏距离 χ² 0.99 分位）；
- M2：多源 → JPDA（Stone Soup 组件替换，量测模型不变）。

### 3.3 航迹管理

- 起始：连续 3 帧关联成功 → confirmed（与边缘 tracker 参数对齐，双层确认降低假航迹）；
- 删除：>1.5s 无更新（含 coasting 容忍）；
- ID：云端 `T{n}` 全局单调，与边缘 track_id 无映射承诺（M1 单源时大概率一致，但不依赖）。

### 3.4 OOSM（乱序后到）

- 契约约定：stale 消息（ts 落后当前滤波时间）直接丢弃，fusion 以预测推演；
- 丢弃计数进 heartbeat/metrics（丢包率口径）。

## 4. 发布策略

- 2Hz 聚合：每 500ms 把全部 active 航迹的当前状态发布（不是每个滤波步都发）；
- `quality`：`min(1, hits/10) * exp(-innovation_norm/门限)` 启发式，M1 简化为 `hits/10` 截断。

## 5. 关键参数

| 参数 | 默认 | 说明 |
|---|---|---|
| TRACK_PUBLISH_HZ | 2 | track 消息聚合频率 |
| ASSOC_GATE | χ²(2) 0.99 ≈ 9.21 | 马氏距离门限 |
| CONFIRM_HITS | 3 | 起始确认 |
| DELETE_AFTER_S | 1.5 | 删除时限 |

## 6. 失效模式

| 失效 | 行为 | 对策 |
|---|---|---|
| 假航迹（杂波串起来） | 威胁误报 | 双层 confirm（边缘+云端）+ threat 层距离过滤 |
| 航迹分裂（机动大） | 同目标两条航迹 | M2 JPDA + M3 重关联（本登记簿 R09 对应） |
| 消费积压 | 延迟超标 | detect 帧率 25fps×目标数小，M1 无虞；积压计数进 heartbeat |

## 7. 与契约关系

输入 detect（§3），输出 track（§4）；`state/covariance_diag` 直接来自滤波器状态与协方差。
