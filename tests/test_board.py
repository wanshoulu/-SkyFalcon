"""大屏静态页与 SSE 流测试（不依赖 broker/cloud 进程）。

鉴权旁路口径：SF_AUTH=off（旧 e2e 语义：匿名可访问全部 API）。
登录/鉴权行为本身由 tests/test_board_auth.py 覆盖（SF_AUTH 默认 on）。
"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from cloud.board.server import build_stats, create_app


@pytest.fixture(autouse=True)
def _auth_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SF_AUTH", "off")
    monkeypatch.setenv("SF_SECRET", "test-secret-board")


def test_build_stats_empty() -> None:
    assert build_stats([]) == {"p50": 0.0, "p95": 0.0, "p99": 0.0, "n": 0}


def test_build_stats_pct() -> None:
    s = build_stats([1.0] * 99 + [100.0])
    assert s["n"] == 100
    assert s["p50"] == 1.0
    assert s["p95"] == 1.0   # ceil(0.95*100)-1=94 → 排序后索引 94 = 1.0
    assert s["p99"] == 1.0   # ceil(0.99*100)-1=98 → 索引 98 = 1.0（100 是索引 99）
    s2 = build_stats([1.0] * 99 + [100.0, 100.0])
    assert s2["p99"] == 100.0  # ceil(0.99*101)-1=99 → 索引 99 = 100.0


@pytest.fixture()
def client():
    app = create_app()
    return TestClient(app)


def _track_msg(tid: str = "T1") -> dict:
    return {"type": "track", "data": {
        "track_id": tid,
        "state": {"x": 100.0, "y": 200.0, "vx": 3.0, "vy": 1.5},
        "quality": 0.5, "last_update": "2026-01-01T00:00:01.000Z",
        "hits": 5, "sensor_ids": ["eo-ir-01"]}}


def _alert_msg() -> dict:
    return {"type": "alert", "data": {
        "level": "high", "track_id": "T1", "reason": "intrusion",
        "ts": "2026-01-01T00:00:02.000Z"}}


def test_static_board_page(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200
    assert "SkyFalcon" in r.text
    assert "EventSource" in r.text  # SSE 客户端存在


def test_static_3d_page_material_guard(client: TestClient) -> None:
    """3D 页防降级守卫（P0 回归，2026-12-30 实测踩坑）。

    polyline.material 必须是 MaterialProperty（有 getType()）；直接放
    CallbackProperty 会让 Cesium 实体可视化器取材质类型时抛 TypeError
    → 渲染循环崩溃、画面定格在首帧，动态态势全部失效（Cesium 1.148）。
    静态截图验收抓不到这类动态错误，故在源文本层加反模式守卫。
    """
    r = client.get("/3d.html")
    assert r.status_code == 200
    assert "Cesium" in r.text
    # 反模式回归守卫：material 直接接 CallbackProperty
    assert "material: new Cesium.CallbackProperty(" not in r.text
    # 正确用法：ColorMaterialProperty 包 CallbackProperty（保留动态色）
    assert "new Cesium.ColorMaterialProperty(new Cesium.CallbackProperty(" in r.text


def test_static_3d_page_fov_outline_guard(client: TestClient) -> None:
    """FOV 视场矩形的 outline 需要显式 height（贴地矩形 outline 会被
    Cesium 静默禁用，图例承诺的视场描边实际不渲染）；D2-a 起高程取
    地形采样值（GROUND.site），随 Esri 地形就绪贴真实地面。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")  # 行尾无关（仓库文件为 CRLF）
    hgt = "height: new Cesium.CallbackProperty(() => GROUND.site, false),"
    assert f"{hgt}\n    outline: true" in flat


def test_html_pages_no_heuristic_cache(client: TestClient) -> None:
    """HTML 页必须禁启发式缓存（Cache-Control: no-cache，仍可 304 协商）。

    教训：3d.html 修复上线后浏览器从缓存吐旧版页面，渲染循环崩溃
    「假性复活」；vendor 大件（Cesium.js）不受影响继续走缓存。"""
    for path in ("/", "/3d.html", "/login.html"):
        r = client.get(path)
        assert r.headers.get("cache-control") == "no-cache", path


