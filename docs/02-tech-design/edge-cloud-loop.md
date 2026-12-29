# TDD：边云闭环（M3）

> v0.1（M3）。范围：`edge/ota.py`、`edge/journal.py`、`cloud/ota_manager.py`——联合推理参数寻优、难例回传、模型 OTA、断网自治四闭环。
> 契约：hard / ota / ota_ack 三消息见 [contracts-v1 §7](../01-architecture/contracts-v1.md)。

## 1. 输入输出

- 输入：云端下发的 `sf/{site}/cloud/ota` 消息（新参数 + 版本）；边缘检测新息（低置信/无匹配）作为难例信号。
- 输出：`sf/{site}/edge/{sensor_id}/hard`（难例帧回传）、`sf/{site}/edge/{sensor_id}/ota_ack`（应用确认）；本地 `params.json` 热切换（无重启）。

## 2. 三闭环流程

```
边缘(edge)                                    云端(cloud)
  detect 流 ──────────────────────────────▶  fusion/threat（M1/M2 链路不变）
  hard: 新息大/低置信帧 ──SF_OTA_HARD_MIN──▶  ota_manager.record_hard
  （断链时 journal 落盘，恢复后 drain）        hard_count≥hard_min?
                                                └─ 单飞 retrain：基线 + 候选网格
                                                   evaluate_params_on_scenario
                                                   （离线回放寻优，防降级门槛）
                                                   gain≥min_gain_pp → 推 ota
  ota: {params, version} ◀─────────────────  publish sf/{site}/cloud/ota
  OtaApplier: 参数写盘(mkdir) + 热切换
  ota_ack ─────────────────────────────────▶  记 ack → 部署终态
```

### 2.1 难例判据（edge/main.py）

- `tracker_status == tentative`（新航迹未被确认）或 `len(detections) == 0`（帧级漏检）→ 记 hard 帧；
- 回放/断链时 hard 与 detect 走同一 journal（`SF_JOURNAL_PATH`），保证断网期间难例不丢。

### 2.2 云端寻优（cloud/ota_manager.py）

- 触发：`hard_count ≥ hard_min` 且无在飞 retrain（单飞，防重入）；
- 候选：`CANDIDATE_GRID`（detect 阈值 × 最小连通域 × 静态杂波速度门限，
  v1.3 起含 `min_confirm_speed_px` 维度，契约 §6b）；
- 评估：`evaluate_params_on_scenario`——在 `SF_DATA_PREFIX` 场景上离线回放（渲染帧→检测→recall/false_tracks），**评估基线是当前已部署参数**，非网格首项；
- 防降级三门槛：`recall 提升幅度 ≥ min_gain_pp`、`false_tracks ≤ false_track_tolerance`、否则保持现网；批次消费后清零（无增益也消费，防难例堆积永不触发）；
- 场景不可读/评估异常：返回 None，批次保留，下轮重试。

### 2.3 边缘应用（edge/ota.py）

- OtaApplier 订阅 `sf/{site}/cloud/ota`；收到后：
  1. `params.json` 原子写（`mkdir -p` 状态目录——诊断教训：目录不存在时写盘异常被 paho 回调吞掉，ack 永不发出）；
  2. 检测器参数热切换（`DETECT_SIGMA`/`MIN_BLOB_AREA`/`MIN_CONFIRM_SPEED_PX`，
     v1.3：tracker 速度门限随 OTA 生效），不重启进程；
  3. 回 `ota_ack`（含 version + applied epoch）。

### 2.4 断网自治（edge/journal.py）

- detect/hard 消息发布前先落盘（append-only jsonl）；
- 断链恢复后 `drain()` 重放到 broker，**零丢失**：`direct + buffered` 与发布侧计数一致；
- e2e 实测（m3c 场景，断链 40s）：direct=30、buffered=1219、drain 1219/1219。

## 3. 关键参数

| 参数 | 默认 | 敏感度 | 说明 |
|---|---|---|---|
| SF_OTA_HARD_MIN | 3（e2e 用 2） | 高 | 触发寻优的难例数门槛 |
| SF_OTA_MIN_GAIN_PP | 5.0 | 高 | 防降级：增益不足不下发 |
| SF_OTA_FALSE_TRACK_TOLERANCE | 2 | 中 | 假航迹容忍上限 |
| SF_OTA_STATE | ota_state.json | 低 | 云端 OTA 状态持久化 |
| SF_JOURNAL_PATH | edge_journal.jsonl | 低 | 边缘断网日志 |

## 4. 失效模式

| 失效 | 行为 | 对策 |
|---|---|---|
| paho 回调内异常 | 静默吞掉（无日志） | 回调体 try/except + 关键写盘 mkdir 前置 |
| OTA 触发检查只在 detect 分支 | 纯 hard 消息永不触发 | 触发检查移到消息分发后（含 hard/ack 分支） |
| 断链窗口在途帧 | QoS1 在途丢失 | journal 落盘优先于发布，恢复 drain 补齐 |
| 寻优场景不可读 | retrain None | 批次保留重试，不误降级 |
| 版本回退攻击面 | 旧版本重放 | m-1 起版本化，ack 后才置 deployed 终态 |

## 5. 与契约关系

- hard/ota/ota_ack 三消息 schema 见 contracts-v1 §7（`tools/check_contracts.py` 覆盖）；
- ota.params 字段与 `params.json` 键一致（σ、min_blob_area）——字段变更必须先改契约文档。

## 6. 验收证据（2026-12-28）

## 6. 验收证据（2026-12-29 v1.5 重标定）

- e2e（`tests/test_e2e_m3.py`，1x 回放 m3c 场景 80s/三暗窗 4-7+10-14+70-78s/
  speed_scale 0.6 全程在场）：
  - OTA 闭环：hard=62、ota=1、ota_ack=1；暗窗 track 覆盖率
    early=33%（OTA 前）→ late=164%（OTA 后，σ 3.0→1.8）；
  - 时序：TRIGGER @~10s → retrain（stride=4 网格 5 评测，热缓存 ~15s/
    冷 ~32s，探针实测）→ OTA @~25-50s → 第三暗窗 70-78s 在新参数下
    完整回放（margin ≥20s）；
  - journal 零丢失：断链期 direct + buffered 合并后 frame_id 序列
    连续（断链边界 ≤2 帧 TCP in-flight 容差），drain 全量冲刷、幂等；
- 单测（`tests/test_m3_loop.py`）19 项：record_hard/should_retrain/retrain
  防降级/批次消费/场景异常保持/状态持久化/多传感器隔离；
- 全量 `pytest tests`：94 passed（92 单测 + 2 e2e）；ruff 零告警。
