# TDD：空情大屏（skyboard）

> v0.1（M0）。范围：`cloud/board/`——FastAPI + WebSocket + Canvas 单页。

## 1. 输入输出

- 输入：MQTT 订阅 `cloud/track` / `cloud/alert` / `cloud/heartbeat`。
- 输出：`http://localhost:3000` 单页（无框架，原生 HTML/JS/CSS）；WS `/ws` 推送。

## 2. 页面结构（单屏三区）

```
┌────────────────────────────────────────────────────┐
│ 顶栏：站点 · 心跳灯 · 统计（航迹数/告警数/延迟P95实时） │
├────────────────────────────────┬───────────────────┤
│                                │  告警列表（右侧）   │
│   Canvas 空情主视图             │  - level 色块      │
│   - 目标点+速度矢量+航迹尾迹     │  - track_id/时间   │
│   - 保护核心圈（分级色环）        │  - advice 文本     │
│   - 视场网格                    │                   │
├────────────────────────────────┴───────────────────┤
│ 底栏：事件流（track 创建/删除、alert 全history滚动）    │
└────────────────────────────────────────────────────┘
```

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

- 新连接先补放 ring buffer（30s 历史）再进实时流；
- 客户端按 `track_id` 维护航迹态，`last_update` > 2s 未更新则淡化，>5s 移除。

## 5. 延迟打点（评测口径采集点）

board 每收到一条 track 消息：`lag = wall_now - wall_of(ts)`（含 REPLAY_SPEED 修正，公式见 evaluation-baseline §1.3），打点进本地统计，`/stats` API 暴露 P50/P95/P99，供 e2e 测试拉取。

## 6. 失效模式

| 失效 | 行为 | 对策 |
|---|---|---|
| WS 断连 | 大屏冻结 | 客户端自动重连（1s 退避）+ 顶栏连接状态灯 |
| board 重启 | 历史丢失 | ring buffer 本来就只有 30s；事件流可接受重置（M1 无持久化要求） |
| 告警风暴 | 列表淹没 | 按航迹折叠 + level 过滤器 |

## 7. 与契约关系

消费 track/alert/heartbeat 三类消息（contracts-v1 §4/§5/§6）；不产生任何消息。
