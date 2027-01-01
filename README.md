# SkyFalcon · 天隼

**端云协同的反无人机 AI 系统** —— 边缘实时感知，云端融合指挥，人在回路反制。

[![Status](https://img.shields.io/badge/status-M3.5%203D%20situation-brightgreen)]() [![Tests](https://img.shields.io/badge/tests-141%20passed-brightgreen)]() [![License](https://img.shields.io/badge/license-TBD-yellow)]()

> 野外鲁棒的无人机探测・跟踪・威胁评估・任务链编排。
> 感知做实，反制只留授权接口。

---

## 这是什么

天隼（SkyFalcon）是一套针对无人机入侵的端云协同 AI 系统研究/开发平台：

```
                 ┌──────────────────────────────────────────────┐
                 │            云巢 · Cloud (云控中枢)             │
                 │   多源融合跟踪(Stone Soup) · 威胁评估 · 任务编排  │
                 │   增量学习闭环 · 指挥大屏 · 态势回放             │
                 └──────────────▲───────────────▲───────────────┘
                                │ MQTT/EMQX (TLS, 双向认证)
                                │ 断网自治 · 本地闭环 · 恢复同步
      ┌─────────────────────────┴─────────────┬─┴──────────────────┐
      │      隼眼 · 传感器接入层                 │   隼脑 · 边缘推理     │
      │  RF 扫描 · 雷达 · EO/IR · 声学 · RemoteID│  检测/分类/跟踪      │
      └─────────────────────────────────────────┴────────────────────┘
```

- **问题**：单一传感器已被 NATO STO / FAA 证伪；野外部署中受控环境 mAP 98.8% 的检测器实际假目标率 >50%、航迹连续率 <50%。感知红海，野外鲁棒是结构性缺口，端云协同是解法。
- **路线**：分层多模态（RF 预警→雷达搜索→EO/IR 确认→声学补盲）× 端云三闭环（联合推理 / 增量学习 / 断网自治）。
- **合规**：反制执行（干扰/诱骗/摧毁）不做、只做接口。中国《761 号令》等各国法规下反制设备限军警及授权单位。

## 仓库结构

```
skyfalcon/
├── docs/
│   ├── 00-research/        # 调研报告与文献笔记（evidence trail）
│   ├── 01-architecture/    # 架构总览、组件契约、ADR
│   ├── 02-tech-design/     # 技术设计文档（TDD 按域）
│   ├── 03-roadmap/         # 里程碑与验收口径
│   ├── 04-quality/         # 评测基线
│   └── 05-governance/      # 风险登记簿
├── edge/                   # 隼脑：边缘推理运行时（sensor hub → inference → track → MQTT 桥）
├── cloud/                  # 云巢：融合跟踪 / 威胁评估 / 指挥编排 / 大屏（CesiumJS 3D 态势）
├── sim/                    # 仿真与数据回放（场景生成、场景回放、评测）
├── deploy/                 # docker compose / 远端服务器部署（venv + git push 同步）
├── tools/                  # 脚手架、数据集转换、契约测试
└── tests/                  # 跨模块端到端测试（141 项全绿）
```

## 快速开始

```bash
# 依赖（Python ≥3.11）
python -m venv .venv
.venv/bin/pip install -r requirements-m1.txt -r requirements-dev.txt
pytest tests -q                # 141 项全绿（含 5 条 e2e）

# 方式 A · Docker Compose 全链路（EMQX + 边缘回放 + 云端融合）
cd deploy && docker compose up -d --build
# 大屏 http://localhost:8000（API：/api/situation、/api/stream）

# 方式 B · 本地直跑（Windows 开发调试）
powershell -ExecutionPolicy Bypass -File tools/demo_board.ps1
# 大屏 http://127.0.0.1:8300/；3D 态势 http://127.0.0.1:8300/3d.html

# 方式 C · 远端 Linux 服务器部署（详见 deploy/README.md）
git push deploy main && ssh <host> skyfalcon/deploy/remote_dev.sh restart
```

CesiumJS vendor（3D 态势视图，~22MB，gitignore）按需拉取：`tools/fetch_cesium.ps1`。

## 里程碑

| 里程碑 | 内容 | 验收 | 状态 |
|---|---|---|---|
| **M0** 研发基座 | 文档/骨架/路线图/评测口径 | 仓库自洽，CI 绿 | ✅ |
| **M1** 桌面级 POC | 数据集回放端到端链路 | compose 一键起，端到端延迟 P95 < 500ms | ✅ |
| **M2** 多源融合 | +雷达/RF/声学接入，多源关联 | 多传感器场景航迹连续率 ≥ 90% | ✅ |
| **M3** 边云闭环 | 联合推理 + 难例回传 + 模型 OTA | 注入难例后检测指标回升（e2e 全绿） | ✅ |
| **M3.5** 三维态势 | CesiumJS 3D 大屏：真实影像/地形、双站 3D 定位、地形通视分析 | 浏览器实测零错误、航迹实时 | ✅ |
| **M4** 野外化 | 真实场地部署、分层评测基准 | 野外假目标率 < 10% | 🔬 进行中 |
| **M5+** 任务链 | 威胁分级→反制建议→人在回路 | 全链路可审计 | 📋 |

## 评测口径（对齐 DHS 建议口径）

- **探测性能**：给定距离的探测概率 Pd@R + 每小时误报数 FAR/hour，不用受控环境 mAP 或战场数字自我评价。
- **跟踪质量**：航迹连续率、航迹跳变数、航迹断裂恢复时间。
- **端云链路**：端到端延迟 P95、断网自治时长、恢复同步完整性。

## 文档入口

- [研究综述](docs/00-research/anti-uav-research-report.md) — 领域全景、数据集、开源项目、法规边界
- [架构总览](docs/01-architecture/architecture-overview.md)
- [技术设计](docs/02-tech-design/README.md) — 分域 TDD 目录（[3D 大屏](docs/02-tech-design/board.md)）
- [路线图与验收](docs/03-roadmap/milestones.md)
- [风险登记簿](docs/05-governance/risk-register.md)
- [评测口径](docs/04-quality/evaluation-baseline.md)
- [部署](deploy/README.md) — docker compose / 远端 Linux 服务器（git push 同步）

## 合规与伦理

本仓库是研究与工程平台，**不包含、不集成任何反制执行能力**（干扰、诱骗、夺取控制、动能摧毁）。反制决策仅以建议形式输出，执行接口预留给授权机构/军警系统。详见 [风险登记簿](docs/05-governance/risk-register.md)。

## 联系

内部研究项目。代号 "天隼/SkyFalcon"；商用前需商标检索（英文 SkyFalcon 有 Certo Aerospace 货运无人机原型重名）。

---
*天隼已起飞。巢已筑，隼将至。*
