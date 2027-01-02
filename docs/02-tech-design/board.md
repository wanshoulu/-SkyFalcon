# TDD：空情大屏（skyboard）

> v0.1（M0）。范围：`cloud/board/`——FastAPI + WebSocket + Canvas 单页。

## 1. 输入输出

- 输入：MQTT 订阅 `cloud/track` / `cloud/alert` / `cloud/heartbeat`。
- 输出：`http://localhost:3000` 单页（无框架，原生 HTML/JS/CSS）；WS `/ws` 推送。

## 2. 页面结构（单屏三区）

```
┌─────────────────────────────────────────────────────────┐
│ 顶栏：站点 · 心跳灯 · 统计（航迹数/告警数/延迟P95实时）      │
├─────────────────────────────────────────────────────────┤
│ 态势状态条：数据源 · 帧数 · fps · 回放倍率 · 数据集时间/墙钟 │
├─────────────────────────────────┬───────────────────────┤
│                                 │ 右栏 Tab：威胁告警/OTA闭环│
│   Canvas 空情主视图              │ - 告警：level 色块+      │
│   - 目标点+速度矢量+航迹尾迹      │   track_id/时间/advice  │
│   - 保护核心圈（分级色环）         │   未复核高等级脉冲+     │
│   - 视场网格                     │   🔔声音提示（可开关）   │
│                                 │ - OTA闭环：版本/部署参数/ │
│                                 │   难例/寻优结果/边缘回执  │
├─────────────────────────────────┴───────────────────────┤
│ 底栏：事件流（track 创建/删除、alert 全history滚动）         │
└─────────────────────────────────────────────────────────┘
```

右栏 Tab 化与声音告警为 G 决策闭环交付（ISA-101 分层显示：告警区与 OTA 诊断面板分离；ISA-18.2 可听告警+可消音+未确认视觉强调）。3D 视图（3d.html）同步声音开关。态势状态条为 G #13 交付：`/api/situation` 增 `meta`（board 内部 API 扩展，非 MQTT 契约变更）——数据源=SF_DATA_PREFIX、帧数/fps=detect 消费口径（cloud 主循环 1Hz 心跳经 `app.state.update_meta` 注入）、回放倍率=数据集时间推进率 EMA 推导值（不信任 SF_REPLAY_SPEED 声明值，自愈 edge/cloud 配置不一致）、数据集时间与墙钟并排（告警 ts 是数据集时间轴，并排后值班员直接可读偏差）。board 独立跑（无 cloud）meta 全 None → 前端降级显示 —。

## 3. 技术决策

- **不引入 ThingsBoard / Grafana**（M1）：反制场景需要定制空情视图（速度矢量、威胁色环、告警-航迹联动），Grafana 时序面板表达不了；ThingsBoard Edge 4.4+ BUSL 许可受限。自研 <300 行 JS。（ADR-005）
- **Canvas 而非 SVG**：目标 ≤10 个，Canvas 简单且 60fps 无压力；
- **WS 广播**：board 进程内部把 MQTT 消息直接转发给全部 WS 连接（不做服务端聚合，M1 客户端 ≤3）。
- **登录与鉴权（M1.5）**：HMAC 自签 cookie 会话（`sf_session`，12h）+ scrypt 口令散列，`/api/*` 与 SSE 需登录，`SF_AUTH=off` 可旁路（CI/e2e 用）；登录页视觉对齐 Ontology-plus 浅色设计语言（白底 + NVIDIA 绿主按钮，2026-12-27 按其真实截图像素实测修正）。详见 [ADR-006](../01-architecture/adr/ADR-006-board-auth.md)。

## 4. 数据流

```
EMQX ──MQTT──▶ board sub 线程 ──queue──▶ WS broadcaster ──▶ 浏览器
                    │                          │
                    └── ring buffer（最近 30s）  └── 延迟打点（收发时差进 P95 统计）
```

- 新连接先补放 ring buffer（30s 历史）再进实时流，补放帧带 `replay: true` 标记（board 内部 SSE 协议向后兼容扩展，G 决策闭环）：前端声音告警只响实时帧——多屏/断线重连只补状态不重复鸣响；
- 客户端按 `track_id` 维护航迹态，`last_update` > 2s 未更新则淡化，>5s 移除。

## 5. 延迟打点（评测口径采集点）

board 每收到一条 track 消息：`lag = wall_now - wall_of(ts)`（含 REPLAY_SPEED 修正，公式见 evaluation-baseline §1.3），打点进本地统计，`/stats` API 暴露 P50/P95/P99，供 e2e 测试拉取。

## 6. 失效模式

| 失效 | 行为 | 对策 |
|---|---|---|
| WS 断连 | 大屏冻结 | 客户端自动重连（1s 退避）+ 顶栏连接状态灯 |
| board 重启 | 历史丢失 | ring buffer 本来就只有 30s；事件流可接受重置（M1 无持久化要求） |
| 告警风暴 | 列表淹没 | 按航迹折叠 + level 过滤器 |

## 7. 三维态势视图（`3d.html`，2026-12-29）

