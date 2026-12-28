# 云巢 · Stone Soup 融合

订阅 `sf/{site}/edge/+/detect`，把边缘检测帧喂进 Stone Soup 融合器，
输出融合航迹发布到 `sf/{site}/cloud/track`（契约 §4）。

## 设计

- 单传感器场景（M1）：融合器退化为单源 Kalman 平滑 + 航迹管理
  （新生/确认/消亡），多传感器关联（JPDA/GNN）是 M2 议题。
- 滤波模型：恒速（CV）模型 + 线性高斯量测（bbox 中心）。
- 时间：消息 `ts`（数据集时间轴）驱动滤波器预测步，而非墙钟。
- 航迹 ID：`T{int}` 单调递增，与边缘 track_id 独立。

## 使用

```python
from cloud.fusion import FusionEngine

eng = FusionEngine(site="testbed")
eng.on_detect(msg)      # detect 消息（契约 §3）
eng.publish_tracks(bus) # 聚合发布（2Hz 节拍由调用方驱动）
```

## 大屏演示（一键）

```powershell
powershell -ExecutionPolicy Bypass -File tools\demo_board.ps1
# 停止: powershell -ExecutionPolicy Bypass -File tools\demo_board_stop.ps1
```

起 broker + cloud + 大屏 + edge 循环回放（真实 au410 IR 段）并自动打开浏览器
`http://127.0.0.1:8300/`。`SF_AUTH=off` 演示旁路登录；compose/生产栈默认 on。

## 注意

- OOSM（乱序后到）：直接丢弃 stale 消息，融合器以预测推演
  （契约 §2）。
- 回放会话自愈：detect 时间戳大幅回跳（>5s，compose 下 edge 回放完
  自动重启所致）→ 视为新会话，重置 lag 映射 epoch、融合器时间基准
  与大屏 lag 样本（`cloud/main.py` `SESSION_RESET_S`）。
- 本模块不感知反制（761 号令红线）。
