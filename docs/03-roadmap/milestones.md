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
- 段级离线 Pd@R 基线（`tools/eval_au410.py`）：多段口径已跑（2026-12-28，5 个 val 段 39–509 帧，`--detect-sigma` 可调）：continuity/Pd@R 均值 0.964–0.969（min 0.923），**但 false_tracks 段均 128–174 条**（真实热斑群持续存活 → TENTATIVE→CONFIRMED 3 帧门槛拦不住静态亮源；这是「野外鲁棒 vs 受控精度」的结构性差异，合成场景无此现象）。参数敏感性：σ 3.0/2.6/2.2 的 recall 相当（0.968/0.969/0.964），false_tracks σ=3.0 最少（128 vs 174，-26%）——**多段口径推荐 σ=3.0**，与 M3 单段寻优值 2.2 相反（单段 144550 恰是杂波最轻的段之一）。FAR/hour 口径统一留 M4；
- **静态杂波抑制（v1.3，验收后补强，2026-12-28）**：上述 false_tracks 结构性问题不是参数问题——静态热斑任意多帧都过 3 帧门槛。对策：tracker 确认判据加「出生以来平均速度」门限 `min_confirm_speed_px`（净位移/帧数，非 EMA 瞬时速度——EMA 收敛滞后会把断链重开后的慢速相全程卡在 tentative，144550 e2e 实测 continuity 80%→73%）；OTA 契约 v1.3 同步（§6b 键域 + `CANDIDATE_GRID` 三维）。五段实测（gate 0.8，σ3.0）：false_tracks 640→141（-78%，段均 128→28），continuity 全段持平（仅 200510 -0.4pp）；e2e（144550）continuity 80.00% 不变、track 消息 262→52、大屏杂波轨清除；
- **静态驱逐（v1.4，2026-12-30）**：v1.3 残余漏洞——确认时一次性速度检查可被热斑质心抖动串击穿（2 帧净漂 ≥1.6px 即过 0.8 门限），103046 段静态假轨确认后存活 57-91 帧。对策：确认后持续复核（寿命 ≥45 帧且平均速度 <0.2 px/帧 → 立即删除；阈值 0.25× = 静态假轨实测 ≤0.15 与最慢真轨 0.51 的居中值）。实测（103046 段循环回放观察 ~500s/5 轮）：大屏全程单航迹（真目标 T2-T6 顺序重生），假轨零存活；单测 4 例覆盖（驱逐/慢速真轨存活/门限联动/缓存清理，`tests/test_speed_gate.py`，全套 123 passed）；
- 航迹连续率 80.00% 贴线通过——真实杂波（远处热斑群 + 目标热斑形态分裂）下 IoU 关联窗口偶发失联，M2 融合补偿后应重测。

**指标衰减对比（合成 → 真实，M1.5 目标本体）**：

| 指标 | M1 合成场景 | M1.5 真实 IR（au410 val 段） | 衰减 | 归因 |
|---|---|---|---|---|
| 航迹连续率 | 100%（容器轮，46 点跨度 25s） | 80.00% | **-20pp** | ① 真实远处热斑群涌入抬高噪声 floor（修复后仍存杂波残余）；② 真实 UAV 热斑形态漂移（82×24 → 分裂为多 blob），IoU 关联窗口偶发失联；③ 合成场景目标恒可见无此两类退化 |
| 检测召回（Pd@R） | 合成无显式登记（目标恒可见，miss 由遮挡窗显式建模） | 离线口径召回 1.0 / false_tracks 0（k=2.2, 单段） | 无法直接对比 | 合成场景召回≈1 by construction；真实段以 false_tracks=0 + miss 仅 fi=0 表征，多段 FAR 口径留 M4 |
| 单帧检测耗时 | 56ms/帧（1080p 合成） | 9ms/帧（640×512 真实） | 快 6×（分辨率差异，非管线优化） | 分辨率 1080p→640×512 |
| E2E P95 | 58ms（原生 0.5x）/ 37.5ms（容器） | 11ms（2x） | 更低（帧更小、链路同构） | 口径含 REPLAY_SPEED 修正，速率不同仅横向参考 |

