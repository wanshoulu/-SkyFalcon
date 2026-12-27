"""大屏登录与鉴权（ADR-006）。

标准库实现：scrypt 口令散列 + HMAC-SHA256 自签 cookie 会话。
- SSE 硬约束：EventSource 不支持自定义 header → cookie 是唯一可行认证载体。
- 零依赖纪律：不引入 itsdangerous/JWT 库（pyproject 无相关依赖）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("skyfalcon.board.auth")

COOKIE_NAME = "sf_session"
SESSION_TTL_S = 12 * 3600      # 12h（对齐 Grafana login_maximum_inactive_lifetime 量级）
SCRYPT_N = 2**14               # ~100ms/次（登录频率低，可接受）
SCRYPT_R = 8
SCRYPT_P = 1

def _users_file() -> Path:
    """用户文件路径（每次读取环境变量，便于测试/多部署隔离）。"""
    return Path(os.environ.get("SF_USERS_FILE", "data/board-users.json"))


def _secret_file() -> Path:
    return Path(os.environ.get("SF_SECRET_FILE", "data/board-secret.key"))


# ── 口令散列 ────────────────────────────────────────────────

def hash_password(password: str) -> str:
    """scrypt 加盐散列。格式：scrypt$N$r$p$salt_b64$dk_b64。"""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt,
                        n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return "$".join(["scrypt", str(SCRYPT_N), str(SCRYPT_R), str(SCRYPT_P),
                     base64.b64encode(salt).decode(), base64.b64encode(dk).decode()])


def verify_password(password: str, stored: str) -> bool:
    """恒定时间比较（hmac.compare_digest），避免时序侧信道。"""
    try:
        scheme, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(),
                            salt=base64.b64decode(salt_b64),
                            n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except (ValueError, TypeError):
        return False


# ── 会话 cookie（payload.signature）──────────────────────────

def _secret() -> bytes:
    """SF_SECRET 环境变量优先；否则持久化密钥文件（首次自动生成）。"""
    env = os.environ.get("SF_SECRET")
    if env:
        return env.encode()
    secret_file = _secret_file()
    if secret_file.exists():
        return secret_file.read_bytes().strip()
    secret_file.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_hex(32)
    secret_file.write_text(key)
    logger.warning("已生成大屏会话密钥 %s（请勿提交；换 SF_SECRET 环境变量可控制）", secret_file)
    return key.encode()


def issue_cookie(username: str, ttl_s: int = SESSION_TTL_S) -> str:
    """签发会话 cookie 值：`exp:username:issued`.HMAC。"""
    exp = int(time.time()) + ttl_s
    payload = f"{exp}:{username}:{int(time.time())}"
    sig = hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_cookie(value: str | None) -> str | None:
    """校验 cookie → 用户名；无效/过期返回 None。"""
    if not value or "." not in value:
        return None
    payload, _, sig = value.rpartition(".")
    expect = hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expect):
        return None
    try:
        exp_s, username, _issued = payload.split(":", 2)
        if time.time() > int(exp_s):
            return None
        return username
    except (ValueError, TypeError):
        return None


# ── 用户存储（JSON 文件，M1.5 口径）─────────────────────────

def load_users() -> dict[str, dict[str, Any]]:
    users_file = _users_file()
    if not users_file.exists():
        return {}
    try:
        return json.loads(users_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        logger.warning("用户文件损坏，视为空：%s", users_file)
        return {}


def save_users(users: dict[str, dict[str, Any]]) -> None:
    users_file = _users_file()
    users_file.parent.mkdir(parents=True, exist_ok=True)
    users_file.write_text(json.dumps(users, ensure_ascii=False, indent=2),
                          encoding="utf-8")


def bootstrap_admin() -> None:
    """首次启动：无用户文件时创建 admin 账户（随机口令打日志，一次性）。"""
    if _users_file().exists() or os.environ.get("SF_AUTH", "on").lower() == "off":
        return
    password = secrets.token_urlsafe(12)
    save_users({"admin": {"password": hash_password(password)}})
    logger.warning(
        "已创建大屏初始账户 admin / %s（一次性显示，请自行修改用户文件 %s）",
        password, _users_file())
