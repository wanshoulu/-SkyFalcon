# AGENTS.md — SkyFalcon 工程约定

> 本文件约束仓库内所有 AI 代理与人类工程师的协作行为。冲突时优先级：法律法规 > 用户明确指令 > 本文件 > 既有代码风格。

## 0. 身份与使命

SkyFalcon（天隼）是端云协同的反无人机 AI 系统研究/开发平台。当前阶段：**M0 研发基座 + M1 桌面级端到端 POC**。

核心立场（来自调研结论，不可动摇）：
1. **感知做实，反制只留接口** —— 反制执行（干扰/诱骗/摧毁）不做、不集成、不留可直接触发的代码。反制决策只以「建议」输出，执行接口留给授权机构。
2. **野外鲁棒优先于受控精度** —— 不以受控环境 mAP 自我评价；评测一律用 Pd@R + FAR/hour + 航迹连续率口径。
3. **端云三闭环** —— 联合推理（边缘快筛+云端复核）、增量学习（难例回传→云端聚合→OTA 下发）、断网自治（本地闭环+恢复同步）。

## 1. 目录与归属

| 目录 | 域 | 语言/运行时 | 说明 |
|---|---|---|---|
| `docs/` | 文档 | Markdown | 研究报告、架构、TDD、路线图、风险、评测 |
| `edge/` | 隼脑 | Python 3.11+ | 传感器接入→检测→跟踪→MQTT 桥（回放模式） |
| `cloud/` | 云巢 | Python 3.11+ | MQTT 消费→Stone Soup 融合→态势发布→大屏 API |
| `sim/` | 仿真相 | Python 3.12 | 场景生成、数据集回放、指标计算 |
| `deploy/` | 交付 | compose/Dockerfile | 一键起全链路 |
| `tools/` | 脚手架 | 脚本 | 数据集转换、契约测试辅助 |
| `tests/` | 跨模块 | pytest | 端到端契约测试 |

## 2. 消息契约（M1 唯一真理源）

- Broker：EMQX，MQTT 5.0，`skyfalcon/testbed`。
- 边缘→云主题：`sf/{site}/edge/{sensor_id}/detect`（传感器级检测/跟踪帧）。
- 云→大屏主题：`sf/{site}/cloud/track`（融合航迹）、`sf/{site}/cloud/alert`（威胁告警）。
- Payload 契约详见 `docs/01-architecture/contracts-v1.md`，字段变更必须先改契约文档、再改代码、再补契约测试。
- 契约测试用 `tools/check_contracts.py` 校验（JSON Schema 级别）。

## 3. 分支与提交

- 主分支 `main`。功能分支 `feat/<scope>-<desc>`、修复分支 `fix/<desc>`。
- 提交信息格式：`<type>(<scope>): <subject>`，type ∈ {feat, fix, docs, chore, test, refactor}。示例：`feat(edge): boT-SORT tracking pipeline on replay`。
- M0/M1 阶段允许直接提交 `main`（单机研发，无协作者）。

## 4. 质量门禁

- Python：`ruff check .` 零告警；`pytest` 全绿才可提交。
- 文档：新增 `docs/` 文件必须在对应 README 索引里挂链接。
- 依赖：新增依赖需在 PR/提交说明里给理由，禁止引入 AGPL/GPL 许可污染（Stone Soup 是 MIT，OK；orecchino GPL、YOLOv12-BoT-SORT-ReID AGPL 需隔离，M1 不引入）。
- 所有量化声明（性能数字、对比结论）必须带出处；查不到出处就写「待验证」。

## 5. 里程碑纪律

- M1 验收口径（验收前不许私自放宽）：
  1. `docker compose up -d` 一键起全链路；
  2. 端到端延迟 P95 < 500ms（回放→大屏显示）；
  3. 航迹连续率 ≥ 80%（回放场景，单 EO/IR 源）；
  4. 契约测试全绿（JSON Schema 校验）。
- 验收以 `sim/metrics.py` 输出为准，跑在 `tests/test_e2e_m1.py` 里。
- 指标不达标时：先定位根因（见 docs/05-governance/risk-register.md 对应风险），再调参，不许直接改指标口径。

## 6. 数据与安全

- 数据集只放进 `.gitignore`d 目录（`data/`），仓库不提交任何视频帧。
- 数据集来源与许可在 `docs/00-research/datasets.md` 登记。
- 不得提交密钥/证书；`.env.example` 只放占位符。
- `761 号令` 红线：任何「反制执行」相关代码出现即拒绝合并。

## 7. AI 协作纪律

- 代理改动前先读对应模块 README 与契约文档。
- 不确定先问，不猜。特别是：评测口径、合规定位、依赖引入。
- 每个提交的提交信息要能让一个月后的你复现当时的决策。
- 报告交付物（deliver/）是另一个项目的产物，不进本仓库；研究综述以精简链接版入 `docs/00-research/`。