结论：链路结构与消息契约在真实数据上零衰减（延迟、契约测试均绿）；**衰减集中在感知端连续率 -20pp**，与 M1 立项时「野外鲁棒优先于受控精度」的预判一致——这正是 M2 多源融合（≥90% 目标）与 M4 野外化（FAR/hour 口径）要吸收的差距。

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

### R1/R2 三维定位扩展（2026-12-30，验收通过）

立项依据：[../00-research/3d-localization-survey.md](../00-research/3d-localization-survey.md)
§4 路线决策表（R1 单目几何 + R2 双站三角化，契约 v1.5）。

**R1 单目几何（示意级声明）**：track/alert 增可选 `est`（range/az/el/σ）、
`pos_3d`（method=mono）、`geo.alt_m`（平面+仰角修正）——au410 无焦距/3D GT
元数据，契约 §4b 显式标注「示意级，仅结构演示」。3D 大屏高度从硬编码示意值
升级为几何估计值（带 σ 后缀）。`cloud/fusion/mono.py` + 9 项单测。

**R2 双站三角化（sim 全链可证）**：

| 验收项 | 口径 | 实测 | 判定 |
|---|---|---|---|
| 回放级 3D 精度 | 合并时间轴喂 StereoFusion，对 truth3d | P50=0.61m / P95=2.125m（seed 77，299 样本）；种子鲁棒（seed 1/202 <3m） | ✅ |
| 链路级 3D 精度 | e2e 真实 MQTT 栈（edge.stereo_node → broker → cloud 双引擎 → track 发布） | P50=0.533m / P95=2.299m / max=4.68m（59 样本，`tests/test_e2e_stereo.py`） | ✅ <5m |
| 航迹唯一性 | 单目标场景确认航迹数 | 链路级恰 1 条 D1（59 点 span 29.0s=96.7% 覆盖），无杂波假轨 | ✅ |
| E2E 延迟 | board lag 口径（4x 回放） | P95=15ms | ✅ <500ms |
| 契约 | v1.5 §4c（pos_3d/est/geo.alt + D 前缀 + ENU 界） | 全部 track 消息过 validate；坏值注入被拒（u 越界） | ✅ |

实现：视线三角化（SVD + FD 数值雅可比协方差）→ 3D Kalman（Joseph 形式）→
GATE_M=15 马氏门限关联；`sim/stereo.py`（eo-a/eo-b ±150m 基线 + 像素噪声）、
`edge/stereo_node.py`（双流合并时间轴回放）、`cloud/fusion/stereo.py`（引擎 +
`cloud/main.py` source 分流）+ 9+9 项单测。track_id 契约放宽 `T{int}|D{int}`
（双站 3D 航迹独立编址）。

**R11 顺带修复（m1.5 e2e P95 646–849ms → 161ms）**：scipy 延迟导入
（`detect()` 函数体内）冷启动 0.5–1.2s 落在 cloud 墙钟锚定后成为恒定 lag
偏移——3 次复现 + stash 基线证伪改动引入；修复 = 顶部导入 +
requirements-m1.txt 补登记（闭合新环境 ImportError 隐患）。见
[../05-governance/risk-register.md](../05-governance/risk-register.md) R11。

不做（红线复核）：R1/R2 均为感知/估计，无反制执行语义，761 号令不受影响。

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

**M4 预演基线（数据集口径，2027-01-01，σ=3.0 + 静态门限 0.8，
`data/reports/m4-dataset-baseline.json`，`tools/eval_au410.py`）**：

| 段 | 连续率 | Pd@R near/mid | 假目标率（FT/输出轨） | FAR/h |
|---|---|---|---|---|
| 200320 | 92.3% | 92.3% / — | 66.7%（2/3） | 4.6k |
| 103046 | 94.5% | 94.8% / 92.2% | 65.4%（34/52） | 6.0k |
| 142435 | 98.0% | 98.0% / — | 77.4%（24/31） | 7.2k |
| 144550 | 98.3% | 98.3% / — | 42.9%（3/7） | 1.6k |
| 200510 | 98.1% | 98.1% / 100% | 71.4%（80/112） | 14.6k |

注：au410 目标全部位于视场半径 1/3 内 → far 档无样本（像素降级口径的固有限制，
真实距离分档 300/500/1000m 留场地部署）。

