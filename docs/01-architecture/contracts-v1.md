# 消息契约 v1（MQTT Payload Schemas）

> M1 唯一真理源。变更流程：本文档先行 → 代码跟进 → `tools/check_contracts.py` 契约测试补齐。
> **v1.1（M2 增补，非破坏）**：detect 新增可选 `meas_type` / `frame` / `meas_cov` / `triggers`；`tracker_status` 枚举扩展 `"raw"`；track 新增可选 `geo`（WGS84）。字段缺省 = M1 语义不变，老消息零改动仍合法。
> **v1.2（M3 增补，非破坏）**：新增消息类型 `hard`（边→云难例上报）/ `ota`（云→边模型下发）/ `ota_ack`（边→云应用回执）。缺省不发 = M1/M2 语义不变。
> **v1.5（M4 三维空间建模，非破坏）**：track 增补可选 `est`（单目几何估计，§4b）与 `pos_3d`（双站三角化 3D 航迹，§4c）。缺省不发 = 既有语义不变。依据：docs/00-research/3d-localization-survey.md R1/R2 路线。
> 所有时间戳一律 **UTC ISO-8601** 字符串（如 `2026-12-26T01:29:41.000Z`）。所有 ID 字符串化。坐标单位：像素（M1，图像坐标系）；M2 引入地理坐标（WGS84）。

## 1. 主题清单

| 主题 | 方向 | QoS | 频率 | 说明 |
|---|---|---|---|---|
| `sf/{site}/edge/{sensor_id}/detect` | 边→云 | 1 | 每帧 | 传感器级检测+跟踪帧 |
| `sf/{site}/cloud/track` | 云→屏 | 1 | 2 Hz 聚合 | 融合航迹点 |
| `sf/{site}/cloud/alert` | 云→屏 | 1 | 事件驱动 | 威胁告警 |
| `sf/{site}/cloud/heartbeat` | 云→屏 | 0 | 1 Hz | 云端心跳 |
| `sf/{site}/edge/{sensor_id}/hard` | 边→云 | 1 | 事件驱动 | 难例上报（M3，联合推理闭环） |
| `sf/{site}/cloud/ota` | 云→边 | 1 | 事件驱动 | 模型参数下发（M3） |
| `sf/{site}/edge/{sensor_id}/ota_ack` | 边→云 | 1 | 事件驱动 | OTA 应用回执（M3） |

`{site}` = 站点代号（M1 固定 `testbed`）；`{sensor_id}` = 传感器实例号。命名约定（v1.1）：
`eo-ir-xx`（光电）/ `radar-xx`（雷达点迹）/ `acoustic-xx`（声学）/ `rf-xx`（频谱侦测）。
多传感器频率各自独立（时间异步由 ts 承载，融合侧做逐传感器 OOSM 判定，见 fusion.md §8）。

## 2. Envelope（所有消息外层）

```json
{
  "schema": "sf.v1",
  "type": "detect | track | alert | heartbeat | hard | ota | ota_ack",
  "site": "testbed",
  "source": "eo-ir-01",
  "ts": "2026-12-26T01:29:41.000Z",
  "seq": 12345,
  "data": { }
}
```

- `schema`：契约版本，破坏性变更升 v2。
- `seq`：发送方单调递增，用于丢包检测与重排。
  - 网络重排：按 `ts` 重排（若 `seq` 乱序但 `ts` 单调，视为传输层重排，按 ts 序处理）；
  - 上游断序：OOSM（乱序后到）处理——直接丢弃 stale 消息（fusion 以预测推演）；
  - 丢包：QoS1 + 心跳/seq gap 统计，告警阈值 M1 定为 seq gap > 50 或心跳静默 > 5s。
- 契约测试对 `seq` 用例：单调、重排按 ts、OOSM 丢弃计数进 metrics。

## 2a. 帧级时间约定

