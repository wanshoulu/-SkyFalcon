# TDD：云端融合跟踪（云巢 fusion）

> v0.1（M0）/ v0.2（M2 增补 §8–§10）。范围：`cloud/fusion/`——MQTT 消费 → Stone Soup 融合 → track 消息发布。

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

### 3.2 关联（v0.2 修订）

- M1/M2：最近邻（距离门限 = 马氏距离 χ²(2) 0.99 分位 ≈ 9.21）；
- JPDA 是 M3+ 演进项（v0.1 预估 M2，实际 M2 维持最近邻即可达标；演进记录见 roadmap）。

### 3.3 航迹管理

- 起始：连续 3 帧关联成功 → confirmed（与边缘 tracker 参数对齐，双层确认降低假航迹）；
- 删除：>1.5s 无更新（含 coasting 容忍）；
- ID：云端 `T{n}` 全局单调，与边缘 track_id 无映射承诺（M1 单源时大概率一致，但不依赖）。

### 3.4 OOSM（乱序后到；v0.2 修订见 §8.1）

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

## 8. M2 多源关联与时间异步

M2 量测源（参数见 `docs/02-tech-design/msim.md`）：

| 源 | 类型 | 频率 | R（px²） | 时间特性 |
|---|---|---|---|---|
| eo-ir-01 | bbox | 25 fps | bbox 面积驱动（§3.1） | 帧时戳 |
| radar-01 | point + meas_cov | 5 Hz | [64, 64] | 本地系、即时 |
| acoustic-01 | point + meas_cov | 5 Hz | [2025, 2025] | 本地系、**量测时戳滞后 200ms**（声学阵列响应时延） |
| rf-01 | triggers（无位置） | ~1 Hz | — | 事件时戳 |

### 8.1 时间异步与 OOSM（逐传感器判定）

- OOSM 判定从「全局时间轴」改为**逐传感器流**：`ts < 该传感器上一条 ts` 才丢弃；
  跨传感器乱序（声学 200ms 滞后 vs EO/雷达即时）是常态而非异常，不再全局丢弃。
- 滞后量测的滤波口径：量测按自身 ts 关联（ghost 预测 dt<0 时钳位为 0，即在与航迹当前
  epoch 对齐处做更新）。声学滞后 200ms 的航迹位置偏移 ≈ v·0.2s ≈ 8px << σ_acoustic=45px，
  偏差可忽略（解析上界记录于此，M3 若引入高机动再评估 OOSM retrodiction）。
- 删除判定（delete_after_s）仍在每条消息的 ts 上评估；滞后 ts 产生负 miss（天然无害）。
- 契约 §2 envelope 的「OOSM 直接丢弃」语义相应收窄为逐流判定（契约 §3a 注记）。

### 8.2 逐量测 R（定权）

- 点迹源：detection 携带 `meas_cov`（契约 §3a）→ R = diag(meas_cov)；
- EO：R 按 bbox 面积驱动（§3.1 公式，v0.2 落实，替换 M1 实现的固定 R=9）；
- 门限与更新共用同一 S = H·P·Hᵀ + R（马氏距离口径不变）。

### 8.3 关联几何

- 点迹 bbox 足迹（2σ 方框）仅供可视化，不参与关联几何——关联一律用量测点 = bbox 中心
  （点迹足迹中心即量测点，几何口径天然一致）。
- `tracker_status=raw`（契约 §3a）与 confirmed/coasting 同为量测，融合不按状态机过滤。

## 9. 坐标对齐（传感器本地系 → 站点系）

- 传感器注册表（云端静态配置，M2 不做自动标定）：

```python
SENSOR_EXTRINSICS = {
    "radar-01":    {"dx": 60.0,  "dy": -40.0, "rot_deg": 8.0},
    "acoustic-01": {"dx": -120.0, "dy": 90.0, "rot_deg": -12.0},
}
```

- 变换约定（与 `sim/msim.py` 共用同一公式，互为逆）：
  - site → local（传感器侧发布前施加）：
    `p_local = R(θ)·(p_site − center) + center + [dx, dy]`
  - local → site（融合侧 feed 前施加）：`p_site = R(−θ)·(p_local − center − [dx, dy]) + center`
  - `center` = 画面中心（960, 540）；`rot_deg` 绕 center 旋转（图像系 y 向下，顺时针为正）。
- EO/RF 发布即 site 系（`frame: "site"` 默认，免变换）。
- `meas_cov` 不做旋转重定向（θ ≤ 12° 时协方差轴对齐误差 < 4%），M3 标定闭环再引入。

## 10. 像素 → WGS84（站点标定）

```python
SITE_CALIB = {
    "lat0": 39.9042, "lon0": 116.4074,   # 站点原点（WGS84）
    "m_per_px": 0.05,                     # 标定比例（1080p 视场 ≈ 96m × 54m）
    "alt0_m": 50.0,
}
```

- 换算：`east = (x − 960)·m_per_px`，`north = −(y − 540)·m_per_px`（图像 y 向下 → 北为负）；
  `lat = lat0 + north / 111320`，`lon = lon0 + east / (111320·cos(lat0))`，`alt = alt0`。
- 输出挂 track 消息 `data.geo`（契约 §4a）；站点级常量，不做逐航迹修正。
- 等距圆柱近似在 <200m 跨度误差 < 0.01m，POC 口径足够。