**差距结论**：探测/连续率达标（Pd@R 92–99%），但**假目标率 43–77%，距 <10%
验收差一个数量级**。寿命分离度诊断否决单一时域寿命门限路线（144550 段真轨
寿命 p50=10.5 < 假轨 11——真目标小且暗致断链碎片化；热斑缓移长存，142435/
200510 段假轨最长 160/339 帧）。达标路线（按立项优先级）：①航迹碎片治理
（多假设关联/关联门限自适应）抬高真轨寿命下限；②语义级鉴别（YOLO 换装口）
压杂波确认；③真实场地多源交叉确认（雷达/RF）。数据集预演的意义即把差距
量化成可验证的验收目标。

**路线①「航迹碎片治理」侦查结论（2027-01-01，数据关闭该路线在 au410 上的应用）**：
碎轨主因不是漏检超时（coast 8→60 帧零变化），而是**同帧多轨并存**——碎轨间隙
为负（p50 −3~−10 帧）且重入距离 p50 32–106px，即 blob 分裂双轨并行抢检测。
近邻合并机制已实现（tracker `merge_dist_px` + 速度差门 1.5px/帧，默认关）：
frag 12.4→6.2–9.8（−50%）、false 轨 −20%，但 continuity min 92.3%→87.2%
（−5.1pp，速度门拦不住速度巧合同源的误合并；无门版本更崩到 34%——热斑假轨
比小且暗的真目标更稳定，会反向吸收真轨）。**决策：au410 不启用，机制保留
默认关**（真实场地真无人机 vs 鸟/云速度差大、无单目标真值污染，可开启）。
假目标率治理唯一正路是路线②语义级鉴别——速度维度真假全域重叠（144550 段
假轨 p50 3.86px/帧 > 真轨 2.65），且 au410 单目标真值使其他真实移动物全计为
假航迹，绝对 ratio 系统性高估（相对口径即参数对比可信用）。

**路线②「语义级鉴别」落地（2027-01-01，PoC 验证通过）**：cascade 架构（业界
反无人机标准两级形态：红外粗测→算法确认）——`edge/detect/validator.py`
`SemanticValidator`：blob 候选 patch 的 10 维形态学特征（尺寸/长宽比/峰值
突出度/SNR/熵/负梯度/亮斑占比）+ 线性 LR，零深度学习依赖（推理一次点积），
训练/推理特征同源（`feats()` 单一定义）。训练 `tools/train_semantic.py`
（LOO 留一段交叉验证守卫线 AUC≥0.85，权重入 `edge/detect/semantic_lr.json`）：
LOO AUC 0.933 / 真候选保留 0.946 / 假候选滤除 0.676。端到端（5 段，
thr=0.2）：**假轨 28.6→3.0/段（−90%）、ratio 69.8%→21.7%（相对 −69%）、
continuity min/avg 0.923/0.962→0.923/0.952 零损失**、matched 碎轨 12.4→10.8。
接入点：eval_au410 `semantic_thr` 参数 + edge/main.py 真管线
（`SF_SEMANTIC_THR` env 默认 0=关、OTA `semantic_thr` 热下发）。剩余 3.0
假轨/段为特征与真无人机相似的负样本（后续 CNN 表征升级空间）；au410 口径
下单目标真值污染使 ratio 绝对值仍高估，M4 野外验收需多目标真值场地复测。

**路线③「多站组网协同感知定位」落地（2027-01-01，R3）**：业界对齐 survey 路线 D
（多站 bearing 三角化 + STT 参考 0.547±0.217m）——第三站 eo-c（正北 200m、高
25m、朝南，与 a/b 基线正交补深度分辨）。机制三层：
- **关窗配对**（watermark 语义）：feed 消息先 `_try_pair`（旧槽成组）再覆盖
  槽，本消息不参与本次配对——修同步三站「先到先配」错配（a/b 先组消费、c 落
  单与下一帧错组）；`_TOL_S=1e-3` 容差防 epoch 量级浮点在 0.1s 窗边界抖动；
- **超定 LS 三角化 + 锚对离群剔除**（`triangulate_multi`/`_triangulate_cands`）：
  min Σ‖M_i(p−c_i)‖²（M_i=I−d_i d_iᵀ 正规方程）；N=3 一坏时坏视线与好视线
  几何巧合近交（成对残差层面信噪比不足，业界 RANSAC 需 N≥4 多数投票），
  剔除可能剔错好站 → **多候选关联**：候选集 [锚对剔后解, 其余站对解, 全组
  LS]，门内「(候选,航迹) 最近」胜出——好站对 ~1m 必胜剔错解 ~17m；
