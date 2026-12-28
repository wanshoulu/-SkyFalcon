# 数据集登记表

> **登记范围**：SkyFalcon 评估或计划使用的全部公开数据集。字段来源 = 立项调研报告（完整版在仓库外，精简版见 [anti-uav-research-report.md](anti-uav-research-report.md)）。**报告未给出的字段一律写「未标注」，不得编造**（`AGENTS.md` §4）。

## 0. 数据纪律

1. **数据文件不进仓库**：所有数据集只存放在 `.gitignore` 覆盖的 `data/` 目录（约定 `data/external/<dataset-name>/`），仓库不提交任何视频帧、RF 记录或音频（`AGENTS.md` §6）。
2. **来源许可必须在此登记**：引入任何数据集前，先在本表登记下载 URL 与许可证；「未标注」= 调研报告未给出，**引入前必须补查许可证原文，查不到就不引入**。
3. **限制获取项**：需注册/邮件申请的数据集（IEEE DataPort、雷达学报微信注册等）逐项记录获取摩擦，提前发起申请，避免阻塞关键路径。
4. **许可红线**：代码侧禁 AGPL/GPL 传染（`AGENTS.md` §4）；数据侧同样逐项记录许可谱系，CC0/CC-BY 类可放心用于研究与内部评测。
5. **用途标签**：M1 = 真实数据集回放（对齐 `docs/03-roadmap/milestones.md` 的 M1.5）；M2 = 多源融合（雷达/RF/声学仿真源的真实数据校准）；M3 = 难例回传与鸟机鉴别。M4 野外化在前三者基础上复用。

## 1. 登记总览