- **选型：CesiumJS 1.148（本地 vendor，不自建 3D、不用 Cesium ion 云）**。调研结论（2026-12-29）：候选为 Three.js（自由但空情地基全要自砌）、Cesium（自带 WGS84 椭球/经纬度/地形/时间轴）、MapLibre GL（3D 建筑强但倾斜视角弱）、deck.gl（大点云好但场景语义弱）。反制场景需要「经纬度站得住 + 传感器视锥 + 航迹时间回放」，Cesium 地理语义最对口；Three.js 需自建坐标系反而违背坐标诚实原则。许可证 Apache-2.0（OK），但默认构建会连 Cesium ion 云——已用 `creditContainer` 去版权条 + 全 vendor 本地化 + 无 ion token，**零外连**（netlog 验证仅请求 127.0.0.1）。
- **坐标诚实**：真实传感器数据无海拔/经纬度，edge/回放帧是像素坐标（480×270）+ z=0 平面。3D 视图不虚构海拔——把像素域线性映射到站点局部平面（ENU 风格），飞行高度展示为「检测像素面积→示意高度」（文档明示这是示意，非测量值）。`3d.html` 顶部 HUD 有数据诚实标注。
- **部署形态**：`cloud/board/static/vendor/cesium/`（约 21MB，`.gitignore`d，`tools/fetch_cesium.py` 一键拉取校验）+ `static/3d.html` + server 挂 `/static`、`/vendor`、`/3d.html` 三路由（鉴权同 `/`）。`index.html` 页头可切换战术/三维两视图。
- **验证方法**：Chrome headless `--screenshot`（30s 超时等 Cesium JS 全载）+ PIL 像素分析（网格灰线/站点绿/告警红/琥珀计数）替代 vision API（外部限速时）；netlog `URL_REQUEST_START_JOB` 确认零外连。
- **已知限制**：headless 截图需 30s（5.8MB 主 JS + 慢本地 loopback，疑似 uvicorn 事件循环忙，e2e 场景无此问题）；SSE 长连接页禁用 `--virtual-time-budget`（死锁）。
- **三维 geofence（E，2027-01-01）**：立体警戒空域 = 分档嵌套圆柱（critical 0.15R 红 / high 0.35R 琥珀 / medium 0.60R 绿，俯视=同心环、侧视=体积——业界 protected volume 口径；椭圆 `extrudedHeight` 拉伸，底/顶高程随 D2-a 地形采样）。几何真值从 `GET /api/geometry` 下发（board 内部 API，非 MQTT 契约——`/api/ota` 同款 `app.state` 注入 + 503 兜底）：tier 阈值直引 `assess.py` DIST 常量、ceil_m = 低空判据 50m——**展示与判据同源**（`SF_CORE_POINTS`/`SF_VIEW_RADIUS` 部署覆盖后两视图自动同步）；503/离线回退 sim 几何。图例明示「50m 以上按平面距离轴评估」（低空判据带 ≠ 上方不管）。2D 视图同步兑现 §2 的「保护核心圈（分级色环）」设计承诺（像素域半径与距离轴同口径）。判据层距离轴 3D 化（含 u 的 3D 距离）为后置拍板项（RULESET v2.2 候选——2D 轨无 u，评估口径分裂须先拍板）。

## 8. 与契约关系

消费 track/alert/heartbeat 三类消息（contracts-v1 §4/§5/§6）；不产生任何 MQTT 消息（人在回路动作走进程内 API + board 内部 SSE 协议，见 §9——契约 v1 主题与 alert schema 零改动，`advice_payload` 恒 null 保持）。

## 9. 人在回路（HITL，M5 v1，2027-01-01）

- **业界基准**（2027-01-01 调研）：ISA-18.2 / IEC 62682（GB/T 41261）告警状态机（未确认→ACKED，确认记录操作员+时间）；ICAO《Protection of Civil Aviation Infrastructure Against Unmanned Aircraft》分级响应协议 + 明确升级阈值；DoD Directive 3000.09 / EU AI Act Art.14 人工监督须可覆盖/改判（防自动化偏见）。
- **审批-授权-执行分离**（AGENTS.md §0 红线的落地形态）：
  - **审批（系统内）**：值班员（ADR-006 登录身份；`SF_AUTH=off` 时记 `anonymous`）对告警复核——`POST /api/alerts/{alert_id}/action`，action ∈ `ack`（已复核）/ `dismiss`（误报改判，与 ack 可互相修正）/ `escalate`（升级移交，**终态**）；
  - **授权 + 执行（系统外）**：escalate 后 `GET /api/alerts/{alert_id}/package` 生成移交包（纯文本：告警证据 + 升级时刻航迹快照 + 系统建议 + 免责声明），值班员**线下**转交授权机构（电话/传真/复制）——系统不向任何方向自动发送；处置决定与执行永远在系统外。
- **审计**：`data/hitl-audit.jsonl`（`SF_HITL_LOG` 覆盖）append-only 每动作一行（ts/user/alert_id/track_id/level/action/note[+snapshot]）；内存 review 就地标注到 alerts deque 条目上（随 100 条窗口滚动），审计为持久真值。改判全留痕。
- **合规守卫**：移交包与 advice 同黑名单口径（`FORBIDDEN_ADVICE_KEYWORDS` 运行时 assert + 测试双保险，risk-register R01）；移交包不含任何执行参数。
- **多屏同步**：SSE 新增 board 内部消息类型 `alert_status`（非契约 MQTT 主题）——动作实时广播，经 30s history 窗口补放，断线重连一致。
- **已知限制（M1 POC）**：board 重启后内存 review 复位（审计 JSONL 保留）；EU AI Act Art.14(5) 双人复核为特定高风险场景要求（M5+ 再评估）；审计先行于状态变更（审计写失败则动作整体失败，不留未审计状态）。