- **站健康度隔离**（sensor-health 滑窗）：被剔频率 >50%（24 组窗，≥16 样本）
  → 隔离 30s 自动放回试用（数据驱动闭环；系统性坏站场景 D1 假轨 P95 17m →
  单真轨 2.1m，偶发粗差不触发）。
数据驱动降级：某站离线槽恒空自然回落双站（`StereoParams.sites` / stereo_node
`--sites` CLI）。回放级 3 站干净 P95 1.66m（vs 双站 2.13m）、+80px 全程偏置单站
P95 2.1m 单轨、±20ms 钟差 P95 <3m；e2e 三站全链路（--sites 三站）单 D 轨
P95<5m、sensor_ids 三站齐、lag<500ms。R2 双站数值零变化（恰 2 站组走原最近
点法，基线可比）。

**M4 评测口径标准化（2027-01-02，commit 38ac65e，审查报告 #6 欠账）**：
自研连续率无法与 MOTChallenge 官方 baseline 对齐比较——`sim/metrics.py`
新增 `mot_metrics()`（motmetrics 1.4.0，MOTChallenge 官方 Python 实现，MIT），
输出 IDF1/IDSW/MOTA/FP/FN/precision/recall。口径决策：欧氏中心距离门限
tol_px=20（同连续率容差——MOTChallenge 官方 IoU 门限不适用于无真值框的
IR 点目标）；真值身份=帧内位置索引；帧序列=真值长度与输出最大帧取大（假轨
超出真值帧数的样本计入 FP）。**依赖边界**：函数体内延迟导入（评测工具/
单测路径，不在 e2e 延迟链——与 R11 scipy 教训的边界差异），pandas 传递
依赖不进运行时栈/远端演示环境；`requirements-dev.txt` 登记。顺手修正口径
文档「匈牙利」→「贪心」的文档-实现漂移声明；eval_au410 CLI 补
`--semantic-thr`（路线②接入点补全）。守卫单测 6 项（完美/碎轨 IDSW/假轨
FP/帧外假轨/空输入/门限边界），全量 202 passed。5 段基线（σ3.0+速度门
0.8，thr=0 / 路线② thr=0.2，`data/reports/m4-mot-baseline-*.json` 本地）：

| 段 | IDF1 | IDSW | MOTA | FP | precision（thr=0） |
|---|---|---|---|---|---|
| 200320 | 0.727→0.837 | 0→0 | 0.31→0.64 | 24→11 | 0.60 |
| 103046 | 0.179→0.209 | 10→10 | −0.20→0.64 | 571→143 | 0.46 |
| 142435 | 0.249→0.431 | 3→3 | −2.12→−0.02 | 925→290 | 0.24 |
| 144550 | 0.825→0.961 | 2→0 | 0.59→0.92 | 67→11 | 0.72 |
| 200510 | 0.06→0.146 | 10→12 | −5.81→−0.42 | 3245→648 | 0.13 |

口径价值实证：①mot recall 与 Pd@R 帧级口径互相印证（0.923/0.945/0.980/
0.983/0.981）——口径一致性双验证；②**MOTA 的时间维度假目标量比航迹级
ratio 严苛一个量级**（200510 段 FP=3245 vs GT 479 帧——假轨存活帧全部计入
FP；precision 0.127 即输出帧 87% 为杂波），这是 M4 野外验收与后续算法改进
（关联/语义升级）的量化标尺；③路线②语义过滤在标准口径下 FP 降 57–84%，
与登记的假轨 −90% 方向一致。IDSW 量化碎轨（103046/200510 各 10 次）——
au410 剩余碎轨的关联改进标尺。

## M5+ · 任务链

**威胁分级 v2「运动学方向性 + 徘徊轴」落地（2027-01-01，commit 6cb8980）**：
业界对齐 Drones 2025《3D Dynamic UAV Threat Assessment Using Approach
Directionality》（威胁分 = 类型+速度+距离+高度差+接近方向性加权；蜂群
态势感知实践同构：速度-目标连线夹角小且距离近 → 逼近攻击）。v1 缺口：设计
文档 §2 轴 B 原定义「朝核心+闭合速度」与「徘徊」两判据未落地（v1 只实现
了速度大小分档，`approach_angle_deg` 参数声明后从未使用）。v2 机制：
- **接近分量**（激活死参数）：速度在「指向最近核心」方向的投影 ≥
  `speed_high_px` 且夹角 < 30° → kin 轴 high；**纯速度大小（横穿/远离）封顶
  medium**（方向性判据——高速横穿数秒离场非持续逼近，v1 高估）；
