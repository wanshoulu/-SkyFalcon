# 消息契约 v1（MQTT Payload Schemas）

> M1 唯一真理源。变更流程：本文档先行 → 代码跟进 → `tools/check_contracts.py` 契约测试补齐。
> 所有时间戳一律 **UTC ISO-8601** 字符串（如 `2026-12-26T01:29:41.000Z`）。所有 ID 字符串化。坐标单位：像素（M1，图像坐标系）；M2 引入地理坐标（WGS84）。

## 1. 主题清单

| 主题 | 方向 | QoS | 频率 | 说明 |
|---|---|---|---|---|
| `sf/{site}/edge/{sensor_id}/detect` | 边→云 | 1 | 每帧 | 传感器级检测+跟踪帧 |
| `sf/{site}/cloud/track` | 云→屏 | 1 | 2 Hz 聚合 | 融合航迹点 |
| `sf/{site}/cloud/alert` | 云→屏 | 1 | 事件驱动 | 威胁告警 |
| `sf/{site}/cloud/heartbeat` | 云→屏 | 0 | 1 Hz | 云端心跳 |

`{site}` = 站点代号（M1 固定 `testbed`）；`{sensor_id}` = 传感器实例号（M1 固定 `eo-ir-01`）。

## 2. Envelope（所有消息外层）

```json
{
  "schema": "sf.v1",
  "type": "detect | track | alert | heartbeat",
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

- `track_id`：云端融合航迹 ID，格式 `T{int}`。
- `state`：融合滤波器状态（像素坐标系，M1）。
- `covariance_diag`：状态协方差对角线，4 元数组。
- `quality`：航迹质量 0–1（基于更新次数/新息范数启发式）。
- 浮点序列化：state/cov 值四舍五入到 3 位小数（体积与可读性平衡）。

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
    "advice_payload": null
  }
}
```

- `level`：威胁四级（low/medium/high/critical），规则 v1 基于运动学+场地（详见 `docs/02-tech-design/threat-assessment.md`）。
- `advice`：建议文本，**永不包含执行指令**（无干扰频率、无打击坐标下发）；`advice_payload` M1 恒 null，预留给授权机构的结构化建议（合规隔离点）。

## 6. heartbeat 消息（云→屏）

```json
{ "schema": "sf.v1", "type": "heartbeat", "site": "testbed", "source": "fusion-01", "ts": "...", "seq": 4321, "data": { "lag_ms": 12, "fps": 25 } }
```

## 7. 契约测试

`tools/check_contracts.py`：对四种消息各造样例 → JSON Schema 校验 + 字段语义检查（ts 格式、seq 单调、bbox 合法、level 枚举、advice 无执行指令关键词）。校验器本身被 `tests/test_contracts.py` 覆盖。

## 8. 演进

- v1.x：字段新增（非破坏）。
- v2：破坏性变更（坐标系切 WGS84、cls 扩展）。