| # | 数据集 | 模态 | 许可证 | 计划用途 |
|---|---|---|---|---|
| 1 | [Anti-UAV / 410 / 600](#2-anti-uav--410--600) | IR+RGB | cc-by-nc-4.0（HF 镜像 huseyincavus/anti-uav410） | M1 回放 |
| 2 | [DUT-Anti-UAV](#3-dut-anti-uav) | 热红外 | 未标注 | M1 回放（备选）+ M3 难例 |
| 3 | [CST Anti-UAV](#4-cst-anti-uav) | 热红外 | 未标注 | M3 难例（待核验） |
| 4 | [DroneRF](#5-dronerf) | RF | 未标注 | M2 多源 |
| 5 | [DroneDetect](#6-dronedetect) | RF | 未标注 | M2 多源 + M3 难例 |
| 6 | [MathWorks-St Andrews 雷达](#7-mathworks-st-andrews-雷达) | 雷达 | CC-BY-4.0 | M2 多源 + M3 难例 |
| 7 | [雷达学报 LSS 系列](#8-雷达学报-lss-系列) | 雷达 | 未标注（免费科研） | M2 多源 |
| 8 | [DIAT-µSAT](#9-diat-µsat) | 雷达 | 未标注 | M2 多源 |
| 9 | [ITU ARIS 声学](#10-itu-aris-声学) | 声学 | CC-BY-4.0 | M2 多源 |
| 10 | [Halmstad](#11-halmstad) | IR+RGB+音频 | CC0 | M3 难例 |
| 11 | [DroneRFc-MM](#12-dronerfc-mm) | 多传感器 | 未标注 | M2 多源 |
| 12 | [A2A-UAV](#13-a2-a-uav) | 空对空多模态 | 未标注 | M3 难例（待发布） |

## 2. 逐项登记

### 2. Anti-UAV / 410 / 600

- **名称**：Anti-UAV 挑战赛基准族（Anti-UAV → Anti-UAV410 → Anti-UAV600，累计 4 届 2020–2025）
- **模态**：热红外（IR）为主；首版含 RGB（318 对 RGB-IR 成对序列）
- **规模**：首版 318 对 RGB-IR、580k+ 标注框、6 型无人机；第 2 届 280 段热红外；全族扩展至 600 段
- **分辨率/采样率**：640×512（Anti-UAV410 IR，实测样本段），标称 25fps
- **标注形式**：目标边界框（bbox；首版 580k+ 框）；Anti-UAV410 为每段 IR_label.json（exist + gt_rect，x/y 左上角 + w/h）
- **下载 URL**：[anti-uav.github.io](https://anti-uav.github.io)；实际获取用 HF 镜像 [huseyincavus/anti-uav410](https://huggingface.co/datasets/huseyincavus/anti-uav410)（zip 单体 9.36GB，`tools/` 侧 HTTP Range 分段拉取，见 `data/external/hf/fetch_segs.py`）
- **许可证**：cc-by-nc-4.0（HF 镜像页标注；原始挑战赛页未标注——引入时以 HF 镜像许可为准，非商用研究与内部评测 OK）
- **SkyFalcon 计划用途**：**M1 回放**——M1.5 真实数据集回放首选（`docs/03-roadmap/milestones.md` M1.5 明确指定 Anti-UAV410；同句提及的 Visible-Track 未在调研报告中登记，引入前需另行登记补查）。单 EO/IR 源航迹连续率 ≥80% 口径的真实数据基准，配套官方 baseline（[ZhaoJ9014/Anti-UAV](https://github.com/ZhaoJ9014/Anti-UAV)）。
  - **已落地（M1.5）**：转换器 `tools/dataset_convert.py`（IR_label → prerender 兼容 truth（N,1,3)[x,y,present]，bbox 左上角→中心）；回放离线评测 `tools/eval_au410.py`（track_continuity 口径）。选段策略：90 个 val 段中最小 8 段（39–794 帧不等，~58MB 压缩量）。

### 3. DUT-Anti-UAV

- **名称**：DUT-Anti-UAV
- **模态**：热红外
- **规模**：检测与跟踪两套子集（段数/帧数未标注）
- **分辨率/采样率**：未标注
- **标注形式**：未标注
- **下载 URL**：[GitHub（wangdongdut/DUT-Anti-UAV）](https://github.com/wangdongdut/DUT-Anti-UAV)（GoogleDrive/百度网盘分发）
- **许可证**：未标注
- **SkyFalcon 计划用途**：M1 回放（备选扩展，热红外源）+ M3 难例（红外小目标）。

### 4. CST Anti-UAV

- **名称**：CST Anti-UAV（Thermal Infrared Benchmark for Tiny UAV Tracking，ICCVW 2025）
- **模态**：热红外
- **规模**：未标注
- **分辨率/采样率**：未标注
- **标注形式**：未标注（跟踪基准，SOTA 35.92%）
- **下载 URL**：未标注——**数据集实际发布/下载状态待核验**（论文：[ICCVW 2025](https://openaccess.thecvf.com/content/ICCV2025W/Findings/papers/Xie_CST_Anti-UAV_A_Thermal_Infrared_Benchmark_for_Tiny_UAV_Tracking_ICCVW_2025_paper.pdf)）
- **许可证**：未标注
- **SkyFalcon 计划用途**：M3 难例——微小目标跟踪天花板基准（SOTA 35.92%）；**引入前必须先核验可下载性**，否则不进关键路径。

### 5. DroneRF

- **名称**：DroneRF（FGCS 2019 配套数据集）
- **模态**：RF（无人机遥控+视频链路信号）
- **规模**：227 段 RF 记录、40GB+、3 型无人机、多飞行模式
- **分辨率/采样率**：未标注
- **标注形式**：按段标注机型与飞行模式
- **下载 URL**：[Mendeley Data](http://dx.doi.org/10.17632/f4c2b4n755.1)（开放获取）
- **许可证**：未标注（Mendeley 开放获取，引入前补查具体许可条款）
- **SkyFalcon 计划用途**：**M2 多源**——RF 仿真源（频谱检测触发）的真实数据校准与 RF 指纹分类基线；配套官方代码 [Al-Sad/DroneRF](https://github.com/Al-Sad/DroneRF)。

### 6. DroneDetect

- **名称**：DroneDetect
- **模态**：RF（I/Q）
- **规模**：7 型无人机、约 66GB、含干扰场景子集
- **分辨率/采样率**：未标注
- **标注形式**：未标注
- **下载 URL**：[IEEE DataPort](https://dx.doi.org/10.21227/5jjj-1m32)（免费注册获取）
- **许可证**：未标注
- **SkyFalcon 计划用途**：M2 多源（RF 源补充、7 型机机型多样性）+ M3 难例（干扰子集 = 电磁干扰下的 RF 难例）。

### 7. MathWorks-St Andrews 雷达

- **名称**：MathWorks-St Andrews 微多普勒雷达数据集
- **模态**：雷达微多普勒（FMCW，24/94GHz 双频段）
- **规模**：5 型无人机 + 5 类鸟；谱图 5.7GB + 原始数据 24.5GB（注：MathWorks 编目 10.9TB vs Zenodo 公开 30.4GB，完整原始数据记录未核验）
- **分辨率/采样率**：未标注（载频 24/94GHz FMCW）
- **标注形式**：类别标注（5 型无人机 + 5 类鸟）
- **下载 URL**：[Zenodo](https://zenodo.org/records/18553708)
- **许可证**：CC-BY-4.0
- **SkyFalcon 计划用途**：**M2 多源**（雷达源：微多普勒分类、点迹/量测噪声模型校准）+ **M3 难例**（鸟机鉴别——鸟/机同库，可直接构造鸟机二分类与跨域测试，对齐 M4 假目标率 <10% 口径）。配套工具已并入 MATLAB R2026b Radar Toolbox（[MathWorks-Radar-Drone-Project](https://github.com/ZhongliangGuo/MathWorks-Radar-Drone-Project)）。

### 8. 雷达学报 LSS 系列

- **名称**：雷达学报低空小目标（LSS）微多普勒系列
- **模态**：雷达微多普勒（Ku/K/L 波段）
- **规模**：114 组 + 90 组多角度观测
- **分辨率/采样率**：未标注
- **标注形式**：未标注
- **下载 URL**：[雷达学报](https://radars.ac.cn/article/doi/10.12000/JR23142)（免费科研，微信注册获取）
- **许可证**：未标注（免费科研用途）
- **SkyFalcon 计划用途**：M2 多源——多波段微多普勒参考，校准不同波段雷达仿真源。

### 9. DIAT-µSAT

- **名称**：DIAT-µSAT
- **模态**：雷达微多普勒（X 波段）
- **规模**：4849 张谱图、6 类
- **分辨率/采样率**：未标注
- **标注形式**：6 类分类标签
- **下载 URL**：未标注（IEEE DataPort，需邮件申请）
- **许可证**：未标注
- **SkyFalcon 计划用途**：M2 多源（雷达分类参考；获取有摩擦，非关键路径）。

### 10. ITU ARIS 声学

- **名称**：ITU ARIS 声学数据集
- **模态**：声学（音频）
- **规模**：5491 × 1s 片段（其中 4491 段 drone）
- **分辨率/采样率**：未标注
- **标注形式**：类别标签 + 防数据泄漏的官方 split
- **下载 URL**：[Zenodo](https://zenodo.org/records/22682339)
- **许可证**：CC-BY-4.0
- **SkyFalcon 计划用途**：M2 多源——声学补盲源的真实数据校准（城市噪声/风噪下的检测代理，对齐「城市噪声 94%→78%」的野外衰减口径）。

### 11. Halmstad

- **名称**：Halmstad 反无人机多模态数据集
- **模态**：IR + RGB + 音频
- **规模**：650 个视频、203k 帧
- **分辨率/采样率**：未标注
- **标注形式**：未标注（含鸟/飞机/直升机等非无人机负样本类别）
- **下载 URL**：[Zenodo](https://zenodo.org/records/5500576)
- **许可证**：CC0
- **SkyFalcon 计划用途**：**M3 难例**——鸟/飞机/直升机负样本是鸟机鉴别难例回传的核心素材（对齐 M4 鸟机鉴别与假目标率 <10% 口径）；音频模态可为 M2 声学源提供补充。

### 12. DroneRFc-MM

- **名称**：DroneRFc-MM
- **模态**：多传感器（6 传感器同步，含激光雷达/毫米波雷达）
- **规模**：未标注
- **分辨率/采样率**：未标注
- **标注形式**：未标注
- **下载 URL**：[ScienceDB](https://www.scidb.cn/detail?dataSetId=0af05173ce5d45528ebd707d67f3d641)
- **许可证**：未标注
- **SkyFalcon 计划用途**：M2 多源——多传感器同步数据，作为时间异步/坐标对齐（M2 验收依赖项）的关联算法参考。

### 13. A2A-UAV

- **名称**：A2A-UAV
- **模态**：空对空视角多模态（传感器组合未标注）
- **规模**：105k 样本、13 型无人机；当前仅 200 样本预览（完整版待发布）
- **分辨率/采样率**：未标注
- **标注形式**：未标注
- **下载 URL**：[GitHub（lht-research/A2A-UAV）](https://github.com/lht-research/A2A-UAV)
- **许可证**：未标注
- **SkyFalcon 计划用途**：M3 难例（空对空新视角、13 型机多样性）——完整版待发布，暂不进关键路径。

## 14. 元资源与引入优先级

- **元索引**：[SJTU Low-Altitude-Dataset](https://github.com/SJTU-WirelessAI-Lab/Low-Altitude-Dataset)（编目 94 个数据集，含雷达/声学/视觉）。
- **引入优先级（对齐里程碑）**：M1.5 先 Anti-UAV410 → M2 补 MathWorks-St Andrews（雷达）+ DroneRF（RF）+ ITU ARIS（声学）→ M3 补 Halmstad（鸟机鉴别）+ DroneDetect 干扰子集。
- **引入前检查清单**：① 许可证可研究使用（「未标注」先补查，查不到不引入）；② 下载体量与 `data/` 目录磁盘预算；③ 标注格式转换成本（`tools/dataset_convert.py`）；④ 是否需注册/邮件申请（提前发起）。