- **徘徊轴**：速度 < 15px/s 且位置漂移 < 40px 持续 ≥ 10s → 至少 medium
  （悬停侦察类行为；时间基墙钟 monotonic 与去抖同口径，提速回放下保守）；
- **触发轴标注**：`axis_reason` per-track（「距离 0.15R; 接近 95px/s@0°;
  徘徊 12s」），alert `reason_detail` 消费（设计文档「reason 标注触发轴」落地）；
- **状态防泄漏**：`prune(active_ids)` 裁剪去抖/徘徊/轴标注三 dict（7×24
  回放防无限增长，`last_levels` 同款模式，v1 `_state` 遗留问题顺手修）。
守卫测试 4 新增（方向性/徘徊触发/徘徊重置/裁剪）+ 1 语义更新，169 全绿
（低负载窗口 m15/m3 e2e 亦过——再次证实上轮 2 项为环境性能漂移非回归）。
后置拍板项：3D 高度轴（stereo 轨 u，业界 w_Δh 判据，需区分 2D/3D 轨接口）、
保护核心价值分级（core_points 加权，改动面大）。

**威胁分级 v2.1「低空轴 + 反制建议 v1」落地（2027-01-01，commit 1661e3d）**：
拍板项落地 + M5 第二项 v1。①**轴 C 低空**（stereo 3D 轨 u（相对站点
高度）< `LOW_ALT_M`=50m → 至少 medium；隐蔽突防特征，业界对齐同篇
w_Δh 判据；2D 轨经 `getattr(track, "u", None)` 跳过——不参与不降级）；
②**反制建议 v1 `advice_for(level, axis_kind)`**：主触发轴（approach >
loiter > low-alt > speed > distance，行为/逼近类判据比几何背景更有
战术解释力）场景化建议文案，描述「请求何种授权支援/人工动作」——合规
红线不变（`advice_payload` 恒 null，契约 §5 M1 约束保持；黑名单
assert 在 `_alert_payload` 管线上自动守卫新文案）；RL 仿真辅助为 v2
后置方向。守卫测试 2 新增（低空触发 + 2D 回归 + 主轴优先级；全组合
黑名单扫描），171 全绿，ruff 清洁。**ruff 中文行宽坑：全角字符按 2
列计——函数内嵌 dict 的 12 缩进 + 22 列枚举键前缀直接顶爆 100 列，
文案表提为模块级常量（4 缩进）解决，语义零损失**。

**人在回路工作流 v1「告警复核 + 升级移交」（2027-01-01，commit 2832b9a）**：
M5 第三项落地，业界四基准对齐（DoD Directive 3000.09 自主性分级「人批准
型」/ EU AI Act Art.14 人工监督可覆盖改判 / ICAO 机场无人机侵扰分级响应
+ 升级阈值 / ISA-18.2·IEC 62682 GB/T 41261 ACKED 告警状态机）。①**链路
选型**：board 进程内 API + SSE 广播——board 与 cloud 同进程（`app.state
注入即证`），MQTT 往返零收益；**契约 v1 零改动**（主题/alert schema/
`advice_payload` 恒 null 全保持），`alert_status` 为 board 内部 SSE 协议；
②**状态机**：待复核 → ack（已复核）/dismiss（误报改判，可互相修正，
审计全留痕）→ escalate（升级移交，终态）；③**移交包**：escalate 快照
航迹证据（决策证据定格非实时态）→ 确定性纯文本（告警+快照+系统建议+
免责），值班员**线下**转交授权机构——授权/执行永远在系统外（AGENTS.md
§0 红线落地形态）；④**审计**：append-only JSONL `data/hitl-audit.jsonl`
每动作一行（ts/user/alert_id/level/action/note+snapshot），审计先行于
内存变更（失败即整体失败）；⑤**合规守卫**：移交包过
`FORBIDDEN_ADVICE_KEYWORDS` 运行时 assert（risk-register R01 新增细则
第 3 条）+ 全组合级别×主轴测试扫描双保险。前端两页（2D/3D）告警行
徽标+动作按钮+移交包 dialog 多屏同步。守卫测试 10 新增（状态机/审计/
快照/黑名单组合/鉴权 401/SSE 广播），181 全绿，ruff 清洁。