def test_static_3d_page_lifecycle_guards(client: TestClient) -> None:
    """3D 页生命周期守卫（2026-12-31 P2）。

    - alertUntil 随 reconcile 实体回收同步清理（防长会话 Map 泄漏）；
    - 尾迹双通道（SSE 2Hz + situation 1Hz 对账）重喂去重：位移 <1cm
       不入尾迹，静止目标不再每秒堆积重复点。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    assert "alertUntil.delete(id)" in flat
    assert "Cesium.Cartesian3.distance(tr[tr.length - 1].cart, pos) < 0.01" in flat


def test_static_3d_page_auth401_guard(client: TestClient) -> None:
    """会话过期(401)不得静默空转：situation 轮询与 SSE 失联均需跳转
    /login.html（此前 .catch(()=>{}) 吞 401，页面假活着）。
    SF_AUTH=off 演示模式无 401，此守卫不生效。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    # situation 轮询：401 直接跳登录
    assert 'if (r.status === 401) { location.replace("/login.html"); return; }' in flat
    # SSE onerror：先探 session，401 跳登录，否则退避重连
    assert 'if (r.status === 401) location.replace("/login.html");' in flat


def test_static_3d_page_fov_volume_guard(client: TestClient) -> None:
    """视场从贴地矩形升级为三维视锥体（A，2026-12-31 业界对标）：
    4 个 perPositionHeight 三角侧面撑起金字塔体，业界 sensor volume 口径。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    assert "perPositionHeight: true" in flat
    assert "FOV_APEX" in flat
    assert "new Cesium.PolygonHierarchy([FOV_APEX, cs[i], cs[(i + 1) % 4]])" in flat


def test_static_3d_page_smooth_motion_guard(client: TestClient) -> None:
    """帧间插值动效（D-dyn）：1Hz 快照按「上帧→本帧」两帧 lerp 到位，
    无人机连续滑翔而非秒跳一格（断流钉在本帧不漂飞）。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    assert "const mix = (a, b) => a + (b - a) * k;" in flat
    assert "recv: performance.now()" in flat      # 插值时间基准
    assert "(now - t.recv) / (t.recv - t.prev.recv)" in flat


def test_static_3d_page_real_terrain_guard(client: TestClient) -> None:
    """真实地形（D2-a，2026-12-31 业界对标）：Esri WorldElevation3D 免 token
    地形 + 站点/四角高程采样，地面元素按采样值摆放，断网回退椭球。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    assert "ArcGISTiledElevationTerrainProvider" in flat
    assert "WorldElevation3D" in flat            # 与底图影像同族的公开地形服务
    assert "sampleTerrainMostDetailed" in flat   # 采样真实高程摆地面元素
    assert "GROUND.cs" in flat and "GROUND.site" in flat
    assert "at(t.p3.e, t.p3.n, GROUND.site)" in flat   # 航迹垂线落真实地面
    assert "Terrain © Esri WorldElevation3D" in flat   # 地形归因并入图例直显（许可合规）


def test_static_3d_page_los_guard(client: TestClient) -> None:
    """D2-b 通视（terrain line-of-sight）：站点相机位→目标射线与已渲染地形
    网格求交（globe.pick，断网/未就绪 undefined→通视回退），交点比目标近=遮挡；
    通视线虚线绿/红动态色 + 详情卡通视行 + 图例说明 + 实体随回收清理。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    assert "globe.pick" in flat and "new Cesium.Ray(" in flat
    assert "computeLos" in flat and "losByTrack" in flat
    assert "hitDist < dist - 0.5" in flat      # 交点近于目标 → 遮挡判定
    assert "地形遮挡" in flat                  # 详情卡/图例遮挡文案
    assert "losEntByTrack.delete(id)" in flat  # 通视线随实体回收防泄漏


def test_static_3d_page_metric_units_guard(client: TestClient) -> None:
    """3D 米制场景速度统一 m/s（B）：像素速度仅保留在相机平面语义的
    2D 视图；换算口径 SITE.mPerPx（0.05 m/px），阈值 15m/s。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    assert "px/s" not in flat
    assert "SITE.mPerPx" in flat
    assert "&gt;15m/s" in flat  # 图例阈值（300px/s × 0.05）


def test_static_3d_page_pick_detail_guard(client: TestClient) -> None:
    """实体点选 → 侧栏详情卡（C）：selectedEntityChanged 驱动 + 1Hz 联动，
    关闭原生 infoBox 防双卡。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    assert "viewer.selectedEntityChanged.addEventListener" in flat
    assert 'id="detail-body"' in flat
    assert "infoBox: false" in flat


