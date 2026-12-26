# 反无人机 AI 系统研究综述（仓库精简版）

> **来源声明**：本文件是 `deliver/anti-uav-research-report.md` 的仓库内精简版。**完整版不在本仓库**——它是另一个项目的交付产物，存放于 SkyFalcon 仓库之外的 `deliver/` 目录，不进本仓库（见 `AGENTS.md` §7）。
> **证据窗口**：截至 2026-12。原报告为 11 个子问题、3 轮深度研究证据的有损压缩，仅保留对立项决策有区分度的信息，并已通过对抗性审查（15 项来源抽查零幻觉）。
> **仓库纪律**：所有量化声明必须带出处 URL；查不到出处的字段写「未标注」（`AGENTS.md` §4）。数据集逐项登记见 [datasets.md](datasets.md)。

## 0. 背景：威胁持续存在

- **民用扩散（Gatwick 2018）**：无人机威胁已从军事扩散到民用关键基础设施；标志性事件 115 起目击报告、单跑道关闭 33 小时、约 1000 架次航班取消、约 14 万旅客受影响（[EASA/ICAO 文档](https://icao.int/sites/default/files/sp-files/safety/UA/Documents/EASA%20Drone%20Incident%20Management%20at%20Aerodromes%20-%20Part%20I.pdf)）。
- 俄乌战场单向攻击无人机 2024 年 9–12 月发射量超过此前 23 个月总和（[CSIS](https://csis.org/analysis/calculating-cost-effectiveness-russias-drone-strikes)）。
- 光纤制导 FPV（无射频发射、不可干扰）2024 年实战登场，成为 2025 年公认 C-UAS 难题（[Guardian](https://theguardian.com/world/2025/apr/23/they-cannot-be-jammed-fibre-optic-drones-pose-new-threat-in-ukraine)）。
- 「反无人机 AI 系统」指覆盖**探测（雷达/RF/光电/红外/声学）→ 分类识别 → 跟踪 → 轨迹预测 → 反制决策（干扰/接管/拦截分配）**链路的 AI 方法与系统。

## 1. 领域全景结论

> 置信度 = 原报告对该结论的评级：**高** = 多源交叉或权威一手来源；**中** = 单一来源或厂商/市场口径。

### 1.1 学术与开源生态成熟，复用基础扎实（置信度高）

- **学术覆盖**：论文覆盖「检测→分类→跟踪→轨迹预测→反制决策」全链路。
- **基准生态**：Anti-UAV 挑战赛累计 4 届（2020–2025），形成持续基准生态。
- **数据与代码**：公开数据集 20+；开源项目从感知一路覆盖到拦截 RL——新项目无需从零起步。

### 1.2 感知层是红海，真实价值在野外鲁棒性（置信度高）

- **受控指标已很高**：边缘检测 mAP0.5 98.8%、雷达微多普勒分类 94–99%。
- **独立机场实测**：雷达态势假目标占比 >50%、60 秒以上航迹连续 <50%（[IEEE](https://ieeexplore.ieee.org/document/9466192)）。
- **数量级落差**：与受控学术误报率 1.23%（[IET](https://ietresearch.onlinelibrary.wiley.com/doi/10.1049/iet-rsn.2019.0493)）相差约两个数量级；复杂场景微小目标跟踪 SOTA 仅 35.92%。
- **差异化空间不在检测精度，而在鸟群/城市噪声/多径下的鲁棒性**。

### 1.3 反制决策与自主拦截是演进前沿（置信度中）

- RL 蜂群拦截分配在数百仿真场景稳定优于规则基线；残差 PPO 将仿真拦截率 63.8%→94.1%（[Drones](https://mdpi.com/2504-446x/10/8/636)）。
- 乌克兰单厂商拦截链路已实现 95% 自动化并完成 AI 迎头拦截喷气动力目标（[乌 MOD](https://mod.gov.ua/en/news/next-generation-interceptors-ukrainian-drones-already-autonomously-take-down-shahed-type-ua-vs)）。
- 但 ≥5v5 多机自主协同的公开实测上限为企业演示（Fortem 5v5）与学术 2v2 真机。

### 1.4 法规对反制执行构成刚性约束（置信度高）

- **中国**：761 号令将反制设备限定于军队/警察/经公安授权单位，非法使用最高罚 20 万元（[761 号令](https://www.gov.cn/gongbao/2023/issue_10586/202307/content_6893000.html)）。
- **美国**：FCC 全面禁止民用射频干扰器（[FCC](https://fcc.gov/general/jammer-enforcement)）。
- **欧盟**：反制权基本收归军警（[文献](https://linkinghub.elsevier.com/retrieve/pii/S2590198226005427)）。
- **民口定位**：安全立项方向是感知/威胁评估/决策仿真评测，或绑定授权渠道。

### 1.5 战场效能数字不可作为性能基线（置信度高）

- 乌方 85–92% 拦截率与 Coyote 170/600+ 击杀全部源自交战方与厂商、无聚合级独立核实。
- 官方「拦截」口径经 BBC 更正实为中和率（含压制/失踪/未抵达，[BBC](https://bbc.com/news/articles/c330pxyvzzyo)）。

## 2. 核心发现（七节）

### 2.1 学术格局：全链路覆盖、基准生态完备（置信度高）

四篇综述锚点：*Securing the Skies*（CVPR 2025W，[arXiv 2504.11967](https://arxiv.org/pdf/2504.11967)，最新最全）· [Sensors 2019](https://mdpi.com/1424-8220/19/22/4837) · [Drones 2024](https://mdpi.com/2504-446X/8/9/518) · [Remote Sensing 2024](https://mdpi.com/2072-4292/16/5/879)。

全链路代表论文（均配数据集/代码）：

| 环节 | 代表工作 | 关键结果 |
|---|---|---|
| 视觉检测 | [arXiv 1712.00863](http://arxiv.org/abs/1712.00863) | 模型驱动数据增强解决样本稀缺；USC 数据集 |
| RF 检测 | [FGCS 2019](https://pmc.ncbi.nlm.nih.gov/articles/PMC6727013) | 227 段 RF 记录、3 型机、多飞行模式 |
| 雷达分类 | [IEEE 7748505](https://ieeexplore.ieee.org/document/7748505) | MDS+CVD 合并谱图，89.3%→94.7% |
| 雷达分类（新） | [arXiv 2512.00374](https://arxiv.org/abs/2512.00374v1) | 军用短程雷达实测 UAV/直升机 97.76% |
| 跟踪基准 | [arXiv 2101.08466](https://arxiv.org/html/2101.08466v3) | 318 对 RGB-IR、580k+ 框、6 型机 |
| 跟踪挑战 | [arXiv 2108.09909](https://arxiv.org/pdf/2108.09909) | 280 段热红外；冠军 SiamSTA（时空注意力 Siamese） |
| 轨迹预测 | [AeroCast, arXiv 2606.25122](https://arxiv.org/html/2606.25122v1) | 非合作目标概率 3D 预测，5s ADE/FDE 降约 50%、0.1ms/样本 |
| 轨迹预测 | [arXiv 2507.03365](https://arxiv.org/html/2507.03365v1) | 伪标签+Vision-Mamba，5s 3D 误差降约 40% |
| 反制决策 | [arXiv 2508.00641](https://arxiv.org/abs/2508.00641) | 蜂群拦截分配优于规则基线，代码全开源 |
| 反制协同 | [Drones 2026](https://mdpi.com/2504-446X/10/12/949) | 威胁感知 Stackelberg 决策 Transformer，拦截成功率 <25%→约 90%（仿真） |

### 2.2 开源资产：可直接复用（存在性/许可：高；持续活跃度未逐一核验：中）

- 16 个开源项目见第 4 节清单；12 个数据集见第 5 节清单与 [datasets.md](datasets.md)。
- 元资源索引：[SJTU Low-Altitude-Dataset](https://github.com/SJTU-WirelessAI-Lab/Low-Altitude-Dataset)（编目 94 个数据集，含雷达/声学/视觉）。
- **结构性缺口**：
  - 无成熟开源 C2/指挥决策层；
  - 反制执行除 1 个 ROS2 研究 demo 外无开源实现；
  - 各仓库多为 2024–2026 创建、持续维护状态未逐一核验。

### 2.3 技术路线：单一传感器已被权威证伪，分层融合是共识（置信度高）

- NATO STO 结论：单一传感器无法令人满意工作，必须智能数据融合（[NATO STO SET-241](https://publications.sto.nato.int/publications/STO%20Meeting%20Proceedings/STO-MP-SET-241/MP-SET-241-9-3.pdf)）。
- FAA 五机场 14,772 架次实测 18 家厂商 30 项技术：探测类完成率仅 62%、反制类 33%（[FAA](https://faa.gov/airports/resources/workshops/2024_national_consultants_workshop/presentations/arp-aas-consultants-forum-2024-uas-detection)）。

| 模态 | 典型距离 | 核心优势 | 硬局限 |
|---|---|---|---|
| 雷达 | 专用 5–10km；紧凑 X 波段对 FPV 300–900m | 全天候、测距测速、多目标跟踪 | FPV RCS 低至 −16~−22dBsm；城市地杂波；微多普勒 SNR<0dB 性能崩溃（[FPV 白皮书](https://raducioplea.com/assets/Acoustic_Radar_Detection_FPV_WhitePaper_v9.pdf)，C/D 级） |
| RF 侦测 | ≥3km | 被动、唯一能同时定位操控者 | 通信静默/光纤目标完全免疫；跳频难解；城市拥塞（[Sensors](https://doi.org/10.3390/s24072028)） |
| EO/IR | 0.8–2km | 识别确认+取证，夜间热成像 | 窄视场需提示引导；<16×16 像素信息不可逆丢失；雨雾（[JEIT](https://jeit.ac.cn/cn/article/doi/10.11999/JEIT260977)） |
| 声学 | 实测 80–300m | 被动、低成本、RF 拒止场景补盲 | 城市噪声 94%→78%；强风主导失效；难分集群个体（[RS](https://mdpi.com/2072-4292/16/19/3714)） |

- 工程共识角色分工：RF 早期预警+操控者定位 → 雷达广域搜索（含静默目标）→ EO/IR 识别确认 → 声学近距补盲。
- 融合收益（SSRN 预印本、未经评审，置信度中）：多模态 AI 融合检测概率 97.8% vs 纯雷达 82.3%。
- JRC 实测警告：传感器数据质量缺陷与时间错位直接传导到融合层（[JRC](https://publications.jrc.ec.europa.eu/repository/bitstream/JRC140692/JRC140692_01.pdf)）。
- 场景化选型（COURAGEOUS 260 系统分析，置信度中；另有 140+ DTI 技术/823 起事件的口径差异）：
  - 远程高高度 → 雷达（82.6 分）；
  - 近距低成本 → 声学+EO/IR（61.0）；
  - 远程 → 雷达+EO/IR（55.2）；
  - 雷达+RF 功能重叠 70.8%、互补最差。
- **2025+ 公认难题**：光纤 FPV 使 RF 探测/干扰体系整体失效（存在性多源确认、置信度高）；对策探索中（乌克兰前线声学阵列、北约 2025 创新挑战赛专攻），竞争者少——是 §8 切入点排序第 ③ 位的依据。

### 2.4 AI 应用点与成熟度（逐行置信度）

| 应用点 | 关键证据 | 判断 |
|---|---|---|
| 视觉检测+边缘部署 | Ghost-YOLOv11n RK3588S 20FPS/5W/mAP0.5 98.8%（自建 8795 图数据集，[PMC](https://pmc.ncbi.nlm.nih.gov/articles/PMC12788310)）；NCDet 10 次真实网捕 8 成、端到端约 400ms（[Drones](https://mdpi.com/2504-446x/10/8/626)） | 受控场景成熟、部署可行性高（高） |
| 雷达微多普勒分类 | 受控 94.4–99.3%（[IET](https://ietresearch.onlinelibrary.wiley.com/doi/10.1049/iet-rsn.2019.0493)）；SNR<0dB 崩溃 | 算法成熟、场景受限（高） |
| RF 指纹识别 | 轻量 Transformer：DD 100%/DC 99.80%/FMC 十类 99.23%、VTI 多机 88.10%（[SciRep](https://nature.com/articles/s41598-026-48487-2)）；DNN 基线二分类 99.7%→十类 46.8%（[PMC11054550](https://pmc.ncbi.nlm.nih.gov/articles/PMC11054550)）；跨机型飞行模式 99%→60.95%（SciRep） | 实验室-真实鸿沟大（高） |
| 热红外跟踪 | Siamese 系主流；快速运动失锁概率增 10 倍；CST 基准 SOTA 35.92%（[ICCVW25](https://openaccess.thecvf.com/content/ICCV2025W/Findings/papers/Xie_CST_Anti-UAV_A_Thermal_Infrared_Benchmark_for_Tiny_UAV_Tracking_ICCVW_2025_paper.pdf)） | 微小/复杂场景未解决（高） |
| 轨迹预测 | AeroCast 0.1ms/样本、100Hz 机载（[arXiv 2606.25122](https://arxiv.org/html/2606.25122v1)） | 新兴、机载可用（中） |
| RL 拦截分配 | 数百仿真场景优于规则（[arXiv 2508.00641](https://arxiv.org/abs/2508.00641)）；Stackelberg <25%→90%（[Drones](https://mdpi.com/2504-446X/10/12/949)） | 仿真级（中） |
| 自主拦截制导 | 残差 PPO 63.8%→94.1%（1000 未见仿真场景，[Drones](https://mdpi.com/2504-446x/10/8/636)）；PPO 真机拦截机动固定翼（[arXiv 2610.37470](https://arxiv.org/abs/2610.37470v2)——代尔夫特理工硕士论文，唯一真机证据） | 仿真验证充分+真机初步（高） |
| 集群协同拦截 | Fortem 5v5 全自主（[企业稿](https://fortemtech.com/press-releases/2026-02-04-fortem-s-ai-powered-skydome-neutralizes-drone-swarm-with-zero-collateral-damage)）；NATO BlueSwarm 2v2 真机（[STO](https://publications.sto.nato.int/publications/STO%20Meeting%20Proceedings/STO-MP-SET-315/MP-SET-315-26.pdf)）；乌 95% 自动化（[乌 MOD](https://mod.gov.ua/en/news/next-generation-interceptors-ukrainian-drones-already-autonomously-take-down-shahed-type-ua-vs)） | 演示级、规模化未证（中） |
| 探测-执行闭环部署 | Dedrone 列装英军营（<6 个月，[gov.uk](https://www.gov.uk/government/case-studies/clear-skies-ahead-passive-drone-detection-lands-at-uk-army-base)）；Anduril Anvil 实弹击落（[AFMC](https://afmc.af.mil/News/Article-Display/Article/4314723/falcon-peak-highlights-need-to-counter-uas-threat)）；D-Fend 网络接管已商用（[robotics.press](https://robotics.press/news/d-fend-solutions-cyber-takeover-counter-drone)，中） | 探测成熟部署；自主硬杀伤人在回路（中） |

**对抗鲁棒性（立项必须考虑的风险）**：

- 物理对抗补丁使开源检测器 YOLOv3 mAP 56.22%→5.98–10.85%、黑盒 AP 降 85.48%（[arXiv 2606.00159](https://arxiv.org/html/2606.00159)、[AP-PA](https://arxiv.org/html/2210.16765)）。
- **范围限制**：上述攻击仅针对开源检测器；军用链路无公开对抗评估（这本身是缺口）。

### 2.5 野外性能：实验室-野外落差是领域最大公开问题（置信度高）

- **独立机场实测**（IRS 2021，法兰克福+慕尼黑运营中机场，6 套系统，[IEEE](https://ieeexplore.ieee.org/document/9466192)）：
  - 雷达态势假目标占比 >50%、错误分类 >75%；
  - 60 秒以上航迹连续 <50%、Track-PD 0.06–0.61（运营 ATM 系统约 0.995+）；
  - 结论：「完全自动运行不可行」。
- **受控学术代理对照**：微多普勒 CNN 鸟类误报率 1.23%/0%（[IET](https://ietresearch.onlinelibrary.wiley.com/doi/10.1049/iet-rsn.2019.0493)）——与野外相差约两个数量级。
- **INTERPOL 全球最大民用机场实测**（2021，16 国 17 系统 61 项测试，[报告](https://l.dedrone.com/hubfs/CUAS_Interpol_Low_Final.pdf)）：
  - 「找不到既有效又无误报的系统」；
  - 禁飞区 125 架次非法飞行仅探测 32 架次（约 26%）。
- **鸟群是野外主导误差源**（同行评审）：
  - 鸟密度越高误报越主导（[Drones 2026](https://mdpi.com/2504-446X/10/4/239)）；
  - 跨域验证器对陌生鸟种抑制率 ~100%→25–33%（[Springer](https://link.springer.com/chapter/10.1007/978-3-032-45236-8_44)）；
  - 高灵敏雷达无分类智能时每小时上报数百条航迹 vs 真实约 5 条（[Eurocontrol](https://eurocontrol.int/sites/default/files/2019-10/11-aveillant-quilter.pdf)）。
- **部署环境影响**：不同安装地点雷达探测成功率相差最高 20.4 个百分点（变电站一年期实证，[Springer](https://link.springer.com/article/10.1007/s42835-025-02292-5)，中）。
- **行业模式**：GAO/DHS/DoD 框架均将 FAR/NAR 定义为关键度量，但无一公布部署系统实测数值，厂商亦不公布（[DHS 采购工具](https://dhs.gov/sites/default/files/2025-12/25_1215_st_cuas_purchasing_tool.pdf)）。

### 2.6 实战部署与市场（置信度中——多数为官方/厂商口径）

- **乌克兰（最快演进场）**：
  - 年产约 10 万架拦截无人机、产能再增约 8 倍（单一来源二手分析，[澳陆军研究中心](https://researchcentre.army.gov.au/library/occasional-papers/drones-modern-warfare-2024-2026)）；
  - 拦截周期 95% 自动化（人选目标、AI 引导识别攻击，[乌 MOD](https://mod.gov.ua/en/news/next-generation-interceptors-ukrainian-drones-already-autonomously-take-down-shahed-type-ua-vs)）；
  - AI 拦截机迎头击落喷气动力 Geran-5（[乌 MOD](https://mod.gov.ua/en/news/shahed-jet-drone-shot-down-head-on-ai-interceptor)）。
- **美军**：
  - Coyote 拦截器 170 次击杀（陆军官员）vs "600+ combat defeats"（雷神）口径不一、均无独立核实；DOT&E 科学测试被部署推迟；
  - FY2025–29 拟采购 6000 枚、单价约 12.95 万美元（[CRS](https://congress.gov/crs_external_products/R/PDF/R48477/R48477.1.pdf)）。
- **市场结构**：
  - DroneShield FY2025 收入 2.165 亿澳元（+276% YoY、首度盈利，[ASX 官方公告](https://announcements.asx.com.au/asxpdf/20260225/pdf/06wq71j5jq4dtc.pdf)）；
  - Dedrone 自称覆盖 35 国 1130+ 站点（[市场综述](https://droneintelligence.ai/intelligence/counter-drone-market)，厂商/市场报告口径，中）；
  - 探测厂商与拦截厂商割裂，无单一厂商提供规模化验证的全自主闭环（[robotics.press](https://robotics.press/news/deployment-report-autonomous-base-perimeter-defense)，C 级）。

### 2.7 法规约束（置信度高——法条核验）

| 法域 | 反制权归属 | 关键依据 |
|---|---|---|
| 中国 | 军队/警察/经公安授权的重点目标管理单位；非法拥有/使用最高罚 20 万元 | [761 号令第 43/52 条](https://www.gov.cn/gongbao/2023/issue_10586/202307/content_6893000.html) |
| 美国 | DOJ/DHS（2018 起）；FY2026 NDAA SAFER SKIES 扩展至 SLTT 执法；FCC 禁止民用干扰器；6 CFR Part 124 要求 FCC 预授权 | [FCC](https://fcc.gov/general/jammer-enforcement)、[6 CFR 124](https://ecfr.gov/current/title-6/chapter-I/part-124) |
| 欧盟 | 27 国碎片化；检测普遍合法、主动反制基本限军警；2030 年前研究统一框架 | [文献](https://linkinghub.elsevier.com/retrieve/pii/S2590198226005427) |
| 英国 | 警察新增无人机执法权+反制技术授权 | [ATM Act 2021](https://www.legislation.gov.uk/ukpga/2021/12/pdfs/ukpgaen_20210012_en.pdf) |

## 3. 技术路线结论

1. **分层多模态融合为骨架**（证据强度高）：NATO/FAA/多综述一致；单一模态路线已被独立实测证伪。
2. **角色分工采用工程共识**：RF 早期预警+操控者定位 → 雷达广域搜索（含静默目标）→ EO/IR 识别确认 → 声学近距补盲。
3. **场景化选型**：远程高高度以雷达为主；近距低成本用声学+EO/IR；雷达+RF 组合功能重叠、互补最差。
4. **光纤 FPV 对策缺失**是 2025+ 公认难题：声学+雷达+EO 融合是当前探索方向，竞争者少。
5. 传感器数据质量缺陷与时间错位直接传导到融合层（[JRC](https://publications.jrc.ec.europa.eu/repository/bitstream/JRC140692/JRC140692_01.pdf)）——多源融合必须先做时间/坐标对齐与数据质量校验。

## 4. 开源项目清单

> 许可证「未标注」= 调研报告未给出该仓库许可证，引入前必须先核验。AGPL-3.0（传染性）按 `AGENTS.md` §4 隔离，M1 不引入。
> 代码仓库许可与数据集许可分开核验；数据引入优先级见 [datasets.md](datasets.md) §14。

| 项目 | 一句话定位 | 许可证 |
|---|---|---|
| [ucas-vg/Anti-UAV](https://github.com/ucas-vg/Anti-UAV) | 学术基准起点：数据集+挑战赛组织方（PyTorch/Jittor） | 未标注 |
| [ZhaoJ9014/Anti-UAV](https://github.com/ZhaoJ9014/Anti-UAV) | 挑战赛官方 baseline 实现 | 未标注 |
| [earth-insights/Dist-Tracker](https://github.com/earth-insights/Dist-Tracker) | CVPRW 2025 Track3 多机跟踪冠军（YOLOv12+改进 SORT+光流 GMC，MOTA 81.32%） | 未标注 |
| [wish44165/YOLOv12-BoT-SORT-ReID](https://github.com/wish44165/YOLOv12-BoT-SORT-ReID) | 2025 届季军，热红外多 UAV 跟踪 | AGPL-3.0（传染性注意，M1 不引入） |
| [doguilmak/Drone-Detection-YOLOv11x](https://github.com/doguilmak/Drone-Detection-YOLOv11x) | 实时检测+跟踪+热图（基于 Kaggle 数据集） | 未标注 |
| [BLShaw/HawkEye](https://github.com/BLShaw/HawkEye) | 边缘检测（树莓派 4），鸟/机区分+Web 地面站，含自动标注管线 | 未标注 |
| [haarith07/mainship](https://github.com/haarith07/mainship) | RF-DETR+机型分类+ONNX 部署 | Apache-2.0 |
| [iRuperth/hydra-warden](https://github.com/iRuperth/hydra-warden) | HackRF 被动 RF→ResNet-18 检测+厂商识别（需 SDR 硬件） | 未标注 |
| [Al-Sad/DroneRF](https://github.com/Al-Sad/DroneRF) | FGCS 2019 官方代码，RF 侧经典基线 | 未标注 |
| [r4d10n/rfml-moe-hub](https://github.com/r4d10n/rfml-moe-hub) | RF 机器学习资源枢纽+数据集清单（置信度中） | 未标注 |
| [raj04h/Vision-based-Autonomous-Counter-UAS-Interceptor](https://github.com/raj04h/Vision-based-Autonomous-Counter-UAS-Interceptor) | ROS2+PX4+Gazebo 视觉制导拦截全链路（唯一端到端 demo） | 非商业许可 |
| [alexpalms/deeprl-counter-uav-swarm](https://github.com/alexpalms/deeprl-counter-uav-swarm) | RL 蜂群拦截分配+仿真资产，论文官方实现 | 未标注 |
| [thu-uav/Multi-UAV-pursuit-evasion](https://github.com/thu-uav/Multi-UAV-pursuit-evasion) | 3 机真机追逃零样本迁移，OPEN 论文官方实现 | 未标注 |
| [btx0424/OmniDrones](https://github.com/btx0424/OmniDrones) | Isaac Sim GPU 并行多机 RL 平台，15 个 Dec-POMDP 基准 | 未标注 |
| [IMRCLab/crazyswarm2](https://github.com/IMRCLab/crazyswarm2) | ROS2+Crazyflie 真机蜂群测试台 | MIT |
| [ZhongliangGuo/MathWorks-Radar-Drone-Project](https://github.com/ZhongliangGuo/MathWorks-Radar-Drone-Project) | 雷达微多普勒全流程工具箱（已并入 MATLAB R2026b Radar Toolbox） | 未标注 |

## 5. 数据集清单

> 逐项登记（分辨率/采样率/标注形式/许可证/计划用途）见 [datasets.md](datasets.md)。

| 数据集 | 模态/规模 | 获取 URL |
|---|---|---|
| Anti-UAV / 410 / 600 | IR+RGB 基准族（318 对→600 段、580k+ 框） | [挑战赛官网](https://anti-uav.github.io) |
| DroneRF | RF 227 段、40GB+、多飞行模式 | [Mendeley](http://dx.doi.org/10.17632/f4c2b4n755.1) |
| DroneDetect | RF 7 型机、约 66GB I/Q、含干扰子集 | [IEEE DataPort](https://dx.doi.org/10.21227/5jjj-1m32) |
| Halmstad | IR+RGB 650 视频 203k 帧+音频，含鸟/飞机/直升机 | [Zenodo](https://zenodo.org/records/5500576) |
| DUT-Anti-UAV | 热红外检测+跟踪两套 | [GitHub](https://github.com/wangdongdut/DUT-Anti-UAV) |
| ITU ARIS 声学 | 5491×1s（4491 drone），防泄漏官方 split | [Zenodo](https://zenodo.org/records/22682339) |
| MathWorks-St Andrews 雷达 | 24/94GHz FMCW，5 型机+5 类鸟；谱图 5.7GB+原始 24.5GB | [Zenodo](https://zenodo.org/records/18553708) |
| 雷达学报 LSS 系列 | Ku/K/L 波段微多普勒（114 组/90 组多角度） | [雷达学报](https://radars.ac.cn/article/doi/10.12000/JR23142) |
| DroneRFc-MM | 6 传感器同步（含激光雷达/毫米波雷达） | [ScienceDB](https://www.scidb.cn/detail?dataSetId=0af05173ce5d45528ebd707d67f3d641) |
| A2A-UAV | 空对空多模态 105k 样本、13 型机（仅 200 样本预览） | [GitHub](https://github.com/lht-research/A2A-UAV) |
| DIAT-µSAT | X 波段微多普勒 4849 谱图、6 类 | IEEE DataPort（需邮件申请，URL 未标注） |
| CST Anti-UAV | 热红外微小目标跟踪基准（SOTA 35.92%，发布状态待核验） | [ICCVW 2025 论文](https://openaccess.thecvf.com/content/ICCV2025W/Findings/papers/Xie_CST_Anti-UAV_A_Thermal_Infrared_Benchmark_for_Tiny_UAV_Tracking_ICCVW_2025_paper.pdf) |

## 6. 法规红线要点

- **中国 761 号令**：反制设备（干扰/截控/捕获/摧毁）仅军队/警察/经公安授权的重点目标管理单位可用，非法拥有/使用最高罚 20 万元（[761 号令第 43/52 条](https://www.gov.cn/gongbao/2023/issue_10586/202307/content_6893000.html)）。
- **美国**：反制权归联邦（DOJ/DHS，FY2026 NDAA SAFER SKIES 扩展至经认证的 SLTT 执法）；FCC 全面禁止民用射频干扰器；6 CFR Part 124 要求 FCC 预授权（[FCC](https://fcc.gov/general/jammer-enforcement)、[6 CFR 124](https://ecfr.gov/current/title-6/chapter-I/part-124)）。
- **欧盟**：27 国碎片化；检测普遍合法、主动反制基本限军警，2030 年前研究统一框架（[文献](https://linkinghub.elsevier.com/retrieve/pii/S2590198226005427)）。
- **英国**：警察新增无人机执法权+反制技术授权（[ATM Act 2021](https://www.legislation.gov.uk/ukpga/2021/12/pdfs/ukpgaen_20210012_en.pdf)）。
- **对 SkyFalcon 的落地约束**（对应 `AGENTS.md` §0/§6）：
  - 反制执行不做、不集成、不留可触发代码，任何「反制执行」相关代码出现即拒绝合并；
  - 反制决策只以「建议」输出；
  - 民口安全定位 = 感知算法、威胁评估、决策仿真/半实物、评测基准。

## 7. 评测口径建议

1. **不以战场数字（85–92%）或厂商宣称为内部目标**：
   - 不可核实且口径混乱（乌方 85/85.8/90.1/75/84% 并存且均注明无法独立核实；「拦截」实为中和率）。
2. **公开基准**：Anti-UAV（跟踪）、CST（微小目标）、DroneRF（RF），外加自建含鸟类/噪声/电磁干扰分层场景的野外测试。
3. **口径对齐 DHS**：给定距离探测概率（Pd@R）+ 每小时误报数（FAR/hour）（[DHS 采购工具](https://dhs.gov/sites/default/files/2025-12/25_1215_st_cuas_purchasing_tool.pdf)）。
4. **仓库落地**（对齐 `AGENTS.md` §0）：
   - 野外鲁棒优先于受控精度，不以受控环境 mAP 自我评价；
   - M1/M2 以航迹连续率为核心验收指标，受控指标只作参考。

## 8. 结论（6 条）

1. **立项可行且时机合适**（证据强度高）：
   - 学术生态活跃、开源基础可直接复用、需求经实战与商用市场双重验证；
   - 领域不缺检测 demo，缺野外鲁棒与决策闭环——进入门槛在差异化定位而非技术可得性。
2. **技术路线：分层多模态融合为骨架**（高）：
   - 单一模态已被独立实测证伪；
   - 角色分工 = RF 预警→雷达搜索→EO/IR 确认→声学补盲。
3. **切入点按差异化排序**（中，推断——基于公开缺口大小）：
   - ① 野外鲁棒感知（鸟机鉴别、城市噪声、多径——领域最大公开痛点，可从公开数据集起步）；
   - ② 微小目标检测跟踪（CST SOTA 35.92% 天花板明确，数据集发布状态待核验）；
   - ③ RF 静默/光纤 FPV 探测（声学+雷达+EO 融合，2025+ 公认难题、竞争者少）；
   - ④ 反制决策 RL 与集群协同（开源底座完备、仿真切入成本低；规模化实测需授权合作）。
4. **合规红线**（高）：
   - 中国法规明确反制设备仅军警/授权单位可用；
   - 民口安全定位 = 感知算法、威胁评估、决策仿真/评测基准；反制执行必须绑定授权渠道，否则法律风险实质存在。
5. **性能基线与验收口径**（高）：
   - 不以战场数字或厂商宣称为内部目标；
   - 公开基准 + 自建野外分层场景测试（Pd@R + 每小时误报数）。
6. **主要风险**（中）：
   - ① 对抗补丁已证明对开源检测器有效（mAP 降 50+ 个百分点）——鲁棒性须为设计约束；
   - ② 实验室-野外落差达数量级——早期即需真实环境测试；
   - ③ 集群对抗规模化无公开先例——预期管理保守。

## 9. 关键缺口与待验证项（原报告不确定性/盲区精华）

- **不存在**（已验证盲区）：
  - 部署系统公开 FAR 数值（FAA/INTERPOL/Sandia/DHS 框架定义了度量但均不公布数值）；
  - 战场效能聚合级第三方核实（全部回溯交战方社媒日报）；
  - 权威 TRL 分级（ENACT 明确拒绝为检测模态赋单一等级，仅定向能有政府 TRL：DragonFire 7–8、THOR 7，[RAND](https://rand.org/content/dam/rand/pubs/research_reports/RRA3800/RRA3833-7/RAND_RRA3833-7.pdf)）；
  - 成熟开源 C2；军用链路对抗鲁棒评估；≥5v5 自主协同公开实测。
- **矛盾簇（并列呈现，不裁决）**：
  - 乌方拦截率官方月度略超 85%（[路透](https://reuters.com/business/aerospace-defense/inside-ukraines-drive-defeat-dreaded-shahed-drone-2026-04-29)）、BBC 更正 85.8%（[BBC](https://bbc.com/news/articles/c330pxyvzzyo)）、KAS 90.1%（[KAS](https://kas.de/en/web/ukraine/ukraine-air-war-monitor/detail/-/content/ukraine-air-war-monitor-vol-xviii)）、乌军总参谋部 75% 与空军 84% 并存（[ISW](https://understandingwar.org/backgrounder/russian-offensive-campaign-assessment-november-2-2026)）；
  - 喷气型 60–66% vs 活塞型 89–95%（[新华社](http://news.cn/globe/20261014/a3daeedc5dbd404e9b82dada1d688824/c.html)）——**不存在单一可引用数字**。
- **待核验（影响 SkyFalcon 排期）**：
  - CST Anti-UAV 数据集实际发布/下载状态（决定微小目标切入点可否启动）；
  - MathWorks-St Andrews 编目 10.9TB vs Zenodo 公开 30.4GB（完整原始数据未核验）；
  - 各开源仓库持续维护状态。
- **立项后需自建/合作获取**：野外分层 FAR（按鸟群/电磁环境/距离）；≥10v10 自主协同实测；光纤 FPV 量化探测概率；国产系统独立评估。

## 10. 调研结论 → SkyFalcon 里程碑映射（仓库内规划注记）

- **M1/M1.5（端到端回放）**：单 EO/IR 源起步，真实数据回放用 Anti-UAV410（见 [datasets.md](datasets.md)）；航迹连续率口径对应 §2.5 野外航迹连续性问题的桌面级代理。
- **M2（多源融合）**：按 §3 角色分工引入雷达/RF/声学仿真源；时间异步与坐标对齐是验收依赖项（对应 §3 第 5 条 JRC 警告）；DroneRFc-MM 可作同步对齐参考。
- **M3（难例回传）**：难例来源优先鸟机鉴别（Halmstad 负样本、MathWorks-St Andrews 鸟类微多普勒）与干扰场景（DroneDetect 干扰子集）。
- **M4（野外化）**：假目标率 <10% 口径直接对应 §2.5 鸟群主导误差源与 IRS/INTERPOL 实测落差；评测用 Pd@R + FAR/hour（§7）。
- **M5+（反制建议）**：仅输出「建议」、执行留接口（§6 法规红线）；RL 方向参考残差 PPO 与开源底座（§4 清单）。

## 11. 参考资料速查（分组）

- **综述**：[Securing the Skies](https://arxiv.org/pdf/2504.11967) · [Sensors 2019](https://mdpi.com/1424-8220/19/22/4837) · [Drones 2024](https://mdpi.com/2504-446X/8/9/518) · [Remote Sensing 2024](https://mdpi.com/2072-4292/16/5/879)
- **野外实测/评估**：[IRS 2021 机场实测](https://ieeexplore.ieee.org/document/9466192) · [INTERPOL 2021](https://l.dedrone.com/hubfs/CUAS_Interpol_Low_Final.pdf) · [FAA 汇报](https://faa.gov/airports/resources/workshops/2024_national_consultants_workshop/presentations/arp-aas-consultants-forum-2024-uas-detection) · [DHS 采购工具](https://dhs.gov/sites/default/files/2025-12/25_1215_st_cuas_purchasing_tool.pdf) · [JRC](https://publications.jrc.ec.europa.eu/repository/bitstream/JRC140692/JRC140692_01.pdf) · [NATO STO SET-241](https://publications.sto.nato.int/publications/STO%20Meeting%20Proceedings/STO-MP-SET-241/MP-SET-241-9-3.pdf)
- **法规**：[中国 761 号令](https://www.gov.cn/gongbao/2023/issue_10586/202307/content_6893000.html) · [FCC 干扰器执法](https://fcc.gov/general/jammer-enforcement) · [6 CFR Part 124](https://ecfr.gov/current/title-6/chapter-I/part-124) · [UK ATM Act 2021](https://www.legislation.gov.uk/ukpga/2021/12/pdfs/ukpgaen_20210012_en.pdf) · [CRS R48477](https://congress.gov/crs_external_products/R/PDF/R48477/R48477.1.pdf)
- **战场/部署**：[Reuters](https://reuters.com/business/aerospace-defense/inside-ukraines-drive-defeat-dreaded-shahed-drone-2026-04-29) · [BBC Verify](https://bbc.com/news/articles/c330pxyvzzyo) · [KAS Monitor](https://kas.de/en/web/ukraine/ukraine-air-war-monitor/detail/-/content/ukraine-air-war-monitor-vol-xviii) · [ISW](https://understandingwar.org/backgrounder/russian-offensive-campaign-assessment-november-2-2026) · [澳陆军研究中心](https://researchcentre.army.gov.au/library/occasional-papers/drones-modern-warfare-2024-2026) · [RAND DEW TRL](https://rand.org/content/dam/rand/pubs/research_reports/RRA3800/RRA3833-7/RAND_RRA3833-7.pdf) · [Guardian 光纤 FPV](https://theguardian.com/world/2025/apr/23/they-cannot-be-jammed-fibre-optic-drones-pose-new-threat-in-ukraine) · [乌 MOD 拦截自动化](https://mod.gov.ua/en/news/next-generation-interceptors-ukrainian-drones-already-autonomously-take-down-shahed-type-ua-vs) · [DroneShield ASX 公告](https://announcements.asx.com.au/asxpdf/20260225/pdf/06wq71j5jq4dtc.pdf)
- **基准/数据集**：[Anti-UAV 挑战赛](https://anti-uav.github.io) · [CST Anti-UAV（ICCVW 2025）](https://openaccess.thecvf.com/content/ICCV2025W/Findings/papers/Xie_CST_Anti-UAV_A_Thermal_Infrared_Benchmark_for_Tiny_UAV_Tracking_ICCVW_2025_paper.pdf) · [DroneRF（Mendeley）](http://dx.doi.org/10.17632/f4c2b4n755.1) · [MathWorks-St Andrews（Zenodo）](https://zenodo.org/records/18553708) · [Halmstad（Zenodo）](https://zenodo.org/records/5500576) · [LSS（雷达学报）](https://radars.ac.cn/article/doi/10.12000/JR23142) · [SJTU 数据集索引](https://github.com/SJTU-WirelessAI-Lab/Low-Altitude-Dataset)
- **开源项目**：见第 4 节表（全部附 URL）。

---

> 本精简版由原报告一次性提炼生成（2026-12）；原报告后续更新不自动同步，重大分歧以原报告为准。
