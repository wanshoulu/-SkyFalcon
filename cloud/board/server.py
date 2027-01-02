"""空情大屏服务。设计：docs/02-tech-design/board.md；选型：ADR-005/006。

FastAPI + SSE（M1 简化：WebSocket → SSE，语义等价）+ Canvas（前端）。
登录与 API/SSE 鉴权：HMAC cookie 会话（ADR-006），SF_AUTH=off 可旁路。
M3：/api/ota 暴露 OTA 闭环状态（快照由 cloud.main 注入 app.state）。
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections import deque
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    PlainTextResponse,
    RedirectResponse,
    StreamingResponse,
)

from cloud.board import auth, hitl

RING_BUFFER_SECONDS = 30  # 新连接补放历史窗口（board.md §4）
STALE_FADE_S = 2.0        # last_update 超时淡化
STALE_REMOVE_S = 5.0      # 超时移除
TRACK_STALE_S = 3.0       # ingest 惰性收割阈值（数据集时间轴秒）


def build_stats(lag_samples: list[float]) -> dict[str, float]:
    """延迟统计（P50/P95/P99）。评测口径采集点（board.md §5）。纯函数。"""
    if not lag_samples:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0, "n": 0}
    import math

    def pct(p: float) -> float:
        ordered = sorted(lag_samples)
        k = max(0, math.ceil(p / 100.0 * len(ordered)) - 1)
        return ordered[k]

    return {"p50": pct(50), "p95": pct(95), "p99": pct(99), "n": len(lag_samples)}


def create_app() -> FastAPI:
    """工厂：每次测试/部署独立实例（避免模块级全局状态）。"""
    app = FastAPI(title="SkyFalcon Cloud Board", version="0.1.0")
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"],
        allow_headers=["*"])

    auth_enabled = os.environ.get("SF_AUTH", "on").lower() != "off"

    state: dict[str, Any] = {
        "tracks": {},          # track_id → track payload（最新）
        "alerts": deque(maxlen=100),  # 最近告警列表（/api/alerts 用）
        "alert_total": 0,      # 累计告警真值（deque maxlen 只截列表，不作计数）
        "lag_samples": [],     # (recv_wallclock, msg_ts) 对
        "history": deque(),    # (recv_wall, msg) 环形窗口 → SSE 补放（board.md §4）
        "subs": [],            # asyncio.Queue 列表
        # 态势状态条（G #13）：数据源/帧数/fps/回放倍率/数据集时间。
        # 值由 cloud 主循环心跳注入（update_meta）；独立跑 board
        # （无 cloud）时保持 None → 前端降级显示 —
        "meta": {"source": None, "frames": None, "fps": None,
                 "speed_est": None, "data_ts": None},
    }
    lock = asyncio.Lock()

    # ── 鉴权（ADR-006）──────────────────────────────────

    def require_user(request: Request) -> str:
        """未登录抛 401；SF_AUTH=off 旁路（返回 anonymous）。"""
        if not auth_enabled:
            return "anonymous"
        user = auth.verify_cookie(request.cookies.get(auth.COOKIE_NAME))
        if user is None:
            raise HTTPException(status_code=401, detail="未登录或会话过期")
        return user

    @app.post("/api/login")
    async def login(body: dict[str, str], response: Response) -> dict[str, str]:
        username = (body.get("username") or "").strip()
        password = body.get("password") or ""
        users = auth.load_users()
        record = users.get(username)
        if record is None or not auth.verify_password(password, record.get("password", "")):
            raise HTTPException(status_code=401, detail="用户名或密码错误")
        cookie = auth.issue_cookie(username)
        response.set_cookie(
            auth.COOKIE_NAME, cookie,
            max_age=auth.SESSION_TTL_S, httponly=True, samesite="lax")
        return {"user": username}

    @app.post("/api/logout")
    async def logout() -> Response:
        # 显式构造并返回同一个 Response，确保 Set-Cookie 删除头送达客户端
        resp = Response(status_code=204)
        resp.delete_cookie(auth.COOKIE_NAME)
        return resp

    @app.get("/api/session")
    async def session_info(request: Request) -> dict[str, Any]:
        if auth_enabled:
            user = auth.verify_cookie(request.cookies.get(auth.COOKIE_NAME))
            if user is None:
                raise HTTPException(status_code=401, detail="未登录")
        else:
            user = "anonymous"
        return {"user": user, "auth_enabled": auth_enabled}

    def _history_push(msg: dict[str, Any]) -> None:
        """环形窗口维护（board.md §4，需持 lock 调用）。

        ingest 与人在回路状态消息（§9）共用：入 history 即可被新连接
        30s 窗口补放——多屏断线重连后状态一致。
        """
        now_wall = time.monotonic()
        state["history"].append((now_wall, msg))
        while (state["history"]
               and now_wall - state["history"][0][0] > RING_BUFFER_SECONDS):
            state["history"].popleft()

    def _fanout(msg: dict[str, Any]) -> None:
        """SSE 订阅者广播（锁外调用：subs 列表快照，put_nowait 不阻塞）。"""
        for q in list(state["subs"]):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass  # 慢消费者丢帧（大屏语义允许）

    def update_meta(**kw: Any) -> None:
        """态势状态条数据注入（G #13；cloud 主循环 1Hz 心跳调用）。

        单 event loop 线程内调用（cloud 主循环与 situation handler 同
        loop），dict 赋值原子，无需持锁。board 独立跑（无 cloud）时
        无人调用，meta 维持 None。
        """
        for k in state["meta"]:
            if kw.get(k) is not None:
                state["meta"][k] = kw[k]

    app.state.update_meta = update_meta

    async def ingest(msg: dict[str, Any], lag_ms: float) -> None:
        """云端主循环调用：消息入大屏。

        航迹消亡（v0.2 修复）：fusion 按 delete_after_s 删除的航迹不再
        发布 → 大屏 last_update 停在旧值。此处按 stale 阈值（3s 数据集
        时间轴 ≈ 2×delete_after_s+1）惰性收割：ingest track 时同步清掉
        过期航迹——不动 SSE 协议（消费端容忍），只保证 /api/situation
        与画布不积压死航迹（跨回放轮累积 → 千级鬼影）。
        """
        async with lock:
            if msg["type"] == "track":
                state["tracks"][msg["data"]["track_id"]] = msg["data"]
                # 惰性收割：以本条消息的 last_update 为「现在」基准
                now_ep = _ts_epoch(msg["data"].get("last_update", ""))
                if now_ep is not None:
                    for tid in list(state["tracks"]):
                        te = _ts_epoch(
                            state["tracks"][tid].get("last_update", ""))
                        if te is None or now_ep - te > TRACK_STALE_S:
                            del state["tracks"][tid]
            elif msg["type"] == "alert":
                state["alerts"].append(msg["data"])
                state["alert_total"] += 1
            _history_push(msg)
            state["lag_samples"].append(lag_ms)
            if len(state["lag_samples"]) > 600:
                state["lag_samples"].pop(0)
        _fanout(msg)

    app.state.ingest = ingest
    app.state.get_stats = lambda: build_stats(state["lag_samples"])

    @app.get("/api/ota")
    async def ota_status(request: Request) -> dict[str, Any]:
        """OTA 闭环状态（M3：hard 计数/版本/deployed/最近回执）。

        快照函数由 cloud.main 注入（app.state.ota_snapshot）；
        未注入（独立 board 测试）返回 503。
        """
        require_user(request)
        snapshot = getattr(app.state, "ota_snapshot", None)
        if snapshot is None:
            raise HTTPException(status_code=503, detail="OTA 未接入")
        return snapshot()

    @app.get("/api/geometry")
    async def geometry(request: Request) -> dict[str, Any]:
        """场地几何（E 三维 geofence）：威胁判据几何参数下发。

        快照函数由 cloud.main 注入（app.state.geometry_snapshot，从
        ThreatAssessor 提取 core/view_radius/tier 阈值）——展示与判据
        同源（SF_CORE_POINTS/SF_VIEW_RADIUS 部署覆盖后两视图自动同步）。
        未注入（独立 board 测试）返回 503——前端回退 sim 默认几何。
        """
        require_user(request)
        snapshot = getattr(app.state, "geometry_snapshot", None)
        if snapshot is None:
            raise HTTPException(status_code=503, detail="场地几何未接入")
        return snapshot()

    async def reset_lag() -> None:
        """新回放会话：清 lag 样本、航迹与补放窗口（跨会话混合会污染
        P95 口径，且旧轮航迹 last_update 停在老时间轴——新轮时间跳回
        起点后时间差为负，惰性收割永不触发 → 鬼影跨轮累积；旧轮
        history 补放给新会话同样是跨会话污染）。alert_total 不清：
        「累计告警」为进程级单调口径（离散告警事件无轮间污染，
        归零会让大屏计数每轮回放清零）。"""
        async with lock:
            state["lag_samples"].clear()
            state["tracks"].clear()
            state["history"].clear()

    app.state.reset_lag = reset_lag

    @app.get("/api/situation")
    async def situation(request: Request) -> dict[str, Any]:
        require_user(request)
        async with lock:
            return {
                "ts": _now_iso(),
                "tracks": list(state["tracks"].values()),
                "alert_count": state["alert_total"],
                "lag": build_stats(state["lag_samples"]),
                "meta": dict(state["meta"]),  # 态势状态条（G #13）
            }

    @app.get("/api/alerts")
    async def alerts(request: Request) -> list[dict[str, Any]]:
        require_user(request)
        async with lock:
            return list(state["alerts"])[-20:]

    # ── 人在回路（M5，board.md §9）──────────────────────
    @app.post("/api/alerts/{alert_id}/action")
    async def alert_action(alert_id: str, body: dict[str, str],
                           request: Request) -> dict[str, Any]:
        """值班员复核动作（审批链第一环；授权/执行永远在系统外）。

        状态机：待复核 → ack/dismiss（可互相改判，审计全留痕）→
        escalate（终态）。审计先行于内存变更（失败即整体失败，不留
        未审计状态）；单行本地追加 <1ms，持锁与动作原子化。
        """
        user = require_user(request)
        action = (body.get("action") or "").strip()
        if action not in hitl.ACTIONS:
            raise HTTPException(status_code=422, detail=f"未知动作: {action}")
        note = (body.get("note") or "").strip()
        async with lock:
            alert = next((a for a in state["alerts"]
                          if a.get("alert_id") == alert_id), None)
            if alert is None:
                raise HTTPException(status_code=404,
                                    detail="告警不存在或已滚出窗口")
            if (alert.get("review") or {}).get("status") == "escalate":
                raise HTTPException(status_code=409, detail="已升级移交（终态）")
            review = hitl.apply_action(
                alert, action, user, note,
                state["tracks"].get(alert.get("track_id")))
            alert["review"] = review
            hitl.append_audit(user, alert, review)
            # board 内部 SSE 协议（非契约 MQTT 主题）：多屏同步徽标；
            # 经 history 窗口补放，重连一致
            msg = {"type": "alert_status", "ts": review["ts"],
                   "data": {"alert_id": alert_id, "status": review["status"],
                            "by": review["by"], "ts": review["ts"],
                            "note": review["note"]}}
            _history_push(msg)
        _fanout(msg)
        return {"alert_id": alert_id, "review": review}

    @app.get("/api/alerts/{alert_id}/package")
    async def alert_package(alert_id: str,
                            request: Request) -> PlainTextResponse:
        """升级移交包（纯文本，值班员线下转交授权机构，board.md §9）。"""
        require_user(request)
        async with lock:
            alert = next((a for a in state["alerts"]
                          if a.get("alert_id") == alert_id), None)
            if alert is None:
                raise HTTPException(status_code=404,
                                    detail="告警不存在或已滚出窗口")
            if (alert.get("review") or {}).get("status") != "escalate":
                raise HTTPException(status_code=409, detail="未升级，无移交包")
            text = hitl.handover_package(alert)
        return PlainTextResponse(text)

    @app.get("/api/events")
    async def events(request: Request) -> StreamingResponse:
        require_user(request)
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        async with lock:
            state["subs"].append(q)
            # 持锁快照补放历史（board.md §4：新连接先补放 30s 窗口再进
            # 实时流）：注册 queue 与快照原子化，补放段与实时流之间不丢
            # 帧；边界重叠帧由消费端幂等吸收（track 按 id 覆盖、alert
            # 按 alert_id 去重）
            backlog = list(state["history"])

        async def gen():
            try:
                for _recv_wall, msg in backlog:
                    # 补放帧打 replay 标记（board 内部 SSE 协议向后兼容扩展）：
                    # 前端区分「实时到达」与「重连补放」——声音告警只响实时
                    # 帧（多屏/断线重连场景防重复鸣响）；消费端不读未知
                    # 字段不受影响（track/alert/alert_status 均按 type 分派）。
                    yield ("data: "
                           + json.dumps(dict(msg, replay=True),
                                        ensure_ascii=False) + "\n\n")
                while True:
                    try:
                        msg = await asyncio.wait_for(q.get(), timeout=15.0)
                        yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                    except TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                async with lock:
                    state["subs"].remove(q)

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "ts": _now_iso()}

    # ── 静态页路由（ADR-006：登录页 + 大屏页）──────────
    static_dir = Path(__file__).parent / "static"

    # 3D 态势视图资产（board.md §7）：
    #   /static/3d/… 底图纹理（入 git）；/vendor/… CesiumJS 发行包
    #   （不入 git，tools/fetch_cesium.ps1 拉取，check_dir 容忍未安装）。
    #   JS 资产本身不含数据，公开路由；页面 /3d.html 走与 / 相同的鉴权门。
    from fastapi.staticfiles import StaticFiles
    app.mount("/static", StaticFiles(directory=static_dir, check_dir=False),
              name="board-static")
    app.mount("/vendor", StaticFiles(directory=static_dir / "vendor", check_dir=False),
              name="board-vendor")

    def _html(path: str) -> FileResponse:
        """HTML 页面禁用启发式缓存（Cache-Control: no-cache，仍走 ETag
        协商 304）。教训：3d.html 渲染循环崩溃修复上线后，浏览器从启发式
        缓存吐旧版页面、故障「假性复活」。vendor 大件不受影响。"""
        return FileResponse(static_dir / path,
                            headers={"Cache-Control": "no-cache"})

    @app.get("/login.html")
    async def login_page() -> FileResponse:
        return _html("login.html")

    @app.get("/3d.html")
    async def board3d(request: Request) -> Response:
        if not auth_enabled:
            return _html("3d.html")
        user = auth.verify_cookie(request.cookies.get(auth.COOKIE_NAME))
        if user is None:
            return RedirectResponse(url="/login.html", status_code=302)
        return _html("3d.html")

    @app.get("/")
    async def root(request: Request) -> Response:
        if not auth_enabled:
            return _html("index.html")
        user = auth.verify_cookie(request.cookies.get(auth.COOKIE_NAME))
        if user is None:
            return RedirectResponse(url="/login.html", status_code=302)
        return _html("index.html")

    return app


def _now_iso() -> str:
    from datetime import UTC, datetime
    t = datetime.now(UTC)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def _ts_epoch(ts: str) -> float | None:
    """track payload last_update（契约 §4 ISO-8601）→ epoch 秒；坏值 None。"""
    from datetime import datetime
    try:
        return datetime.fromisoformat(
            ts.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return None
