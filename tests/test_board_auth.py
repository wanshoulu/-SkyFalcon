"""大屏登录与鉴权测试（ADR-006）。"""

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from cloud.board import auth


@pytest.fixture()
def auth_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离的用户文件/密钥目录 + 固定 SF_SECRET。"""
    users_file = tmp_path / "users.json"
    secret_file = tmp_path / "secret.key"
    monkeypatch.setenv("SF_USERS_FILE", str(users_file))
    monkeypatch.setenv("SF_SECRET_FILE", str(secret_file))
    monkeypatch.setenv("SF_SECRET", "test-secret-key")
    monkeypatch.delenv("SF_AUTH", raising=False)
    return users_file


def _make_client(auth_env: Path) -> TestClient:
    """创建已含测试用户的应用。"""
    auth.save_users({"admin": {"password": auth.hash_password("pw-12345")}})
    from cloud.board.server import create_app
    return TestClient(create_app())


def test_password_hash_roundtrip() -> None:
    stored = auth.hash_password("s3cret!")
    assert auth.verify_password("s3cret!", stored)
    assert not auth.verify_password("wrong", stored)
    assert not auth.verify_password("s3cret!", "garbage")
    assert not auth.verify_password("s3cret!", "scrypt$1$2$3$4$5")  # 坏格式


def test_cookie_issue_verify_roundtrip(auth_env: Path) -> None:
    cookie = auth.issue_cookie("admin", ttl_s=60)
    assert auth.verify_cookie(cookie) == "admin"
    # 过期
    expired = auth.issue_cookie("admin", ttl_s=-1)
    assert auth.verify_cookie(expired) is None
    # 篡改签名
    tampered = cookie[:-4] + "beef"
    assert auth.verify_cookie(tampered) is None
    # 空值
    assert auth.verify_cookie(None) is None
    assert auth.verify_cookie("") is None


def test_login_success_sets_cookie(auth_env: Path) -> None:
    with _make_client(auth_env) as c:
        r = c.post("/api/login", json={"username": "admin", "password": "pw-12345"})
        assert r.status_code == 200
        assert r.json()["user"] == "admin"
        assert auth.COOKIE_NAME in r.cookies
        # 会话查询
        s = c.get("/api/session")
        assert s.status_code == 200
        assert s.json()["user"] == "admin"
        assert s.json()["auth_enabled"] is True


def test_login_wrong_password_401(auth_env: Path) -> None:
    with _make_client(auth_env) as c:
        r = c.post("/api/login", json={"username": "admin", "password": "bad"})
        assert r.status_code == 401
        assert "用户名或密码错误" in r.json()["detail"]


def test_login_unknown_user_401(auth_env: Path) -> None:
    with _make_client(auth_env) as c:
        r = c.post("/api/login", json={"username": "nobody", "password": "x"})
        assert r.status_code == 401


def test_api_requires_auth(auth_env: Path) -> None:
    from cloud.board.server import create_app
    with TestClient(create_app()) as c:
        for path in ("/api/situation", "/api/alerts", "/api/session"):
            r = c.get(path)
            assert r.status_code == 401, f"{path} 应拒绝匿名"
        # health 与登录页保持匿名可访问
        assert c.get("/api/health").status_code == 200
        assert c.get("/login.html").status_code == 200
        # 未登录访问 / 跳登录页
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["location"] == "/login.html"


def test_api_accepts_valid_cookie(auth_env: Path) -> None:
    with _make_client(auth_env) as c:
        c.post("/api/login", json={"username": "admin", "password": "pw-12345"})
        assert c.get("/api/situation").status_code == 200
        assert c.get("/api/alerts").status_code == 200
        # 登录后访问 / 直接返回大屏页
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 200
        assert "SkyFalcon" in r.text


def test_logout_clears_session(auth_env: Path) -> None:
    with _make_client(auth_env) as c:
        c.post("/api/login", json={"username": "admin", "password": "pw-12345"})
        r = c.post("/api/logout")
        assert r.status_code == 204
        # cookie 已删（客户端清了 sf_session）→ 再访问 401
        r2 = c.get("/api/situation")
        assert r2.status_code == 401


def test_auth_off_bypass(auth_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SF_AUTH", "off")
    from cloud.board.server import create_app
    with TestClient(create_app()) as c:
        assert c.get("/api/situation").status_code == 200
        s = c.get("/api/session").json()
        assert s["user"] == "anonymous"
        assert s["auth_enabled"] is False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """禁用自动跟随 302，用于断言登录跳转。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ARG002
        return None


def test_login_flow_real_http(auth_env: Path) -> None:
    """真实 HTTP（uvicorn 线程）走完整登录流：302 → login → cookie →
    受保护 API → logout → cookie 失效。TestClient 不经真实网络栈，
    Set-Cookie/重定向语义在此用真进程验证。"""
    auth.save_users({"admin": {"password": auth.hash_password("pw-real-1")}})
    from cloud.board.server import create_app

    app = create_app()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    assert server.started, "uvicorn 没起来"
    base = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(_NoRedirect)

    try:
        # 1. 匿名访问 / → 302 跳登录页（HTTPError 形式，_NoRedirect 不跟随）
        with pytest.raises(urllib.error.HTTPError) as ei:
            opener.open(f"{base}/", timeout=5)
        assert ei.value.code == 302
        assert "/login.html" in (ei.value.headers.get("Location") or "")

        # 2. 登录 → Set-Cookie sf_session
        req = urllib.request.Request(
            f"{base}/api/login", method="POST",
            data=json.dumps({"username": "admin", "password": "pw-real-1"}).encode(),
            headers={"Content-Type": "application/json"})
        resp = urllib.request.urlopen(req, timeout=5)
        set_cookie = resp.headers.get("Set-Cookie") or ""
        assert resp.status == 200
        assert "sf_session=" in set_cookie and "HttpOnly" in set_cookie
        cookie = set_cookie.split(";")[0]

        # 3. 带 cookie 访问受保护 API 与首页
        hdr = {"Cookie": cookie}
        session = json.load(urllib.request.urlopen(
            urllib.request.Request(f"{base}/api/session", headers=hdr), timeout=5))
        assert session == {"user": "admin", "auth_enabled": True}
        board = opener.open(
            urllib.request.Request(f"{base}/", headers=hdr), timeout=5)
        assert board.status == 200 and "SkyFalcon" in board.read().decode()

        # 4. 登出 → 204 + cookie 删除头
        req = urllib.request.Request(
            f"{base}/api/logout", method="POST", headers=hdr, data=b"")
        resp = urllib.request.urlopen(req, timeout=5)
        assert resp.status == 204
        out_cookie = resp.headers.get("Set-Cookie") or ""
        assert "sf_session=" in out_cookie
        assert "max-age=0" in out_cookie.lower() or "1970" in out_cookie.lower()

        # 5. 浏览器语义：cookie 被删除头清掉 → 匿名 → 401。
        # 已知限制（ADR-006）：旧 cookie 值到 exp 前仍有效（无状态签名
        # cookie 服务端不可撤销；全量失效需换 SF_SECRET）。
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(f"{base}/api/situation", timeout=5)
        assert ei.value.code == 401
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_bootstrap_admin_creates_user(auth_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    assert not auth_env.exists()
    with caplog.at_level("WARNING", logger="skyfalcon.board.auth"):
        auth.bootstrap_admin()
    assert auth_env.exists()
    users = auth.load_users()
    assert "admin" in users
    assert "admin" in caplog.text  # 中文消息在 GBK 控制台可能乱码，断言 ASCII 账户名