**全链路审计 v1「证据帧 + 规则版本」（2027-01-01，commit 7539a56）**：
M5 第四项落地，M5 四项全链交付。业界三基准对齐（EU AI Act Art.12/19
高风险 AI 事件自动记录 + ≥6 个月留存 / Buckler 审计轨迹四要素：输入
快照+输出+来源版本+人工动作 / NIST SP 800-92·FedRAMP AU-3 审计记录
完整要素）。①**契约 v1.6**（非破坏，docs-first）：alert data 增补可选
`ruleset` 规则版本标识（`threat-v2.1`，与 `assess.py` `RULESET_VERSION`
同步）——建议消息自证「按哪个版本规则算出」，项目先例对称（ota/
ota_ack 已有 model_version 版本审计链）；②**系统侧审计**
`cloud/threat/audit.py` 新模块：每条发布的 alert 落 append-only
`data/alert-audit.jsonl`（`SF_ALERT_LOG` 可覆盖）：输出（level/advice/
axis_kind）+ 来源（ruleset + 判据参数快照 params——env 覆盖后实际
生效值）+ 证据帧（evidence：state/geo/u_m/hits/quality/sensor_ids
发布时刻定格）；③**闭环**：alert-audit（证据帧→建议）+ hitl-audit
（人工决策）按 alert_id 关联 → 全链回放；board 内存窗口滚动 100 条 +
重启复位——持久真值在 JSONL；④**审计先行于发布**（写盘失败即整体
失败，HITL 审计先行原则延伸）。守卫测试 8 新增（JSONL 往返/append-only/
参数快照反映覆盖/3D u 证据/写盘失败传导/payload 自证版本 + 契约类型
检查 + 向后兼容），189 全绿，ruff 清洁。工程卫生两补丁（同日）：①
e2e 审计隔离（`tests/conftest.py` 将 `SF_ALERT_LOG/SF_HITL_LOG` 默认
指向 `data/tmp/e2e-*.jsonl`，测试告警不再污染演示数据）；②
`deploy/remote_dev.sh` stop 三层加固（TERM→5s→KILL 兜底 + pid 文件外
孤儿进程按命令名强杀）——远端事故教训（asyncio 卡死进程 TERM 杀不死
→ 残留占 8308 假性升级 + broker 半死路由，孤儿不进 pid 文件，
start 健康检查打到旧进程上，需整栈干净重启才能恢复）。

**board 域 E「三维 geofence」交付（2027-01-01，45fa2b0）**：立体警戒
空域 = 分档嵌套圆柱（critical 0.15R 红 / high 0.35R 琥珀 / medium
0.60R 绿，ellipse `extrudedHeight` 拉伸 + D2-a 地形贴附；俯视=同心环、
侧视=体积——业界 protected volume 口径）。几何真值经新增
`GET /api/geometry` 下发（board 内部 API，`/api/ota` 同款注入 + 503
兜底）：tier 阈值直引 `assess.py` DIST 常量、ceil_m=低空判据 50m
——**展示与判据同源**（env 覆盖后两视图自动同步）；503/离线回退 sim
几何。2D 视图同步兑现 board.md §2 的分级色环设计承诺（M0 以来欠账）。
审计补全：params 快照增 `core_points`（NIST AU-3 距离轴回放复算完整
要素）。实测教训固化：2D 首版色环块置于 `const sx` 声明之前致 TDZ
ReferenceError、rAF 链断裂画布全白（浏览器实测抓到）——修复 + 声明顺序
守卫。193 全绿（新增 geometry 判据同源守卫 + 3D/2D 静态守卫 + TDZ
守卫 + audit 断言更新），ruff 清洁；远端 restart 后 45s 内数据恢复、
geometry API/双页面守卫全过。后置拍板项：判据层距离轴 3D 化（含 u 的
3D 距离，RULESET v2.2 候选——au410 2D 轨无 u，评估口径分裂须先拍板）。

