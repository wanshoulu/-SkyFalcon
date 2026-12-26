# 隼脑 edge

边缘管线：回放源 → 检测 → 跟踪 → MQTT 发布。

| 子模块 | 职责 | 设计文档 |
|---|---|---|
| `source/` | 数据集/场景帧回放（数据集时间轴） | edge-pipeline.md §2.1 |
| `detect/` | 亮点检测（经典 CV 占位，YOLO 换装口） | edge-pipeline.md §2.2 |
| `track/` | IoU+速度预测关联（ByteTrack 精神自实现） | edge-pipeline.md §2.3 |
| `publish/` | MQTT 发布（QoS1、seq 单调、断网缓存口） | edge-pipeline.md §2.4 |

M0：包骨架可 import，无第三方依赖。M1：接入 paho-mqtt 并由 `main.py` 串管线。