def test_static_3d_page_real_imagery_guard(client: TestClient) -> None:
    """真实地理环境仿真（D1）：Esri World Imagery 免 token 卫星底图 +
    大气/星空开启；场地网格降为半透明叠加层（断网回退沙盘）。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    assert "server.arcgisonline.com" in flat   # 公开瓦片源（无 ion 依赖）
    assert "UrlTemplateImageryProvider" in flat
    assert 'new Cesium.Credit("Imagery © Esri, Maxar, Earthstar Geographics", true)' in flat
    assert "skyAtmosphere.show = true" in flat
    assert "skyBox.show = true" in flat
    assert "gridLayer.alpha = 0.5" in flat     # 网格降为叠加层


def test_geometry_api_judgement_source(client: TestClient) -> None:
    """/api/geometry（E 三维 geofence）：tier 阈值与威胁判据常量同源——
    改 assess.py 距离分档后两视图自动同步（展示=判据守卫）；
    未注入（独立 board 栈）503。"""
    # 未注入：503（/api/ota 同款兜底口径）
    r = client.get("/api/geometry")
    assert r.status_code == 503
    # 注入 cloud.main 判据快照后：内容与 assessor 参数一致
    from cloud.main import build_assessor, geometry_payload
    from cloud.threat.assess import DIST_CRITICAL, DIST_HIGH, DIST_MEDIUM
    client.app.state.geometry_snapshot = lambda: geometry_payload(build_assessor())
    g = client.get("/api/geometry").json()
    assert [t["ratio"] for t in g["tiers"]] == [DIST_CRITICAL, DIST_HIGH, DIST_MEDIUM]
    assert [t["level"] for t in g["tiers"]] == ["critical", "high", "medium"]
    assert g["core_px"] == [[960.0, 540.0]]
    assert g["view_radius_px"] == 1100.0
    assert g["ceil_m"] == 50.0     # 低空判据高度（立体空域上限联动）
    assert g["m_per_px"] == 0.05   # geo.py SITE_CALIB 同源


def test_static_3d_page_geofence_guard(client: TestClient) -> None:
    """E 三维 geofence 守卫：立体警戒空域（分档嵌套圆柱）+ 判据几何
    从 /api/geometry 取（503/离线回退 sim 几何仍画，坐标诚实）。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    assert "fetch(\"/api/geometry\")" in flat           # 判据同源拉取
    assert "GEO_FALLBACK" in flat                       # 回退几何
    assert "drawGeofence" in flat
    assert "extrudedHeight: new Cesium.CallbackProperty(" in flat  # 拉伸成体积
    assert "height: new Cesium.CallbackProperty(() => GROUND.site, false)" in flat
    assert "TIER_COLORS = { critical: RED, high: AMBER, medium: GREEN }" in flat
    assert "m 低空带" in flat                          # 图例诚实标注（ceil 动态）
    assert "m 以上按平面距离轴评估" in flat
    # 图例 ceil 动态化：与 GEO.ceil_m（判据同源）联动，SF_LOW_ALT_M 覆盖不撒谎
    assert 'id="geo-ceil"' in flat and "String(GEO.ceil_m)" in flat
    # 回退几何与判据默认同源守卫：assess 常量/SF 默认改动后 3d.html 的
    # GEO_FALLBACK 忘同步会在此红（回退路径只在 /api/geometry 不可用时
    # 生效，但坐标诚实原则要求回退值不与判据漂移）
    from cloud.main import CORE_POINTS, VIEW_RADIUS
    from cloud.threat.assess import DIST_CRITICAL, DIST_HIGH, DIST_MEDIUM, LOW_ALT_M
    assert (f"core_px: [[{CORE_POINTS[0][0]:g}, {CORE_POINTS[0][1]:g}]]" in flat)
    assert f"view_radius_px: {VIEW_RADIUS:g}" in flat
    assert f"ceil_m: {LOW_ALT_M:g}" in flat
    for v in (DIST_CRITICAL, DIST_HIGH, DIST_MEDIUM):
        assert f"ratio: {v:g}" in flat   # 注意 0.60 写法含 0.6 前缀，子串可匹配