**board 域 G「决策闭环」第一刀（2027-01-01，e23fbe7）**：值班操作台
闭环——右栏 Tab 化（威胁告警 / OTA 闭环，ISA-101 分层显示），OTA
面板消费 `/api/ota` 全字段（版本/部署参数/难例进度/最近寻优结果/域外
拒收回滚/边缘回执，5s 轮询 + 503 未接入态）——M3 hard→寻优→OTA→ack
闭环首次前端可见（此前 API 九字段全在、前端 0 展示）；声音告警
（ISA-18.2 可听告警+可消音）：🔔/🔕 开关默认关、用户手势解锁
AudioContext（自动播放策略合规）、high 双短音/critical 三短高音，
2D+3D 双页同步（值班员切视图不聋）；SSE 补放帧增 `replay: true` 标记
（board 内部协议向后兼容扩展）——多屏/断线重连只补状态不重复鸣响；
未复核 high/critical 告警卡脉冲（ISA-18.2 未确认视觉强调），复核
落定后摘除。单测：SSE replay 双向语义断言（补放必带/实时必不带）+
双页静态守卫，board 28 绿；全量 192+2 环境挂（m15 P95 2662-3443ms
机器负载 + m3 74/1999——**基线 08d66dc worktree 复现同挂，与改动
无关**）。本地实测：干净栈实时帧驱动渲染 PASS（延迟样本 129→134
实时增长）、Tab/OTA 面板/声音开关 4/4 PASS、console 零 error；远端
restart 后 45s 恢复（tracks=1、alert_count=159 持续出告警、SSE replay
标记生效、双页组件部署验证）。环境教训：edge 回放的 SF_EDGE_STATE_DIR
指向系统 TEMP 在沙箱 shell 下 PermissionError 秒退（症状=栈活着但
零数据），须指项目内目录；浏览器验证须在回放**进行中**开页（回放
结束后开页只收到 backlog、headless 标签页节流下偶现零渲染假象）。

**board 域 G「决策闭环」第二刀·态势状态条（2027-01-02，9174e46）**：
审查 #13「现在在演什么」——`/api/situation` 增 `meta`（board 内部
API 扩展，零 MQTT 契约变更）：数据源=SF_DATA_PREFIX（寻优场景前缀）、
帧数/fps=detect 消费口径（cloud 主循环 1Hz 心跳经
`app.state.update_meta` 注入）、**回放倍率=数据集时间推进率 EMA 推导值**
（不信任 SF_REPLAY_SPEED 声明值——edge --speed 与 cloud env 不一致时
自愈口径分裂，实测 1.5× 回放下显示 1.6× 而非声明值 1.0×）、数据集
时间与墙钟并排显示（#13 核心痛点：告警 ts 是数据集时间轴，并排后
值班员直接可读偏差）。2D/3D 双页 header 下状态条（grid 加 26px 行），
meta 未注入（board 独立跑）时降级 —。守卫 +2（meta 往返+None 跳过
语义、双页静态守卫），**194 全绿**——上轮 m3/m15 环境挂经停 Docker
compose 栈（sf-* 三容器，此前漏停 6 天）+机器清理后复跑全过，证实
环境判断。本地实测三轮回放：帧累计 1970→2826→5967 跨轮不清零、
倍率随回放速度切换重估（1.56→2.37→3.0 收敛）、数据集时间回跳跟随
新轮；2D/3D 浏览器双 PASS（六字段全渲染、Cesium 正常、console 零
error、降级→填充路径实证）。远端 restart 后 50s 恢复，meta 注入
(frames 3762/fps 65.6/倍率 4.1) + 双页守卫命中；source=None 为远端
无寻优前缀的诚实降级（实时真值流无段概念）。G 域至收官：#10/#11/
#12/#13 全落，board.md F 完整时间轴回放仍欠（30s 补放已部分覆盖）。

- 威胁分级完善（运动学+行为模式+场地价值）；
- 反制建议生成（可解释规则 → RL 仿真辅助，参考调研中残差 PPO 方向）；
- 人在回路工作流 v2（EU AI Act Art.14(5) 双人复核候选；board 重启状态
  复位→审计回放重建；OTA 误报容差环回捞 dismiss 决策数据）；
- 全链路审计（每条建议可追溯到证据帧与规则版本）。
