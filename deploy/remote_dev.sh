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
    nohup "$@" >> "$LOG/$1.log" 2>&1 &
    echo $! > "$PID/$1.pid"
    echo "[start] $1 pid=$(cat "$PID/$1.pid")"
}

start() {
    mkdir -p "$LOG" "$PID"
    if alive "$PID/broker.pid"; then
        echo "[skip] broker 已在运行 pid=$(cat "$PID/broker.pid")"
    else
        spawn broker "$PY" tools/broker_standalone.py "$BROKER_PORT"
    fi
    sleep 1
    if alive "$PID/cloud.pid"; then
        echo "[skip] cloud 已在运行 pid=$(cat "$PID/cloud.pid")"
    else
        export SF_BROKER_PORT=$BROKER_PORT SF_BOARD_PORT=$BOARD_PORT
        export SF_REPLAY_SPEED=$SPEED SF_AUTH=off SF_OTA_HARD_MIN=999
        spawn cloud "$PY" -m cloud.main
    fi
    sleep 2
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
            pkill -TERM -P "$(cat "$PID/$name.pid")" 2>/dev/null  # 先杀子进程
            kill -TERM "$(cat "$PID/$name.pid")" 2>/dev/null
            echo "[stop] $name pid=$(cat "$PID/$name.pid")"
        else
            echo "[skip] $name 未运行"
        fi
        rm -f "$PID/$name.pid"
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
