#!/bin/bash
# SkyFalcon 远端开发/演示栈（Linux 服务器）一键启停。
# 用法：deploy/remote_dev.sh {start|stop|status|restart}
#
# 拓扑与本地 tools/demo_board.ps1 同构（演示口径，SF_AUTH=off）：
#   broker(127.0.0.1:18871, amqtt) → cloud.main(0.0.0.0:8308 大屏) ← stereo_node 循环喂流
# 日志：data/logs/{broker,cloud,feed}.log（gitignore，不入库）
# PID：  data/pids/。服务器重启后进程不自动拉起（POC 口径，手动 start）。
# 迭代：本地单测绿 → git push deploy main → 本脚本 restart（改 Python 需重启，
#       改 HTML 由 FileResponse 每请求读盘，免重启）。
set -u
cd "$(dirname "$0")/.."
ROOT="$PWD"
PY="$ROOT/.venv/bin/python"
BROKER_PORT=18871
BOARD_PORT=8308
SPEED=4.0
LOG="$ROOT/data/logs"
PID="$ROOT/data/pids"

alive() {  # alive <pidfile>
    [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null
}

spawn() {  # spawn <name> <cmd...>  —— nohup 后台 + 记 pid
    local name=$1; shift
    nohup "$@" >> "$LOG/$name.log" 2>&1 &
    echo $! > "$PID/$name.pid"
    echo "[start] $name pid=$(cat "$PID/$name.pid")"
}

wait_tcp() {  # wait_tcp <port> [timeout_s] —— 端口就绪轮询（/dev/tcp）
    local port=$1 t=${2:-10} i=0
    while [ $i -lt $((t * 10)) ]; do
        if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
            exec 3>&- 3<&-; return 0
        fi
        sleep 0.1; i=$((i + 1))
    done
    return 1
}

wait_http() {  # wait_http <url> [timeout_s] —— HTTP 就绪轮询
    local url=$1 t=${2:-15} i=0
    while [ $i -lt $((t * 10)) ]; do
        if curl -s -m 2 "$url" >/dev/null 2>&1; then return 0; fi
        sleep 0.1; i=$((i + 1))
    done
    return 1
}

rotate_logs() {  # 单日志 >10MB 轮转保留一代（feed.log ~5.6MB/天，不轮转月增 170MB）
    local f
    for f in "$LOG"/*.log; do
        [ -f "$f" ] || continue
        if [ "$(stat -c%s "$f")" -gt $((10 * 1024 * 1024)) ]; then
            mv "$f" "$f.old"
            echo "[log] $(basename "$f") 超过 10MB，已轮转为 *.old"
        fi
    done
}

start() {
    mkdir -p "$LOG" "$PID"
    rotate_logs
    if alive "$PID/broker.pid"; then
        echo "[skip] broker 已在运行 pid=$(cat "$PID/broker.pid")"
    else
        spawn broker "$PY" tools/broker_standalone.py "$BROKER_PORT"
        wait_tcp "$BROKER_PORT" || { echo "[fail] broker 端口 $BROKER_PORT 未就绪（看 $LOG/broker.log）"; exit 1; }
    fi
    if alive "$PID/cloud.pid"; then
        echo "[skip] cloud 已在运行 pid=$(cat "$PID/cloud.pid")"
    else
        export SF_BROKER_PORT=$BROKER_PORT SF_BOARD_PORT=$BOARD_PORT
        export SF_REPLAY_SPEED=$SPEED SF_AUTH=off SF_OTA_HARD_MIN=999
        spawn cloud "$PY" -m cloud.main
        wait_http "http://127.0.0.1:$BOARD_PORT/api/health" \
            || { echo "[fail] cloud 健康检查未过（看 $LOG/cloud.log）"; exit 1; }
    fi
    if alive "$PID/feed.pid"; then
        echo "[skip] feed 已在运行 pid=$(cat "$PID/feed.pid")"
    else
        # 一轮放完 0.5s 后自动重启（与本地 edge_loop.ps1 同构）
        spawn feed bash -c \
            "while true; do '$PY' -m edge.stereo_node --port $BROKER_PORT --speed $SPEED; sleep 0.5; done"
    fi
    echo "[board] http://<server>:$BOARD_PORT/3d.html (改 <server> 为本机公网 IP)"
}

stop() {
    for name in feed cloud broker; do
        if alive "$PID/$name.pid"; then
            pid=$(cat "$PID/$name.pid")
            pkill -TERM -P "$pid" 2>/dev/null  # 先杀子进程
            kill -TERM "$pid" 2>/dev/null
            i=0
            while alive "$PID/$name.pid" && [ $i -lt 5 ]; do
                sleep 1; i=$((i + 1))
            done
            if alive "$PID/$name.pid"; then
                # 2027-01-01 远端事故：asyncio 卡死的 cloud 进程 TERM 杀不
                # 死 → 残留占 8308（假性升级）且拖垮 broker 路由 → KILL 兜底
                pkill -KILL -P "$pid" 2>/dev/null
                kill -KILL "$pid" 2>/dev/null
                sleep 1
                echo "[stop] $name pid=$pid TERM 无效，已 KILL 强杀"
            else
                echo "[stop] $name pid=$pid"
            fi
        else
            echo "[skip] $name 未运行"
        fi
        rm -f "$PID/$name.pid"
    done
    # 残留兜底：pid 文件之外的孤儿进程（事故复发根因——卡死进程 TERM 杀不
    # 死，pid 文件被 rm 后成孤儿，仍占 8308 使健康检查打到旧代码上）
    for pat in cloud.main stereo_node broker_standalone; do
        if pgrep -f "$pat" >/dev/null 2>&1; then
            pkill -KILL -f "$pat" 2>/dev/null
            sleep 1
            echo "[stop] 残留 $pat 已强杀"
        fi
    done
}

status() {
    for name in broker cloud feed; do
        if alive "$PID/$name.pid"; then
            echo "[up]   $name pid=$(cat "$PID/$name.pid")"
        else
            echo "[down] $name"
        fi
    done
    if curl -s -m 3 "http://127.0.0.1:$BOARD_PORT/api/health" >/dev/null; then
        echo "[up]   board http://127.0.0.1:$BOARD_PORT/api/health"
    else
        echo "[down] board :$BOARD_PORT"
    fi
}

case "${1:-}" in
    start) start ;;
    stop) stop ;;
    restart) stop; sleep 1; start ;;
    status) status ;;
    *) echo "用法: $0 {start|stop|status|restart}"; exit 1 ;;
esac
