# TDD：多源仿真（雷达 / 声学 / RF / 遮挡）

> v0.1（M2）。范围：`sim/msim.py`（纯传感器模型）+ `edge/msim_node.py`（发布节点）。
> 契约依据：contracts-v1 §3a（meas_type / frame / meas_cov / triggers）。

## 1. 目标

为 M2 多源融合提供可复现（seed 固定）、参数化的非光电传感器流：
雷达点迹、声学粗定位、RF 频谱触发，以及 EO 遮挡的物理模型。

## 2. 传感器模型

| 参数 | radar-01 | acoustic-01 | rf-01 |
|---|---|---|---|
| 频率 | 5 Hz | 5 Hz | 1 Hz（事件） |
| 量测 | 真值 + N(0, σ²)，σ=8px | 真值 + N(0, σ²)，σ=45px | 无位置 |
| meas_cov | [64, 64] | [2025, 2025] | — |
| Pd | 0.90 | 0.80 | 目标在场即触发（P=0.95） |
| 杂波 | 0.5 plots/s 泊松（随机位置） | 无 | 无 |
| 时间戳 | 量测时刻 | 量测时刻 **− 200ms**（阵列时延） | 事件时刻 |
| 坐标系 | local（外参见 fusion.md §9） | local | — |
| bbox 足迹 | 2σ 方框（8×8） | 2σ 方框（90×90） | — |
| conf | 0.80–0.95（SNR 均匀） | 0.60–0.80 | — |
| track_id | R{n}（点迹序号，无关联承诺） | A{n} | — |
| tracker_status | raw | raw | — |

RF trigger 字段：`freq_mhz` ∈ 2402–2483（ism-2g4）均匀、`power_dbm` ∈ 15–25、
`band` = "ism-2g4"。

## 3. EO 遮挡模型（物理级）

- `ScenarioParams.occlusions: tuple[(t0, t1), ...]`——时间窗语义。
- 渲染层（`sim/render.py`）：窗内**不绘制目标亮斑**（云遮挡视线，EO 传感器无信号），
  真值旁路**保留物理位置**（目标仍在飞，雷达/声学不受影响）。
- 与 EXTREME 档 blink 的区别：blink = 目标离开/消失（真值也断）；occlusion = 视线被遮
  （真值连续，仅 EO 盲）。两者独立复用。
- M2 预设：`M2_MULTI = ScenarioParams(duration_s=30, occlusions=[(10, 14), (20, 25.5)])`，
  遮挡窗 4s / 5.5s（均 >3s 验收口径）。

## 4. 发布节点（edge/msim_node.py）

- 输入：prerender 产物前缀（读 `{stem}_truth.npy` + `{stem}_meta.json`，meta 记录
  occlusions 窗口——单一真理源，节点不自持参数）。
- 节拍：数据集时间轴 × REPLAY_SPEED 绝对对齐（与 edge/main 同口径）。
- 时间同步（多进程场景）：可选订阅 `sf/{site}/edge/+/detect` 学习 EO 首帧的
  (ts, wall) 锚点，再以同斜率排程自身流（`--sync-eo`，compose 用；单体测试直排）。
- 输出：三条 detect 流（radar/acoustic 本地系 + meas_cov；rf 带 triggers、detections 空）。

## 5. 失效模式

| 失效 | 行为 | 对策 |
|---|---|---|
| 雷达杂波串成假航迹 | 假威胁 | confirm_hits=3 + 5Hz 杂波不共门 → 假航迹起不来（§3.3） |
| 声学滞后时戳被判 OOSM | 补盲失效 | 逐传感器 OOSM（fusion.md §8.1） |
| 外参不一致（sim/cloud 两处） | 关联错位 | 同一公式互逆 + 契约测试断言往返恒等 |

## 6. 与契约关系

detect §3a：point 源的 `meas_type`/`frame`/`meas_cov`/`tracker_status=raw`；
rf 源的 `triggers`（detections 空）。truth 旁路不进消息（评测专用）。
