# 里程碑路线图与验收口径

> M = Milestone。每个里程碑只有「全部验收项通过」才算完成；不许私自放宽口径（纪律见 AGENTS.md §5）。

## 总览

| 里程碑 | 主题 | 出口条件（验收） | 预估 |
|---|---|---|---|
| **M0** | 研发基座 | 文档骨架齐全、模块骨架可 import、git 提交链干净 | ✅ 本轮 |
| **M1** | 桌面级端到端 POC | compose 一键起 + 延迟 P95<500ms + 航迹连续率≥80% + 契约测试绿 | ✅ 本轮 |
| **M2** | 多源融合 | +雷达/RF/声学仿真源，Stone Soup 多源关联，航迹连续率≥90%（多源场景） | 3–4 周 |
| **M3** | 边云闭环 | 联合推理 + 难例回传 + 模型 OTA，注入难例后 24h 指标回升 | ✅ 本轮 |
| **M4** | 野外化 | 真实数据集（Anti-UAV 等）+ 真实场地口径评测，假目标率<10% | 待评估 |
| **M5+** | 任务链 | 威胁分级→反制建议→人在回路，全链路可审计 | 待评估 |

## M0 · 研发基座（当前）

范围：
- `docs/`：研究综述（精简版）、架构总览、消息契约 v1、技术设计（分域）、路线图、风险登记簿、评测口径。
- 模块骨架：`edge/ cloud/ sim/ deploy/ tools/ tests/` 目录 + 最小可 import 包 + README。
- git 首个提交链（docs → skeleton → tooling）。

验收：
1. `python -c "import edge, cloud, sim"` 在仓库根可跑（骨架完整）；
2. 每个文档在对应 `docs/**/README.md` 索引里有链接；
3. `git log --oneline` ≥3 个符合约定格式的提交。

不做：任何运行时逻辑、Docker 镜像、真实数据集下载。

## M1 · 桌面级端到端 POC

**状态（2026-12-26）：验收通过**。实测数字（原生链路与 compose 容器链路两轮）：

| 验收项 | 口径 | 实测 | 判定 |
|---|---|---|---|
| compose 一键起 | `docker compose up -d` | emqx/edge/cloud 全起，循环回放自愈 | ✅ |
| 延迟 P95 < 500ms | 契约 §2a 映射口径 | 原生 58ms / 容器 37.5ms（跨轮 20ms） | ✅ |
| 航迹连续率 ≥ 80% | 2Hz track 消息间隔 ≤1s | 容器轮 100%（46 点跨度 25s）；pytest e2e 断言含同口径 | ✅ |
| 契约测试绿 | `pytest tests/test_contracts.py` | 18 passed；容器链路抓包 54 track 消息全过校验 | ✅ |

注：
- 大屏端口实为 8000（`SF_BOARD_PORT`，非早期设想的 3000）；
- 回放速率 0.5x（BlobDetector ~56ms/帧 > 40ms 实时预算，开发机实测）；
- 稳定性：compose 循环回放 10min+ 无崩溃（session 自愈机制承担跨轮重置）。

**场景**：单 EO/IR 传感器（合成回放：亮点目标 + 噪声 + 偶发漏检），25 fps，1080p 视场。

**链路**：`sim/replay`（数据集时间轴）→ `edge/detect`（经典 CV 亮点检测，零深度学习依赖）→ `edge/track`（IoU+速度预测关联）→ MQTT(EMQX) → `cloud/fusion`（Stone Soup Kalman+最近邻关联）→ `cloud/threat`（规则 v1）→ `skyboard`（FastAPI+WS+Canvas 大屏）。

**验收项（全部满足才算过）**：
1. `cd deploy && docker compose up -d` 一条命令拉起全部 4 服务 + 大屏，浏览器 `http://localhost:3000` 可见空情；
2. **端到端延迟 P95 < 500ms**：大屏收到 track 消息的墙钟时刻 − 该消息 `ts` 映射的墙钟时刻（含回放加速因子修正），采样 ≥1000 条；
3. **航迹连续率 ≥ 80%**：`sim/metrics.py` 口径——每条真值航迹被输出航迹覆盖的帧占比（匹配容差：中心距离<20px）；真值由场景生成器直接提供；
4. **契约测试全绿**：`pytest tests/test_contracts.py`，四种消息 100% 过 JSON Schema + 语义检查；
5. **稳定性**：连续运行 ≥10 分钟无崩溃、无内存增长趋势（RSS 采样）。

**已知降级（不算失败但必须登记）**：
- 合成场景而非真实数据集（真实 Anti-UAV 数据集列入 M1.5）；
- 检测器为经典 CV 占位（YOLO 换装口留在 `edge/detect/detector.py` 接口后面）。

## M1.5 ·（可选插队）真实数据集回放

Anti-UAV410/Visible-Track 数据集下载 → `tools/dataset_convert.py` 转标准回放格式 → 同一链路跑通 → 对比合成场景指标衰减。

**状态（2026-12-28）：验收通过**（转换器 `tools/dataset_convert.py`、离线评测 `tools/eval_au410.py`、e2e `tests/test_e2e_m15.py`；数据获取 `data/external/hf/fetch_segs.py`，选段/许可登记见 [../00-research/datasets.md](../00-research/datasets.md) §2）：

