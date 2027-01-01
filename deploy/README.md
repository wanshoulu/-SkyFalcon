# deploy 部署

M1 目标：`docker compose up -d` 一键拉起全链路。

| 服务 | 镜像 | 端口 | 职责 |
|---|---|---|---|
| emqx | emqx/emqx:5.8 | 1883 / 18083 | MQTT 5.0 broker（dashboard 18083） |
| edge-node | 本地构建 | — | 隼脑管线（回放→检测→跟踪→发布） |
| cloud-fusion | 本地构建 | 8000 | 云巢（融合→威胁→大屏 API/页面一体） |

## 用法

```bash
cd deploy && docker compose up -d --build
```

- 回放为循环模式：`sf-edge` 回放完成后按 restart 策略自动重启（约
  2 分钟一轮）；`sf-cloud` 检测时间回跳自动重置回放会话，无需人工干预。
- 首次启动 edge 容器自动 prerender easy 场景（约 1-2 分钟，写容器内 `data/`）。
- 大屏：http://localhost:8000 （API：`/api/situation`、`/api/stream`）。
    MQTT 桥：`SF_BROKER_HOST=emqx`（compose 内网 DNS）。EMQX 控制台：http://localhost:18083（admin/public）。
- 回放速率：两服务 `SF_REPLAY_SPEED=0.5`（开发机 BlobDetector ~56ms/帧 > 40ms 实时预算，0.5x 稳态；两边必须同值，否则 lag 口径失真）。

依赖锁定见 `requirements-m1.txt`（amqtt/paho-mqtt/fastapi/uvicorn/numpy/scipy，
全部 MIT/BSD/EPL 类宽松许可）；测试依赖见 `requirements-dev.txt`（pytest/httpx）。
mosquitto fallback 以 compose profile 隔离（ADR-001 / risk R05），M1 未启用。

## 远端开发部署（Linux 服务器，venv 直跑）

目标：开发机资源不足时，把演示栈与单测搬到远端服务器迭代。
代码经 bare repo + post-receive hook 同步（`git push deploy main` 即部署），
与本地演示栈同构、与 compose 生产口径解耦。

一次性初始化（服务器 IP 以 192.144.137.185 为例）：

```bash
# 1) bare repo + 自动 checkout hook（work tree = ~/skyfalcon）
ssh ubuntu@192.144.137.185 \
  'mkdir -p ~/skyfalcon ~/skyfalcon.git && git init --bare -b main ~/skyfalcon.git && \
   printf "#!/bin/bash\nGIT_WORK_TREE=/home/ubuntu/skyfalcon git checkout -f main\n" \
   > ~/skyfalcon.git/hooks/post-receive && chmod +x ~/skyfalcon.git/hooks/post-receive'

# 2) 代码同步（本地仓库执行）
git remote add deploy ubuntu@192.144.137.185:skyfalcon.git
git push deploy main

# 3) venv + 依赖（Python 3.12 实测 140 单测全绿）
ssh ubuntu@192.144.137.185 'python3 -m venv ~/skyfalcon/.venv && \
  ~/skyfalcon/.venv/bin/pip install -i https://pypi.tuna.tsinghua.edu.cn/simple \
  -r ~/skyfalcon/requirements-m1.txt -r ~/skyfalcon/requirements-dev.txt'

# 4) Cesium vendor（gitignore，~22MB 一次性上传；改 HTML/JS 无需重传）
tar -czf vendor.tgz -C cloud/board/static vendor
scp vendor.tgz ubuntu@192.144.137.185:/tmp/ && rm vendor.tgz
ssh ubuntu@192.144.137.185 'tar -xzf /tmp/vendor.tgz -C ~/skyfalcon/cloud/board/static'
```

日常迭代：本地改码 → 单测绿 → `git push deploy main` → 服务器
`deploy/remote_dev.sh restart`（改 Python 需重启；改 HTML 免重启）。

远端跑全量 pytest 前先 `remote_dev.sh stop`：e2e 固定端口 18871/8308
与演示栈相同，栈在跑时 e2e 会「复用」演示 broker/cloud 出现串扰假失败。

开机自启（可选，服务器重启后栈自动拉起）：

```bash
ssh ubuntu@192.144.137.185 '(crontab -l 2>/dev/null | grep -v remote_dev; \
  echo "@reboot /home/ubuntu/skyfalcon/deploy/remote_dev.sh start >> /home/ubuntu/skyfalcon/data/logs/reboot.log 2>&1") | crontab -'
```

演示栈（与 `tools/demo_board.ps1` 同构，`SF_AUTH=off` 演示口径）：
`deploy/remote_dev.sh start`。大屏访问三选一：

- **Tailscale 直连（推荐，零公网暴露）**：两端加入同一 tailnet 后开
  `http://<ts-ip>:8308/3d.html`。注意本机系统代理可能拦 100.64/10 网段
  （症状 502），浏览器设 NO_PROXY 直连即可（实测 Firefox 关代理通过）。
- SSH 隧道：`ssh -L 8308:127.0.0.1:8308 ubuntu@<host>` 后开
  `http://127.0.0.1:8308/3d.html`。
- 公网直连：云安全组放行 8308/TCP 后 `http://<公网IP>:8308/3d.html`
  （`SF_AUTH=off` 演示口径勿做长期公网暴露，需暴露时改 `SF_AUTH=on`）。

broker 仅绑 127.0.0.1 不对公网暴露；服务器重启后栈不自动拉起（手动 `start`）。
日志 `data/logs/`、PID `data/pids/`（均在 gitignore data/ 下，不污染 work tree）。

## M3：边云闭环相关

- `sf-edge` 容器挂 `sf-edge-data` 卷（`SF_EDGE_STATE_DIR=/app/data`）：
  断网 journal（`journal.jsonl`）与 OTA 参数（`params.json`）持久化于此，
  容器重启不丢断网缓冲（零丢失口径的前提）。
- `sf-cloud` 容器挂 `sf-cloud-data` 卷，OTA 状态 `SF_OTA_STATE=/app/data/ota_state.json`
  持久化；`SF_OTA_HARD_MIN=3` 控制难例触发寻优门槛。
- 云端 OTA 寻优需要 `SF_DATA_PREFIX` 指向可读场景（`_meta.json`/`_c*.npy`/`_truth.npy`）。
  POC 演示：`docker cp data/scenario_m3_c0.npy ...` 或在容器内预渲染后设置；
  未设置时 OTA 寻优禁用（detect 链路不受影响）——生产口径由 M4 野外数据接入。
- 演示 OTA 全闭环（本机 pytest 口径）：`pytest tests/test_e2e_m3.py -q`。
