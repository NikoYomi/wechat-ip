"""网页登录鉴权：加盐密码哈希、随机会话 token、登录失败限流。

- 用户名：环境变量 ``WECHATIP_USERNAME`` 只作为**初始用户名**（首次初始化时写入数据库，
  默认 admin）；之后以数据库里保存的用户名为准（可在页面修改，重启/升级保持）。
- 密码：首次初始化时把初始密码（``WECHATIP_PASSWORD`` 或默认 ``admin123456``）
  以 PBKDF2-HMAC-SHA256 + 随机盐存成哈希（不落明文）；之后可在页面修改，改为新哈希，
  不再回退默认/初始密码。
- 会话：登录成功生成随机 token 放进 HttpOnly Cookie；服务端只保存 token 的 SHA-256 哈希。
- 改密码：当前会话保持有效，其它已登录会话全部失效。
- 改用户名：当前与其它已登录会话保持有效，下一次登录需使用新用户名。
- 登录限流：按 IP 与账号分别计数，连续失败达到上限后锁定一段时间（内存计数，重启清零）。
"""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .config import Settings
from .db import Database

COOKIE_NAME = "wechatip_session"
PASSWORD_ALGO = "pbkdf2_sha256"
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
AUTH_USERNAME_KV_KEY = "auth_username"
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")


def validate_username(value: str) -> str:
    """校验并规范化用户名（字母/数字/_.@-，1–64 位）；不合法抛中文错误。"""
    text = (value or "").strip() if isinstance(value, str) else ""
    if not text:
        raise AuthError("用户名不能为空")
    if not USERNAME_PATTERN.fullmatch(text):
        raise AuthError("用户名只能包含字母、数字及 _ . @ -，长度 1–64 位")
    return text


class AuthError(Exception):
    """密码修改等操作的业务校验错误（消息可直接展示给用户）。"""


def hash_password(
    password: str, *, salt: bytes | None = None, iterations: int = 300_000
) -> dict[str, Any]:
    """生成加盐 PBKDF2-HMAC-SHA256 密码记录（含参数，便于未来升级算法）。"""
    if salt is None:
        salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, int(iterations), dklen=32
    )
    return {
        "algo": PASSWORD_ALGO,
        "iterations": int(iterations),
        "salt_hex": salt.hex(),
        "hash_hex": digest.hex(),
    }


def verify_password(password: str, record: dict[str, Any] | None) -> bool:
    """常量时间校验密码是否匹配存储的哈希记录。"""
    if not record or not isinstance(password, str):
        return False
    if record.get("algo") != PASSWORD_ALGO:
        return False
    try:
        salt = bytes.fromhex(str(record["salt_hex"]))
        expected = bytes.fromhex(str(record["hash_hex"]))
        iterations = int(record["iterations"])
    except (KeyError, TypeError, ValueError):
        return False
    if not expected or iterations <= 0:
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations, dklen=len(expected)
    )
    return hmac.compare_digest(digest, expected)


