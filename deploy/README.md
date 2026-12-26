# deploy 部署

M1 目标：`docker compose up -d` 一键拉起全链路。

| 服务 | 镜像 | 端口 | 职责 |
|---|---|---|---|
| emqx | emqx/emqx:5.x | 1883 / 8083 / 18083 | MQTT broker（dashboard 18083） |
| edge-node | 本地构建 | — | 隼脑管线（回放→检测→跟踪→发布） |
| cloud-fusion | 本地构建 | — | 云巢（融合→威胁→track/alert 发布） |
| skyboard | 本地构建 | 3000 | 空情大屏（HTTP/WS） |

当前状态：M0 骨架（compose 占位注释版）。M1 落 Dockerfile.edge / Dockerfile.cloud / Dockerfile.board 与正式 compose。
mosquitto fallback 以 compose profile 隔离（ADR-001 / risk R05）。
