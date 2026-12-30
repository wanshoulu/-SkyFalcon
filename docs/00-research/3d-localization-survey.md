# 三维空间建模（反无人机目标 3D 定位/测距/航迹）调研

> 2026-12-30 立项调研精简链接版。触发背景：M1.5 三维态势大屏（board 3d.html）目前高度为示意值，用户要求做真正的「三维空间建模」。本文回答：学术与开源界怎么做目标级 3D 感知，SkyFalcon 每条路线的成本与可验证性。所有量化声明带出处 URL。
>
> 口径说明：「三维空间建模」按反无人机领域惯例解读为**目标三维状态估计**（位置 x/y/z、距离、高度、速度、航迹），不含场景重建（SfM/点云建图）。若用户另有所指（空域体素建模/禁飞区三维模型），需重新对齐。

## 1. 技术路线全景

| 路线 | 原理 | 代表工作 | 关键数字 | 对 SkyFalcon 的硬件门槛 |
|---|---|---|---|---|
| A. 单目几何测距 | 针孔模型 Z = f·H_real/h_px（尺寸先验） | [Precise Localization (IEEE 9322358)](https://ieeexplore.ieee.org/document/9322358)、[Tello TT 实战 (CSDN)](https://blog.csdn.net/weixin_42526101/article/details/166696748) | 框高噪声倒数放大：bbox ±5px 在远距离造成 ~0.5m 距离跳动（CSDN 实测 1.8–3.2m 抖动） | 零硬件（需焦距先验） |
| B. 单目学习式深度 | CNN 从裁剪图+bbox 特征回归距离 | [AntiUAV3D/MonoUAV3D (arXiv 2612.18553)](https://arxiv.org/abs/2612.18553)、[DroneDAR (github)](https://github.com/iMaPLe-Lab/drone-distance-estimation) | MonoUAV3D：3D AP +9.83pt、定位误差 -1.91m；DroneDAR：ResNet18@220px，远距失效=bbox 噪声敏感 | 零硬件（需 3D GT 数据集） |
| C. 双目立体 | 基线 + 视差三角化 | [Stereo-Drone-Tracker (github, MIT)](https://github.com/Capstone-16/Stereo-Drone-Tracker) | 3D 误差 @20m（50cm 基线）±5%；Jetson ~27fps；遮挡后 ID 恢复 ≤2 帧 | 双相机 + 标定 |
| D. 多站 bearing 三角化 | 2+ 站点方位角/俯仰角求交 | [STT (arXiv 2310.15846)](https://arxiv.org/html/2310.15846v5)、[Bearing-Box 观测性增强 (arXiv 2601.06887)](https://arxiv.org/html/2601.06887)、[Delay-Aware Active Triangulation (arXiv 2607.05957)](https://arxiv.org/pdf/2607.05957.pdf) | 多智能体云台相机三角化 0.547±0.217m RMSE；延迟建模（检测+通信+控制，数十 ms 至秒级） | 2+ 光电站（软件先行可用 sim 验证） |
| E. 雷达+光电融合 | 雷达给距离、相机给方位 | [Cranfield Radar-Camera Fusion (MetroAeroSpace 2023)](https://dspace.lib.cranfield.ac.uk/server/api/core/bitstreams/3c3af8ab-7386-42dd-bb66-6b0ceb50db33/content) | 融合优于单雷达/单相机；雷达存在角度/高度盲区 | 雷达硬件 |
| F. LiDAR | 点云聚类 + 自适应滤波 | [AEKF LiDAR UAV Tracking (arXiv 2603.09783)](https://arxiv.org/pdf/2603.09783) | Livox Mid-360，RMSE 3D 2.8m（对比方法 5.5/13.0m） | LiDAR 硬件 |
| G. 声学阵列 | 谐波梳 + DOA | [CECT-3DAL (PMC13469902)](https://pmc.ncbi.nlm.nih.gov/articles/PMC13469902)、[DronRadar (github, ESP32-S3)](https://github.com/ipsec84/DronRadar) | 单声矢量传感器 3D DOA；DronRadar 实测 104.2m、输出 az+el、MQTT 上报（与本仓库 broker 架构同构） | 低成本节点（~百元级） |
| H. 事件相机 | 微秒级异步感知 | [ODD-SEC 旋转事件相机 (arXiv 2603.06265)](https://arxiv.org/html/2603.06265)、[综述 (arXiv 2508.04564)](https://arxiv.org/pdf/2508.04564) | 旋转平台 360° 水平覆盖 + 35° 上仰 bearing 估计 | 事件相机硬件 |

## 2. 核心机理摘录（决策相关）

- **单目深度的本质困难**（[AntiUAV3D 摘要](https://arxiv.org/abs/2612.18553)）：小目标、远距离、任意姿态无人机的深度估计仍然是公开难题——SOTA 也在 1.91m 级误差上改进。**任何单目方案都应带不确定度输出，不应伪装成精确值。**
- **bbox 噪声的倒数放大**（[Tello TT 实战](https://blog.csdn.net/weixin_42526101/article/details/166696748)）：距离 Z ∝ 1/h_px，检测框高度抖动直接放大为距离抖动；工程对策是中值滤波/KF 平滑，本仓库 edge 已有 KF 基础设施可复用。
- **bearing-only 的观测性**（[Bearing-Box (arXiv 2601.06887)](https://arxiv.org/html/2601.06887)）：纯方位观测深度弱可观测，经典滤波器可能不收敛甚至收敛到观测者自身位置；把 bbox 尺寸信息并入量测（bearing-box）可同时估计目标尺寸与位置。**这是单站视频可用的理论依据，也是多站三角化需要 ≥2 站的根因。**
- **多站延迟不可忽略**（[Delay-Aware Active Triangulation (arXiv 2607.05957)](https://arxiv.org/pdf/2607.05957.pdf)）：帧采集+检测+通信+控制的累计延迟从数十 ms 到秒级且非对称——本仓库 MQTT 链路的 timestamp 已带 epoch 秒字段，契约上具备延迟补偿的数据基础。
- **几何+残差的混合范式**（[MonoUAV3D](https://arxiv.org/abs/2612.18553)）：用预测的 3D 尺寸+姿态做透视投影得到几何深度，再用局部特征回归残差修正——纯几何（路线 A）与纯学习（路线 B）不是二选一，可分层组合。

## 3. 数据集与基准

| 数据集 | 3D 标注 | 模态 | 规模 | 出处 |
|---|---|---|---|---|
| [MMAUD](https://github.com/ntu-aris/MMAUD)（ICRA 2024） | ✅ Leica 毫米级 GT，3D 轨迹 | 立体视觉 + 2×LiDAR + mmWave 雷达 + 4×声学阵列 + 2×同步相机 | V1 Rooftop：Avata 19.7GB/396.3s、M300 14.4GB/428.7s；11 基线 + 5 方法开源（含 YOLOv8+geometry+Kalman 轨迹基线） | [arXiv 2402.03706](https://arxiv.org/abs/2402.03706) |
| [AntiUAV3D](https://arxiv.org/abs/2612.18553)（AAAI 2027） | ✅ 3D bbox（类别+位置+尺寸+姿态） | 单目 RGB | 154,480 真实帧 + 600,000 仿真帧，覆盖距离/尺度/姿态/天气 | arXiv 2612.18553 |
| Anti-UAV410（本仓库现有） | ❌ 仅 2D bbox | EO/IR 望远镜 | ~2K 段回放（640×512@25fps） | [datasets.md](datasets.md) |
| LRDDv3（DroneDAR 训练集） | ✅ 距离标签 | 单目长焦 | 长距离分级 | [github](https://github.com/iMaPLe-Lab/drone-distance-estimation) |

**结论：Anti-UAV410 无 3D GT，路线 B（学习式）无法在现有数据上训练或验证；路线 A 只能做「示意级」声明。唯一可本机闭环验证的 3D 路线是 sim 扩展（生成 3D 真值）。**

## 4. SkyFalcon 路线决策表

| 路线 | 内容 | 成本 | 可验证性 | 契约影响 |
|---|---|---|---|---|
| **R1 单目几何测距（演示级）** ✅ 已实施（2026-12-30，契约 v1.5 §4b/§4a：`est`/`pos_3d`/`geo.alt_m`，示意级声明入契约） | 契约 v1.3 track/alert 增加可选字段：`est_range_m`（尺寸先验针孔测距）、`est_az_deg/est_el_deg`（像素→方位俯仰）、`range_sigma_m`（不确定度传播）、`size_prior_m`（机型先验，默认值需声明）。edge 复用 KF 平滑；3D 大屏用真实估计值替换示意高度 | 1–2 天 | ❌ au410 无 3D GT、无焦距元数据（meta 实测只有 width/height/fps，2026-12-30 查证）→ 必须标「示意级」 | v1.3 新增可选字段（先改契约文档再改代码） |
| **R2 sim 多站三角化 + 3D 融合（M4 候选主体）** ✅ 已实施（2026-12-30，链路级 P95=2.299m / lag 15ms，验收表见 [../03-roadmap/milestones.md](../03-roadmap/milestones.md) R1/R2 小节） | sim 场景生成器扩展双站点（EO-01/EO-02，站址+内参已知）→ 各出像素观测；cloud 融合层 2×bearing 三角化 → 3D EKF（CV 模型）；sim 3D 真值算 P95 3D 误差；与 R12 融合向量化同批重构 | 3–5 天 | ✅ sim GT 全链可证 | v1.3 track 增 `pos_3d`（ENU/LLH）；传感器级消息已按 sensor_id 分主题，天然支持多站 |
| **R3 公开数据集复现（研究向）** | 下载 MMAUD/AntiUAV3D/LRDDv3，复现 YOLOv8+geometry+Kalman / MonoUAV3D / DroneDAR，登记 datasets.md；衔接 M3 难例闭环（深度误差大帧=难例） | 1–2 周 | ✅ 数据集自带 GT | 无（离线研究，不进主管线） |
| **R4 低成本声学节点（长线可选）** | [DronRadar](https://github.com/ipsec84/DronRadar) 同类 ESP32-S3+4×MEMS 节点：MQTT 上报 az/el+置信度，直接接入现有 broker 作为第三传感源（探测距离 104.2m 实测） | 硬件+数天 | ✅ 节点自带算法 | v1.4 声学传感消息（新 topic） |

## 5. 结论

1. **真正能落「三维空间建模」且本机可验证的最短路径是 R2**：sim 双站三角化 + 3D EKF，有真值、有指标、顺路解决 R12 融合性能债；R1 让 3D 大屏立刻从「示意高度」升级为「几何估计值（带 σ）」，两天内可见效但精度不可证，需诚实标注。
2. 学术前沿（[MonoUAV3D](https://arxiv.org/abs/2612.18553)）证实单目 3D 深度对远小目标是公开难题，任何单目输出必须带不确定度——与仓库「量化声明带出处」纪律一致。
3. 硬件侧最顺滑的增量是声学节点（MQTT 同构，[DronRadar](https://github.com/ipsec84/DronRadar) 已验证 104m 级探测），雷达/LiDAR/事件相机按预算另议。
4. 761 号令红线不受影响：全部路线均为感知/估计，反制仍只留接口。
