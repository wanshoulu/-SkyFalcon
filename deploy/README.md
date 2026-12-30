# deploy 部署

M1 目标：`docker compose up -d` 一键拉起全链路。

| 服务 | 镜像 | 端口 | 职责 |
|---|---|---|---|
| emqx | emqx/emqx:5.8 | 1883 / 18083 | MQTT 5.0 broker（dashboard 18083） |
| edge-node | 本地构建 | — | 隼脑管线（回放→检测→跟踪→发布） |
| cloud-fusion | 本地构建 | 8000 | 云巢（融合→威胁→大屏 API/页面一体） |

## 用法

```bash
cd deploy && docker compose up -d --build
```

- 回放为循环模式：`sf-edge` 回放完成后按 restart 策略自动重启（约
  2 分钟一轮）；`sf-cloud` 检测时间回跳自动重置回放会话，无需人工干预。
- 首次启动 edge 容器自动 prerender easy 场景（约 1-2 分钟，写容器内 `data/`）。
- 大屏：http://localhost:8000 （API：`/api/situation`、`/api/stream`）。
    MQTT 桥：`SF_BROKER_HOST=emqx`（compose 内网 DNS）。EMQX 控制台：http://localhost:18083（admin/public）。
- 回放速率：两服务 `SF_REPLAY_SPEED=0.5`（开发机 BlobDetector ~56ms/帧 > 40ms 实时预算，0.5x 稳态；两边必须同值，否则 lag 口径失真）。

依赖锁定见 `requirements-m1.txt`（paho-mqtt/fastapi/uvicorn/numpy/scipy，全部 MIT/BSD/EPL 类宽松许可）。
mosquitto fallback 以 compose profile 隔离（ADR-001 / risk R05），M1 未启用。

## M3：边云闭环相关

- `sf-edge` 容器挂 `sf-edge-data` 卷（`SF_EDGE_STATE_DIR=/app/data`）：
  断网 journal（`journal.jsonl`）与 OTA 参数（`params.json`）持久化于此，
  容器重启不丢断网缓冲（零丢失口径的前提）。
- `sf-cloud` 容器挂 `sf-cloud-data` 卷，OTA 状态 `SF_OTA_STATE=/app/data/ota_state.json`
  持久化；`SF_OTA_HARD_MIN=3` 控制难例触发寻优门槛。
- 云端 OTA 寻优需要 `SF_DATA_PREFIX` 指向可读场景（`_meta.json`/`_c*.npy`/`_truth.npy`）。
  POC 演示：`docker cp data/scenario_m3_c0.npy ...` 或在容器内预渲染后设置；
  未设置时 OTA 寻优禁用（detect 链路不受影响）——生产口径由 M4 野外数据接入。
- 演示 OTA 全闭环（本机 pytest 口径）：`pytest tests/test_e2e_m3.py -q`。