- 回放源以「数据集原始帧时间戳」为 `ts` 的基准（不是墙钟）：`ts = epoch_of(dataset start) + frame_idx / fps`，回放速率可加速（`REPLAY_SPEED`），但消息 `ts` 始终反映数据集时间轴（真实物理时间）。
- 端到端延迟 = 大屏收到时刻（墙钟） − 消息 `ts` 对应墙钟映射。延迟统计以 sim/metrics 的跨进程打点为准，见 `docs/04-quality/evaluation-baseline.md`。

## 3. detect 消息（边→云）

```json
{
  "schema": "sf.v1",
  "type": "detect",
  "site": "testbed",
  "source": "eo-ir-02",
  "ts": "2026-12-26T01:29:41.000Z",
  "seq": 12345,
  "data": {
    "frame_id": 20401,
    "frame_ts": "2026-12-26T01:29:41.000Z",
    "detections": [
      {
        "track_id": "7",
        "bbox": [120.0, 88.5, 24.0, 18.0],
        "cls": "uav",
        "conf": 0.87,
        "tracker_status": "confirmed"
      }
    ]
  }
}
```

- `track_id`：边缘跟踪器本地 ID（int → 字符串化）。
- `bbox`：像素坐标 `[x, y, w, h]`，float。
- `cls`：M1 固定 `"uav"`；M2 扩展 `"bird" | "uav" | "unknown"`（鸟机鉴别是野外鲁棒关键，列为 M2 扩展点）。
- `tracker_status`：ByteTrack 级状态机（confirmed/tentative/coasting）。

### 3a. v1.1 增补字段（全部可选，缺省即 M1 语义）

```json
{
  "schema": "sf.v1", "type": "detect", "site": "testbed", "source": "radar-01",
  "ts": "...", "seq": 501,
  "data": {
    "frame_id": 500, "frame_ts": "...",
    "meas_type": "point", "frame": "local",
    "detections": [
      {"track_id": "R500", "bbox": [812.0, 331.0, 8.0, 8.0], "cls": "uav",
       "conf": 0.86, "tracker_status": "raw", "meas_cov": [64.0, 64.0]}
    ]
  }
}
```

- `meas_type`：`"bbox"`（默认，EO/IR 目标框）| `"point"`（点迹：雷达/声学）。
  point 时 `bbox` 为量测不确定度足迹（以量测点为中心的 2σ 方框，仅供大屏可视化），
  融合定权按 `meas_cov`。
- `meas_cov`：每条 detection 可选 `[cxx, cyy]`（px²，量测协方差对角）。缺省时 EO 按
  bbox 面积驱动（fusion.md §3.1：`σ = 1 + 40/√area`）。
- `frame`：`"site"`（默认，已对齐站点公共坐标系）| `"local"`（传感器本地系，云端按
  传感器注册表做逆变换到 site 系，见 fusion.md §9）。
- `triggers`：RF 频谱事件列表（仅 `rf-xx` 源使用，此时 `detections` 可为空）：
  `[{"freq_mhz": 2442.5, "power_dbm": 18.6, "band": "ism-2g4"}]`。
  `freq_mhz` ∈ [900, 6000]，`power_dbm` ∈ [-20, 40]，`band` ∈ {"ism-2g4", "ism-5g8"}。
  触发不携带位置（频谱无测向，M2 口径），只做时空关联告警线索。
- `tracker_status` 扩展枚举 `"raw"`：未过滤的原始点迹（雷达/声学无边缘跟踪器状态机）。
  融合不依赖该字段做滤波决策（点迹与确认航迹同为量测）。

## 4. track 消息（云→屏）

```json
{
  "schema": "sf.v1",
  "type": "track",
  "site": "testbed",
  "source": "fusion-01",
  "ts": "2026-12-26T01:29:41.000Z",
  "seq": 7102,
  "data": {
    "track_id": "T17",
    "state": { "x": 120.5, "y": 88.2, "vx": 12.3, "vy": -4.1 },
    "covariance_diag": [12.5, 9.1, 0.5, 0.3],
    "last_update": "2026-12-26T01:29:41.000Z",
    "sensor_ids": ["eo-ir-01"],
    "quality": 0.91
  }
}
```