def test_static_2d_page_geofence_guard(client: TestClient) -> None:
    """2D 分级色环（board.md §2 设计承诺兑现）：像素域半径 = tier
    ratio × view_radius_px（与威胁距离轴同口径），几何同源拉取。"""
    r = client.get("/")
    flat = r.text.replace("\r\n", "\n")
    assert "保护核心圈" in flat
    assert "fetch(\"/api/geometry\")" in flat
    assert "ctx.arc(core[0] * sx, core[1] * sy, r * sx, 0, 2 * Math.PI)" in flat
    assert 'TIER_COLORS = { critical: "#d93a3a", high: "#e0a800", medium: "#84b745" }' in flat
    # TDZ 防回归（实测教训）：sx/sy 声明必须在色环绘制之前——
    # 声明顺序错会导致首帧 ReferenceError，rAF 链断裂、画布全白
    assert flat.index("const sx = W / 1920") < flat.index("ctx.arc(core[0] * sx")


def test_static_2d_page_ota_panel_guard(client: TestClient) -> None:
    """G 决策闭环守卫（2D 值班操作台）：OTA 面板 + 声音告警 + 未复核脉冲。

    - 右栏 Tab 化（ISA-101 分层显示），OTA 状态消费 /api/ota（5s 轮询
      + 503 未接入态）——M3 hard→寻优→OTA→ack 闭环首次前端可见；
    - 声音告警（ISA-18.2 可听告警+可消音）：默认关、手势解锁
      AudioContext、补放帧（msg.replay）不响；
    - 未复核 high/critical 脉冲（unacked-pulse），复核后停。
    """
    r = client.get("/")
    flat = r.text.replace("\r\n", "\n")
    # Tab 结构与双面板
    assert 'id="tab-btn-alerts"' in flat and 'id="tab-btn-ota"' in flat
    assert 'id="ota-panel"' in flat and "switchTab" in flat
    # OTA 面板数据源与未接入态
    assert 'fetch("/api/ota")' in flat
    assert "r.status === 503" in flat              # 未接入态不崩面板
    assert "renderOta" in flat
    for key in ("version_no", "deployed", "hard_count", "hard_min",
                "last_result", "last_reject", "acks", "retraining", "enabled"):
        assert key in flat, f"OTA 面板漏渲染字段 {key}"
    # 声音告警：开关 + beep + 只响实时帧
    assert 'id="btn-audio"' in flat and "toggleAudio" in flat
    assert "beepAlert" in flat and "AudioContext" in flat
    assert "!msg.replay && (msg.data.level === \"high\"" in flat  # 声音只响实时帧
    # 未复核脉冲：class 挂载与复核后摘除（ISA-18.2 确认后稳态）
    assert 'classList.add("pulse")' in flat
    assert 'classList.remove("pulse")' in flat
    assert "unacked-pulse" in flat


def test_static_3d_page_audio_guard(client: TestClient) -> None:
    """G 决策闭环守卫（3D 值守一致性）：声音告警与 2D 同款——值班员
    切到三维视图不聋（断线重连补放不重复鸣响）。"""
    r = client.get("/3d.html")
    flat = r.text.replace("\r\n", "\n")
    assert 'id="btn-audio"' in flat and "toggleAudio" in flat
    assert "beepAlert" in flat and "AudioContext" in flat
    assert "!msg.replay && (msg.data.level === \"high\"" in flat  # 声音只响实时帧


def test_static_statusbar_guard(client: TestClient) -> None:
    """G #13 态势状态条守卫（2D/3D 双页一致）：数据源/帧/fps/回放倍率/
    数据集时间——值班员一眼看清「现在在演什么」（回放段、加速几倍）。
    数据集时间与墙钟并排（审查 #13 痛点：告警 ts 是数据集时间轴）。"""
    for path, page in (("/", "2D"), ("/3d.html", "3D")):
        flat = client.get(path).text.replace("\r\n", "\n")
        assert 'id="statusbar"' in flat, f"{page} 页缺状态条"
        for field in ("sb-source", "sb-frames", "sb-fps",
                      "sb-speed", "sb-dts", "sb-wall"):
            assert f'id="{field}"' in flat, f"{page} 页状态条漏字段 {field}"
        assert "renderStatusbar(s.meta)" in flat, f"{page} 页未消费 situation meta"
        # 降级安全：meta 未注入（board 独立跑）时不炸（if (!meta) return）
        assert "if (!meta) return" in flat