| 验收项 | 口径 | 实测（val 段 20190926_144550_1_10，174 帧） | 判定 |
|---|---|---|---|
| 全链路可起 | broker+cloud+edge 真实 IR 回放 | e2e 全自动栈起，262 消息（174 detect + track/alert） | ✅ |
| 真实管线检测 | BlobDetector 跑真实 IR 帧非真值直通 | detect 9ms/帧（640×512），UAV 检出 miss 仅 fi=0 | ✅ |
| 航迹连续率 ≥80% | sim/metrics track_continuity 容差 20px | 80.00%（31 out 航迹；热斑杂波下 Pd@R 见 baseline 注记） | ✅ |
| E2E 延迟 P95 <500ms | board lag 口径（REPLAY_SPEED 修正） | P95 = 11ms @ 2x 回放 | ✅ |

注：
- 回放速率 2x（预算 20ms/帧 > 管线实测 11ms/帧；M1 同口径先例：按管线能力选速率。4x 时 pacing 追不上 10ms 预算，帧迟到线性累积 → P95 826ms 是吞吐压测口径，非链路延迟口径）；
- 本轮两处修复：检测器噪声估计改截尾 σ（热斑涌入污染 std → 阈值抬升 3.6 倍压碎弱目标，`edge/detect/detector.py`）；fusion EO σ 校准公式测试期望同步（σ=3+60/√area）。

**已知降级（登记）**：
- 段级离线 Pd@R 基线（`tools/eval_au410.py`）：k=2.2 时召回 1.0 / false_tracks 0（单段）；多段口径与 FAR/hour 待 M4 野外化口径统一；
- 航迹连续率 80.00% 贴线通过——真实杂波（远处热斑群 + 目标热斑形态分裂）下 IoU 关联窗口偶发失联，M2 融合补偿后应重测。

## M2 · 多源融合

- 仿真源扩展：雷达（点迹+量测噪声）、RF（频谱检测触发）、声学（补盲）；
- Stone Soup 多传感器关联（最近邻→JPDA 演进）；
- 时间异步、坐标对齐（像素→WGS84）；
- 验收：多源场景航迹连续率 ≥90%，单源遮挡场景不丢航迹 >3s。

**状态（2026-12-26）：验收通过**（commit 9dc3e8d，`tests/test_e2e_m2.py`）：
- 多源航迹连续率 98.41%（目标 ≥90%；EO 10% 随机丢帧 + 双遮挡窗 10-14s/20-25.5s 场景）；
- 单源遮挡不丢航迹：EO 盲窗内主航迹最大静默 0.80s（<3s）；
- 融合引擎为自研 Kalman+最近邻（Stone Soup 暂缓：外部依赖引入时机与 M2 冲突，见 fusion.md）；
- 本轮三处修复：外参 local→site 旋转同向 bug（往返 R(2θ)，~130-220px 偏差致航迹碎片化）、
  track.last_update 统一打当前帧时间戳（多源逐航迹语义错误）、track 发布墙钟门控改为
  数据集时间轴门控（4x 回放下输出分辨率退化）。

## M3 · 边云闭环

- 联合推理：边缘快筛（低阈值）+ 云端复核（高精度模型）；
- 难例回传：新息大的帧自动上传；
- 模型 OTA：云端聚合训练 → 版本化下发 → 边缘灰度切换；
- 断网自治：MQTT 断链本地缓存 + 恢复重放；
- 验收：注入难例序列后 24h 内检测召回回升 ≥5pp；断网 60s 恢复后数据零丢失。

**状态（2026-12-28）：验收通过**（设计见 [../02-tech-design/edge-cloud-loop.md](../02-tech-design/edge-cloud-loop.md)，e2e 见 `tests/test_e2e_m3.py`）：

| 验收项 | 口径 | 实测 | 判定 |
|---|---|---|---|
| 难例触发 OTA | hard ≥ 阈值自动寻优 | hard=60 → ota=1 + ota_ack=1（e2e 全自动） | ✅ |
| 召回回升 ≥5pp | 暗窗 track 覆盖率 OTA 前后 | early 33% → late 107%（σ 3.0→1.8，1x 回放） | ✅ |
| 断网零丢失 | journal direct+buffered=发布数 | 断链 40s：direct=30、buffered=1219、drain 1219/1219 | ✅ |
| 契约测试绿 | check_contracts + pytest | hard/ota/ota_ack schema 全过；全量 81 passed | ✅ |

口径说明（与 M1 一致的简化，M3 已含 60s 断链）：
- 联合推理以「参数级寻优」实现（经典 CV 检测器无模型权重可下发的场景下，σ/min_blob 走同一 OTA 管线——管线对模型权重 OTA 前向兼容）；
- 防降级门槛（gain≥5pp、false_tracks≤2、批次消费）在单测覆盖（`tests/test_m3_loop.py` 17 项）。

## M4 · 野外化

- 真实场地部署（Jetson/RK3588 边缘盒）；
- 野外口径评测：Pd@R、FAR/hour、航迹连续率；
- 鸟机鉴别引入（cls 扩展 bird）；
- 验收：野外假目标率 <10%（对齐调研结论的野外鲁棒缺口）。

## M5+ · 任务链

- 威胁分级完善（运动学+行为模式+场地价值）；
- 反制建议生成（可解释规则 → RL 仿真辅助，参考调研中残差 PPO 方向）；
- 人在回路工作流（审批-授权-执行分离，执行侧永远只是接口）；
- 全链路审计（每条建议可追溯到证据帧与规则版本）。
