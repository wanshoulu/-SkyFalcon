# 仿真相 sim

| 模块 | 职责 |
|---|---|
| `scenario.py` | 合成场景生成（可复现 seed；难度参数见 evaluation-baseline §2） |
| `metrics.py` | 指标计算唯一入口：航迹连续率（匈牙利匹配、20px 容差）、延迟 P95、丢包率 |

难度分档：easy（默认）/ hard / extreme。M1 验收跑 easy；hard/extreme 只记录（为 M4 建基线）。
真值旁路：场景生成器直接给出每帧真值目标位置（不进 MQTT，只给 metrics 用）。