def hash_session_token(token: str) -> str:
    """会话 token 只存哈希：数据库/备份泄漏也无法直接当 Cookie 使用。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class LoginResult:
    ok: bool
    username: str | None = None
    token: str | None = None
    expires_at: float | None = None
    error: str | None = None
    retry_after: int | None = None


class LoginRateLimiter:
    """简单的登录失败限流：按 IP 与账号分别计数，达到上限锁定一段时间。"""

    def __init__(
        self,
        max_fails: int = 5,
        lock_seconds: int = 300,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.max_fails = max(2, int(max_fails))
        self.lock_seconds = max(1, int(lock_seconds))
        self.now = now
        # key -> {"fails": int, "locked_until": float}
        self._records: dict[str, dict[str, float]] = {}

    @staticmethod
    def _keys(ip: str | None, username: str | None) -> list[str]:
        keys: list[str] = []
        if ip:
            keys.append(f"ip:{ip}")
        if username:
            keys.append(f"user:{username.lower()}")
        return keys

    def retry_after(self, ip: str | None, username: str | None) -> int:
        """返回剩余锁定秒数（向上取整）；未锁定返回 0。"""
        now = self.now()
        remaining = 0.0
        for key in self._keys(ip, username):
            record = self._records.get(key)
            if not record:
                continue
            locked_until = float(record.get("locked_until") or 0.0)
            if locked_until > now:
                remaining = max(remaining, locked_until - now)
            elif locked_until:
                # 锁定已过期：清零重新计数
                self._records.pop(key, None)
        return int(math.ceil(remaining)) if remaining > 0 else 0

    def record_failure(self, ip: str | None, username: str | None) -> None:
        now = self.now()
        for key in self._keys(ip, username):
            record = self._records.setdefault(key, {"fails": 0.0, "locked_until": 0.0})
            if float(record.get("locked_until") or 0.0) > now:
                continue
            fails = float(record.get("fails") or 0.0) + 1
            if fails >= self.max_fails:
                record["fails"] = 0.0
                record["locked_until"] = now + self.lock_seconds
            else:
                record["fails"] = fails
        self._prune()

    def reset(self, ip: str | None, username: str | None) -> None:
        for key in self._keys(ip, username):
            self._records.pop(key, None)

    def _prune(self) -> None:
        if len(self._records) <= 2000:
            return
        now = self.now()
        expired = [
            key
            for key, record in self._records.items()
            if float(record.get("locked_until") or 0.0) <= now
            and float(record.get("fails") or 0.0) <= 0
        ]
        for key in expired:
            self._records.pop(key, None)


class AuthService:
    def __init__(
        self, settings: Settings, db: Database, now: Callable[[], float] = time.time
    ) -> None:
        self.settings = settings
        self.db = db
        self.now = now
        self.limiter = LoginRateLimiter(
            settings.auth_max_fails, settings.auth_lock_seconds, now=now
        )

    @property
    def username(self) -> str:
        stored = self.db.get_kv(AUTH_USERNAME_KV_KEY)
        if isinstance(stored, str) and stored.strip():
            return stored.strip()
        return self.settings.username

    # ---------- 密码 ----------
    def ensure_initialized(self) -> None:
        """首次初始化：把初始用户名（WECHATIP_USERNAME，默认 admin）与初始密码哈希落库。

        只发生一次：已有自定义/初始记录后不再受环境变量影响。
        """
        stored_username = self.db.get_kv(AUTH_USERNAME_KV_KEY)
        if not isinstance(stored_username, str) or not stored_username.strip():
            self.db.set_kv(AUTH_USERNAME_KV_KEY, self.settings.username)
        if self.db.get_password_record() is not None:
            return
        record = hash_password(
            self.settings.initial_password, iterations=self.settings.pbkdf2_iterations
        )
        self.db.set_password_record(updated_at=self.now(), **record)

    def rename_username(self, new_username: str) -> tuple[str, str]:
        """修改登录用户名（当前会话保持有效，已有会话同步显示新用户名）。"""
        normalized = validate_username(new_username)
        old = self.username
        if normalized == old:
            return old, normalized
        self.db.set_kv(AUTH_USERNAME_KV_KEY, normalized)
        self.db.rename_sessions_username(normalized)
        return old, normalized

    def _password_record(self) -> dict[str, Any]:
        record = self.db.get_password_record()
        if record is None:
            self.ensure_initialized()
            record = self.db.get_password_record()
        assert record is not None
        return record

    def verify_credentials(self, username: str, password: str) -> bool:
        """校验用户名 + 密码；无论用户名是否匹配都会执行一次哈希校验（降低时序差）。"""
        if not isinstance(username, str) or not isinstance(password, str):
            return False
        record = self._password_record()
        password_ok = bool(password) and verify_password(password, record)
        username_ok = hmac.compare_digest(
            username.strip().encode("utf-8"), self.username.encode("utf-8")
        )
        return bool(password_ok and username_ok)

    def change_password(
        self,
        current_password: str,
        new_password: str,
        confirm_password: str | None,
        *,
        keep_token: str | None,
    ) -> int:
        """修改密码：校验当前密码与新密码，保存新哈希，其它会话全部失效（保留当前会话）。

        返回被失效的其它会话数量。
        """
        record = self._password_record()
        if not verify_password(current_password or "", record):
            raise AuthError("当前密码不正确")
        if not isinstance(new_password, str):
            raise AuthError(f"新密码长度至少 {PASSWORD_MIN_LENGTH} 位")
        if len(new_password) < PASSWORD_MIN_LENGTH:
            raise AuthError(f"新密码长度至少 {PASSWORD_MIN_LENGTH} 位")
        if len(new_password) > PASSWORD_MAX_LENGTH:
            raise AuthError(f"新密码过长（最多 {PASSWORD_MAX_LENGTH} 位）")
        if confirm_password is not None and new_password != confirm_password:
            raise AuthError("两次输入的新密码不一致")
        if new_password == current_password:
            raise AuthError("新密码不能与当前密码相同")
        new_record = hash_password(new_password, iterations=self.settings.pbkdf2_iterations)
        self.db.set_password_record(updated_at=self.now(), **new_record)
        keep_hash = hash_session_token(keep_token) if keep_token else ""
        return self.db.delete_sessions_except(keep_hash)

    # ---------- 会话 ----------
    def login(self, username: str, password: str, ip: str | None) -> LoginResult:
        username = (username or "").strip() if isinstance(username, str) else ""
        retry_after = self.limiter.retry_after(ip, username or None)
        if retry_after > 0:
            minutes = max(1, math.ceil(retry_after / 60))
            return LoginResult(
                ok=False,
                error=f"登录失败次数过多，请在 {minutes} 分钟后重试",
                retry_after=retry_after,
            )
        if not self.verify_credentials(username, password):
            self.limiter.record_failure(ip, username or None)
            return LoginResult(ok=False, error="用户名或密码错误")
        self.limiter.reset(ip, username)
        token = secrets.token_urlsafe(32)
        created = self.now()
        expires_at = created + self.settings.session_ttl
        self.db.delete_expired_sessions(created)
        self.db.add_session(hash_session_token(token), self.username, created, expires_at)
        return LoginResult(ok=True, username=self.username, token=token, expires_at=expires_at)

    def validate_token(self, token: str | None) -> tuple[str, float] | None:
        """校验会话 token：有效返回 (username, expires_at)，无效/过期返回 None。"""
        if not token or not isinstance(token, str):
            return None
        token_hash = hash_session_token(token)
        record = self.db.get_session(token_hash)
        if record is None:
            return None
        if float(record["expires_at"]) <= self.now():
            self.db.delete_session(token_hash)
            return None
        return str(record["username"]), float(record["expires_at"])

    def logout(self, token: str | None) -> bool:
        if not token or not isinstance(token, str):
            return False
        return self.db.delete_session(hash_session_token(token))