- `track_id`：云端融合航迹 ID，格式 `T{int}`（2D 融合）或 `D{int}`（v1.5 §4c 双站 3D 航迹）。
- `state`：融合滤波器状态（像素坐标系，M1）。
- `covariance_diag`：状态协方差对角线，4 元数组；元素序同 `state` 字段
  {x, y, vx, vy}（2027-01-02 澄清注记，2D 融合与 stereo 水平投影统一此序，
  见 fusion.md §13）。
- `quality`：航迹质量 0–1（基于更新次数/新息范数启发式）。
- 浮点序列化：state/cov 值四舍五入到 3 位小数（体积与可读性平衡）。

### 4a. v1.1 增补字段（可选）

```json
"geo": {"lat": 39.9031, "lon": 116.4080, "alt_m": 50.0}
```

- `geo`：WGS84 经纬度 + 海拔（米），由站点标定（像素→米→ENU→WGS84，fusion.md §10）
  从 site 系换算；标定缺失时可缺省。M2 里程：像素→WGS84 对齐口径落地。
  v1.5：`alt_m` 升级为「单目几何估计高度」——可用 `est`（§4b）时
  `alt_m = 站点海拔 + est.range_m·sin(est.el_deg)`，无 `est` 时仍为
  站点海拔示意值。水平经纬度仍走像素标定（地面平面假设），与高度
  估计正交。

### 4b. v1.5 增补字段：est（单目几何估计，可选）

```json
"est": {
  "method": "mono-geometry",
  "range_m": 48.2,
  "range_sigma_m": 9.6,
  "az_deg": 12.3,
  "el_deg": -4.5,
  "size_prior_m": 0.35
}
```

- `method`：`"mono-geometry"`（针孔模型 + 尺寸先验）。v1.5 枚举仅此值；
  `"stereo"` 见 §4c `pos_3d.method`。
- `range_m`：估计距离（米）。`Z = f_px · size_prior_m / h_px`——焦距、
  主点取站点标定假设（cloud/fusion/mono.py MONO_CAM；合成场景
  f_px=960、先验 0.35m），`h_px` 取融合航迹最近一次 EO bbox 高。
- `range_sigma_m`：1σ 距离不确定度（米）。相对误差传播
  `σ_Z/Z ≈ σ_h/h_px`，σ_h=1.5px（bbox 边缘噪声），取下限 2m。
- `az_deg` / `el_deg`：方位/俯仰角（度）。相机系：az 右为正，
  el 上为正（图像 y 向下 → `el = -atan((v-cy)/f)`）。
- `size_prior_m`：本条估计使用的目标尺寸先验（典型消费级四轴
  翼展 0.35m）。
- **精度声明**：单目尺寸先验测距为**示意级**（survey §2：远小目标
  单目深度是公开难题；au410 无焦距元数据与 3D GT）。可验证的 3D
  路线是 §4c（双站三角化，sim 3D 真值口径）。

### 4c. v1.5 增补字段：pos_3d（多站三角化 3D 航迹，可选）

```json
"pos_3d": {
  "e": 12.3, "n": -45.6, "u": 58.7,
  "sigma": [3.1, 2.8, 4.2],
  "method": "stereo"
}
```

- `e/n/u`：ENU 坐标（米，原点=站点标定原点，与 geo.py 同一原点）。
- `sigma`：各轴 1σ（米，3 元数组）。
- `method`：`"stereo"`（多站视线三角化 + 3D EKF）。
- 语义：EO 站组（eo-a/eo-b/eo-c 注册表，可子集配置）各自像素观测 →
  站际配对窗 ±0.1s 成组 → ≥2 站即三角化（恰 2 站视线最近点；≥3 站
  超定 LS + 离群站剔除 + 站健康度隔离，某站离线自然回落双站）→
  3D 匀速 EKF 平滑。相机外参由云端注册表
  （cloud/fusion/stereo.py STEREO_RIG，与 sim/stereo.py 同值——
  契约测试断言投影互逆，同 SENSOR_EXTRINSICS 模式）。
- `pos_3d` 与 `est` 互斥建议：有双站观测时不发 `est`（几何可解
  时不用弱先验）。