def test_situation_meta_roundtrip() -> None:
    """G #13 数据面：update_meta 注入 → /api/situation meta 回显；
    None 值不覆盖（心跳缺项时保留旧值）；board 独立跑默认全 None。"""
    with TestClient(create_app()) as c2:
        # 独立跑（无 cloud 心跳注入）：meta 存在且全 None → 前端降级 —
        sit = c2.get("/api/situation").json()
        assert sit["meta"] == {"source": None, "frames": None, "fps": None,
                               "speed_est": None, "data_ts": None}
        # cloud 心跳注入（模拟 main.py 1Hz 调用）
        c2.app.state.update_meta(source="au410/103046_1_8", frames=1234,
                                 fps=12.5, speed_est=1.5,
                                 data_ts="2026-10-01T10:30:46Z")
        sit = c2.get("/api/situation").json()
        assert sit["meta"]["source"] == "au410/103046_1_8"
        assert sit["meta"]["frames"] == 1234
        assert sit["meta"]["fps"] == 12.5
        assert sit["meta"]["speed_est"] == 1.5
        assert sit["meta"]["data_ts"] == "2026-10-01T10:30:46Z"
        # None 缺项不覆盖旧值（update_meta 过滤 None）
        c2.app.state.update_meta(fps=None, frames=1300)
        sit = c2.get("/api/situation").json()
        assert sit["meta"]["fps"] == 12.5   # 保留
        assert sit["meta"]["frames"] == 1300  # 覆盖


def test_situation_empty(client: TestClient) -> None:
    r = client.get("/api/situation")
    assert r.status_code == 200
    body = r.json()
    assert body["tracks"] == []
    assert body["alert_count"] == 0
    assert body["lag"]["n"] == 0


def test_ingest_updates_situation() -> None:
    with TestClient(create_app()) as c2:
        loop = asyncio.get_event_loop()
        loop.run_until_complete(c2.app.state.ingest(_track_msg(), 12.0))
        loop.run_until_complete(c2.app.state.ingest(_alert_msg(), 13.0))
        sit = c2.get("/api/situation").json()
        assert sit["tracks"][0]["track_id"] == "T1"
        assert sit["alert_count"] == 1
        assert sit["lag"]["n"] == 2
        al = c2.get("/api/alerts").json()
        assert al[0]["level"] == "high"


def test_alert_count_is_cumulative() -> None:
    """整改守卫：alert_count 是累计真值，不受 alerts deque(maxlen=100) 截断。"""
    with TestClient(create_app()) as c2:
        loop = asyncio.get_event_loop()
        for _ in range(120):
            loop.run_until_complete(c2.app.state.ingest(_alert_msg(), 1.0))
        sit = c2.get("/api/situation").json()
        assert sit["alert_count"] == 120  # 旧实现 len(deque) 封顶 100
        assert len(c2.get("/api/alerts").json()) == 20  # 最近列表口径不变


def test_alert_count_survives_session_reset() -> None:
    """累计告警为进程级口径：回放轮切换（reset_lag）不清零，只清
    轮间污染口径（tracks/lag/history）。"""
    with TestClient(create_app()) as c2:
        loop = asyncio.get_event_loop()
        loop.run_until_complete(c2.app.state.ingest(_alert_msg(), 1.0))
        loop.run_until_complete(c2.app.state.reset_lag())
        sit = c2.get("/api/situation").json()
        assert sit["alert_count"] == 1  # 累计保留
        assert sit["tracks"] == []     # 航迹口径清空


def test_ingest_reaps_stale_tracks() -> None:
    """fusion 删除的航迹不再发布 → 大屏惰性收割（防跨轮鬼影累积）。"""
    def _msg(tid: str, last_update: str) -> dict:
        return {"type": "track", "data": {
            "track_id": tid,
            "state": {"x": 100.0, "y": 200.0, "vx": 3.0, "vy": 1.5},
            "quality": 0.5, "last_update": last_update,
            "hits": 5, "sensor_ids": ["eo-ir-01"]}}

    with TestClient(create_app()) as c2:
        loop = asyncio.get_event_loop()
        # T1 新消息（基准 now）；T2/T3 旧消息（last_update 早 10s → stale）
        loop.run_until_complete(c2.app.state.ingest(
            _msg("T2", "2026-01-01T00:00:00.000Z"), 1.0))
        loop.run_until_complete(c2.app.state.ingest(
            _msg("T3", "2026-01-01T00:00:00.500Z"), 1.0))
        loop.run_until_complete(c2.app.state.ingest(
            _msg("T1", "2026-01-01T00:00:10.000Z"), 1.0))
        sit = c2.get("/api/situation").json()
        ids = {t["track_id"] for t in sit["tracks"]}
        assert ids == {"T1"}, f"stale 未收割: {ids}"