- 双站航迹独立编址：`track_id` 用 `D{int}`（与 2D 融合的 `T{int}`
  隔离，两引擎并跑不冲突）。§4 `state` 对双站航迹 = 3D 位置的水平
  投影（ENU → site 像素平面，geo.py 标定逆变换），威胁评估与大屏
  复用像素口径；`covariance_diag` 为投影像素²（元素序同 §4 state 注记）。

## 5. alert 消息（云→屏）

```json
{
  "schema": "sf.v1",
  "type": "alert",
  "site": "testbed",
  "source": "fusion-01",
  "ts": "2026-12-26T01:29:41.000Z",
  "seq": 9987,
  "data": {
    "alert_id": "A20261226-0001",
    "track_id": "T17",
    "level": "high",
    "reason": "intrusion-geofence",
    "reason_detail": "距离保护核心 < 150m",
    "advice": "建议人工复核EO/IR确认",
    "advice_payload": null,
    "ruleset": "threat-v2.1"
  }
}
```

- `level`：威胁四级（low/medium/high/critical），规则 v1 基于运动学+场地（详见 `docs/02-tech-design/threat-assessment.md`）。
- `advice`：建议文本，**永不包含执行指令**（无干扰频率、无打击坐标下发）；`advice_payload` M1 恒 null，预留给授权机构的结构化建议（合规隔离点）。
- `reason` v1.1 扩展取值：`"rf-emission"`（频谱事件与航迹时空关联，M2）。仍为自由文本字段，枚举约束不进校验器。
- `track_id`：引用对应航迹 ID（`T{int}` 2D / `D{int}` 3D，v1.5 §4c）。
- `ruleset`（v1.6 增补，可选）：威胁评估规则版本标识（`threat-{x.y}`，与 `cloud/threat/assess.py` `RULESET_VERSION` 同步）——M5 全链路审计：每条建议可追溯到规则版本。缺省合法（≤v1.5 消息向后兼容）。

## 6. heartbeat 消息（云→屏）

```json
{ "schema": "sf.v1", "type": "heartbeat", "site": "testbed", "source": "fusion-01", "ts": "...", "seq": 4321, "data": { "lag_ms": 12, "fps": 25 } }
```

## 6a. hard 消息（边→云，M3）

```json
{
  "schema": "sf.v1", "type": "hard", "site": "testbed", "source": "eo-ir-01",
  "ts": "2026-12-26T01:29:41.000Z", "seq": 300,
  "data": {
    "frame_id": 402,
    "frame_ts": "2026-12-26T01:29:41.000Z",
    "trigger": "track-lost",
    "coasting_tracks": 1,
    "published_tracks": 0,
    "detector_params": {"detect_sigma": 3.0, "min_area_px": 4}
  }
}
```

- `trigger`：`"track-lost"`（confirmed→coasting 转移，一次）| `"miss-streak"`
  （coasting 持续期间周期性再上报，默认每 15 帧）。
- `coasting_tracks` / `published_tracks`：上报时刻的边缘跟踪器状态快照。
- `detector_params`：上报时检测器参数快照（云端聚合做参数寻优的起点）。
- 语义：新息大（航迹丢失/持续丢检）的帧自动上报 → 云端聚合 → OTA 闭环。
  hard 消息不携带帧像素（帧在数据集/边缘本地，云端按 frame_id 回查）。

## 6b. ota 消息（云→边，M3）

```json
{
  "schema": "sf.v1", "type": "ota", "site": "testbed", "source": "ota-01",
  "ts": "2026-12-26T02:00:00.000Z", "seq": 12,
  "data": {
    "model_version": "m-2",
    "params": {"detect_sigma": 2.4, "min_area_px": 4},
    "rollout_pct": 100,
    "hard_count": 13,
    "training_note": "recall 0.10→0.77, far_tracks +0"
  }
}
```

- `model_version`：`m-{n}` 单调递增（云端 OtaManager 分配）。
  边缘仅接受 n **大于当前生效版本**的下发（v1.4：域外拒绝不消耗
  版本号——见 §6c）。