def test_sse_stream_delivers_track_and_alert() -> None:
    """SSE 流：真实 uvicorn 进程 + lifespan 注入 + urllib 读流。

    ASGITransport/TestClient 在 Windows 上与 StreamingResponse 无限流
    死锁（读端永不返回）；跨线程调 ingest 也不行（loop 归属 server
    线程）。唯一可靠路径 = 创建时挂 lifespan 注入任务（m01670 验证）。
    """
    import asyncio
    import socket
    import threading
    import time
    import urllib.request
    from contextlib import asynccontextmanager

    import uvicorn

    fired: list[bool] = []

    def make_app():
        app = create_app()

        @asynccontextmanager
        async def lifespan(_: object):
            async def do() -> None:
                await asyncio.sleep(0.3)
                await app.state.ingest(_track_msg(), 12.0)
                await app.state.ingest(_alert_msg(), 13.0)
                fired.append(True)
            asyncio.get_running_loop().create_task(do())
            yield

        app.router.lifespan_context = lifespan  # type: ignore[attr-defined]
        return app

    app = make_app()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    config = uvicorn.Config(app, host="127.0.0.1", port=port,
                            log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)

    try:
        req = urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/events", timeout=8)
        t0 = time.monotonic()
        got: dict[str, bool] = {}
        while time.monotonic() - t0 < 6:
            line = req.readline()
            if not line:
                break
            s = line.decode(errors="replace").strip()
            if s.startswith("data: "):
                msg = json.loads(s[6:])
                got[msg["type"]] = True
                # 实时帧不得带 replay 标记（G 决策闭环：声音告警只响实时帧）
                assert "replay" not in msg, f"实时帧误带 replay: {msg}"
                if len(got) >= 2:
                    break
        assert got.get("track"), f"SSE 缺 track: {got}"
        assert got.get("alert"), f"SSE 缺 alert: {got}"
        assert fired, "lifespan 注入任务未执行"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_health(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_sse_replays_ring_buffer_to_new_connection() -> None:
    """board.md §4 契约守卫：新连接先补放 30s 窗口历史，再进实时流。

    与 test_sse_stream_delivers_track_and_alert 互补：那端 ingest 在连接
    之后（实时流路径）；本端 ingest 先于连接——若补放缺失，连接 6s 内
    只有 keepalive、无 data 帧，首帧断言即失败。
    """
    import asyncio
    import socket
    import threading
    import time
    import urllib.request
    from contextlib import asynccontextmanager

    import uvicorn

    ingested: list[bool] = []

    def make_app():
        app = create_app()

        @asynccontextmanager
        async def lifespan(_: object):
            async def do() -> None:
                await asyncio.sleep(0.1)
                await app.state.ingest(_track_msg(), 12.0)
                await app.state.ingest(_alert_msg(), 13.0)
                ingested.append(True)
            asyncio.get_running_loop().create_task(do())
            yield

        app.router.lifespan_context = lifespan  # type: ignore[attr-defined]
        return app

    app = make_app()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    config = uvicorn.Config(app, host="127.0.0.1", port=port,
                            log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)

    try:
        # 等 lifespan 注入完成：消息已在 history 窗口内、连接晚于 ingest
        for _ in range(50):
            if ingested:
                break
            time.sleep(0.1)
        assert ingested, "lifespan 注入任务未执行"
        req = urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/events", timeout=8)
        t0 = time.monotonic()
        first_type: str | None = None
        got: dict[str, bool] = {}
        while time.monotonic() - t0 < 6:
            line = req.readline()
            if not line:
                break
            s = line.decode(errors="replace").strip()
            if s.startswith("data: "):
                msg = json.loads(s[6:])
                if first_type is None:
                    first_type = msg["type"]  # 首帧必为补放（无实时消息）
                got[msg["type"]] = True
                # 补放帧必须带 replay 标记（G 决策闭环：前端声音告警
                # 据此静默——多屏/断线重连只补状态不重复鸣响）
                assert msg.get("replay") is True, f"补放帧缺 replay 标记: {msg}"
                if len(got) >= 2:
                    break
        assert first_type == "track", f"首帧非补放 track: {first_type}"
        assert got.get("alert"), f"SSE 缺补放 alert: {got}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