- `params`：检测器参数字典（键域 = BlobDetector/IoUTracker 构造参数子集：
  `detect_sigma` ∈ [1.5, 4.0]、`min_area_px` ∈ [2, 16]、
  `min_confirm_speed_px` ∈ [0, 2.0]（v1.3：静态杂波抑制速度门限，
  px/帧——确认时要求「出生以来平均速度」（净位移/帧数，见 TDD §2.3），
  au410 校准 0.8；0 = 关闭——合成场景默认）；未来 YOLO 换装后为
  权重引用 + 预处理参数——契约层不变，params 键域演进记录在 TDD）。
- `rollout_pct`：灰度比例（M3 POC 恒 100；100 之外的值留给 M4+ 灰度）。
- `hard_count` / `training_note`：聚合依据摘要（可审计性）。

## 6c. ota_ack 消息（边→云，M3）

```json
{
  "schema": "sf.v1", "type": "ota_ack", "site": "testbed", "source": "eo-ir-01",
  "ts": "2026-12-26T02:00:01.000Z", "seq": 305,
  "data": {
    "model_version": "m-2",
    "applied": true,
    "from_version": "m-1",
    "frame_id": 410
  }
}
```

- `applied`：参数是否生效（参数域校验失败 → false，边缘继续用旧参数）。
- **v1.4 语义**：域外拒绝时边缘**版本不前进**（当前生效版本保持
  `from_version`，不落盘）；回执 `model_version` = 被拒版本、
  `applied=false`。同版本重发（参数修复后）可被再次接受——幂等门槛
  「n > 当前生效版本」不变。云端对 `applied=false` 回执记为异常
  （基线回退 + 告警），**不做同版本重试**：参数域校验是确定性的，
  同 payload 重试必然再失败；防重复下发改由云端版本对账承担，
  不由边缘预支版本号承担。
- `from_version`：切换前版本（版本审计链）。
- 边缘把生效参数持久化到本地 state 目录；进程重启时加载并在启动后补发
  `ota_ack`（`from_version` = 加载值，语义为「当前生效版本回执」）。

## 7. 契约测试

`tools/check_contracts.py`：对各消息类型造样例 → JSON Schema 校验 + 字段语义检查（ts 格式、seq 单调、bbox 合法、level 枚举、advice 无执行指令关键词、v1.1/v1.2 增补字段类型与取值域）。校验器本身被 `tests/test_contracts.py` 覆盖（含 v1.0 老消息向后兼容用例）。

## 8. 演进

- v1.1（M2）：detect 增补 `meas_type` / `frame` / `meas_cov` / `triggers`（§3a）、`tracker_status` 扩展 `"raw"`、track 增补 `geo`（§4a）、`reason` 扩展 `"rf-emission"`。全部非破坏。
- v1.2（M3）：新增 `hard` / `ota` / `ota_ack` 消息（§6a/§6b/§6c）+ 主题清单三项。非破坏。
- v1.3（M1.5 优化）：`params` 键域增补 `min_confirm_speed_px`（§6b）——静态杂波抑制速度门限。非破坏。
- v1.4（正确性修复）：§6b/§6c 域外拒绝的版本语义——边缘版本不前进、
  云端不重试（记异常 + 基线回退）。非破坏（合法下发路径行为不变；
  域外拒绝路径的版本/回执语义修正）。
- v1.5（M4 三维空间建模）：track 增补可选 `est`（§4b 单目几何估计）/
  `pos_3d`（§4c 双站三角化 3D 航迹）；`geo.alt_m` 语义升级为
  单目几何估计高度（无 est 时保持站点海拔示意值）。非破坏。
- v1.6（M5 全链路审计）：alert data 增补可选 `ruleset`（§5）——威胁
  评估规则版本标识（`threat-v2.1`），建议消息自证规则版本；系统侧
  append-only 审计 `data/alert-audit.jsonl`（证据帧+判据参数快照，与
  hitl-audit 按 alert_id 关联成全链路）。非破坏。
- v1.x：字段新增（非破坏）。
- v2：破坏性变更（坐标系切 WGS84、cls 扩展）。
