"""网页登录鉴权测试：密码哈希、会话 Cookie、限流、改密码、默认账号与持久化。"""

from __future__ import annotations

import hashlib
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from fakes import FakeAutomation, FakeDetector, FakeLogin
from wechatip.auth import (
    COOKIE_NAME,
    PASSWORD_ALGO,
    AuthError,
    AuthService,
    LoginRateLimiter,
    hash_password,
    hash_session_token,
    verify_password,
)
from wechatip.config import Settings
from wechatip.db import Database
from wechatip.main import create_app
from wechatip.session import SessionStore

DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "admin123456"
LOW_ITER = 1000


def raw_db_bytes(path: Path) -> bytes:
    """把 SQLite 主文件及 WAL/SHM 一起读出来，用于断言明文密码不落盘。"""
    chunks = []
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            chunks.append(candidate.read_bytes())
    return b"".join(chunks)


@asynccontextmanager
async def auth_env(
    tmp_path,
    *,
    settings_overrides: dict | None = None,
    data_dir: Path | None = None,
    clock: list[float] | None = None,
):
    overrides = {"pbkdf2_iterations": LOW_ITER}
    overrides.update(settings_overrides or {})
    settings = Settings(
        data_dir=data_dir or (tmp_path / "data"),
        scheduler_enabled=False,
        **overrides,
    )
    db = Database(settings.db_path)
    session = SessionStore(settings.session_path)
    detector = FakeDetector()
    automation = FakeAutomation(session, db)
    login_mgr = FakeLogin()
    app = create_app(
        settings,
        detector=detector,
        automation=automation,
        login_manager=login_mgr,
        start_scheduler=False,
        auth_clock=(lambda: clock[0]) if clock is not None else None,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield SimpleNamespace(
                app=app,
                client=client,
                db=db,
                settings=settings,
                session=session,
                automation=automation,
                login=login_mgr,
            )
    db.close()


async def do_login(client, username=DEFAULT_USERNAME, password=DEFAULT_PASSWORD, headers=None):
    return await client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers=headers or {},
    )


def set_cookie_header(response: httpx.Response) -> str:
    return response.headers.get("set-cookie", "")


class TestPasswordHashing:
    def test_hash_record_shape_and_verify(self):
        record = hash_password("Secret#Pass1", iterations=LOW_ITER)
        assert record["algo"] == PASSWORD_ALGO == "pbkdf2_sha256"
        assert record["iterations"] == LOW_ITER
        assert len(bytes.fromhex(record["salt_hex"])) == 16
        assert len(bytes.fromhex(record["hash_hex"])) == 32
        assert "Secret#Pass1" not in json.dumps(record)
        assert verify_password("Secret#Pass1", record) is True
        assert verify_password("Secret#Pass2", record) is False
        assert verify_password("", record) is False

    def test_salt_is_random_per_hash(self):
        a = hash_password("SamePassword", iterations=LOW_ITER)
        b = hash_password("SamePassword", iterations=LOW_ITER)
        assert a["salt_hex"] != b["salt_hex"]
        assert a["hash_hex"] != b["hash_hex"]
        assert verify_password("SamePassword", a) and verify_password("SamePassword", b)

    def test_malformed_record_is_rejected(self):
        for record in (
            None,
            {},
            {"algo": "md5", "iterations": 1, "salt_hex": "00", "hash_hex": "00"},
            {"algo": PASSWORD_ALGO, "iterations": 0, "salt_hex": "00", "hash_hex": "00"},
            {"algo": PASSWORD_ALGO, "iterations": LOW_ITER, "salt_hex": "zz", "hash_hex": "00"},
            {"algo": PASSWORD_ALGO, "iterations": LOW_ITER, "salt_hex": "00", "hash_hex": ""},
        ):
            assert verify_password("anything", record) is False

    def test_session_token_hash(self):
        token = "raw-session-token-value"
        hashed = hash_session_token(token)
        assert hashed == hashlib.sha256(token.encode()).hexdigest()
        assert hashed != token and token not in hashed


class TestAuthServiceUnit:
    def _service(self, tmp_path, **overrides):
        defaults = {"data_dir": tmp_path / "unit-data", "pbkdf2_iterations": LOW_ITER}
        defaults.update(overrides)
        settings = Settings(**defaults)
        db = Database(settings.db_path)
        return settings, db, AuthService(settings, db)

    def test_default_password_hash_not_plaintext_on_disk(self, tmp_path):
        settings, db, svc = self._service(tmp_path)
        svc.ensure_initialized()
        record = db.get_password_record()
        assert record is not None
        assert record["algo"] == PASSWORD_ALGO
        assert record["iterations"] == LOW_ITER
        assert record["hash_hex"] != DEFAULT_PASSWORD
        assert verify_password(DEFAULT_PASSWORD, record) is True
        assert svc.verify_credentials("admin", DEFAULT_PASSWORD) is True
        assert svc.verify_credentials("admin", "wrong-password") is False
        assert svc.verify_credentials("other", DEFAULT_PASSWORD) is False
        # 幂等：再次初始化不会重写盐
        svc.ensure_initialized()
        assert db.get_password_record()["salt_hex"] == record["salt_hex"]
        db_path = db.path
        db.close()
        raw = raw_db_bytes(db_path)
        assert DEFAULT_PASSWORD.encode() not in raw
        assert record["hash_hex"].encode() in raw  # 只有加盐哈希落盘
        assert record["salt_hex"].encode() in raw

    def test_env_initial_password_only_before_custom_password(self, tmp_path):
        settings, db, svc = self._service(tmp_path, initial_password="InitPass#2024")
        svc.ensure_initialized()
        assert svc.verify_credentials("admin", "InitPass#2024") is True
        assert svc.verify_credentials("admin", DEFAULT_PASSWORD) is False

        # 换一个环境变量值重启：已有初始哈希后不再受影响
        svc2 = AuthService(
            Settings(data_dir=tmp_path / "unit-data", pbkdf2_iterations=LOW_ITER, initial_password="OtherEnv#999"),
            db,
        )
        svc2.ensure_initialized()
        assert svc2.verify_credentials("admin", "InitPass#2024") is True
        assert svc2.verify_credentials("admin", "OtherEnv#999") is False

        # 自定义修改后：旧的初始密码失效
        revoked = svc2.change_password("InitPass#2024", "Changed#456", "Changed#456", keep_token=None)
        assert revoked == 0
        assert svc2.verify_credentials("admin", "InitPass#2024") is False
        assert svc2.verify_credentials("admin", "Changed#456") is True
        svc3 = AuthService(
            Settings(data_dir=tmp_path / "unit-data", pbkdf2_iterations=LOW_ITER, initial_password="InitPass#2024"),
            db,
        )
        assert svc3.verify_credentials("admin", "Changed#456") is True
        assert svc3.verify_credentials("admin", "InitPass#2024") is False
        db.close()

    def test_sessions_create_validate_expire_revoke(self, tmp_path):
        clock = [1000.0]
        settings = Settings(
            data_dir=tmp_path / "unit-data", pbkdf2_iterations=LOW_ITER, session_ttl=600
        )
        db = Database(settings.db_path)
        svc = AuthService(settings, db, now=lambda: clock[0])
        svc.ensure_initialized()
        result = svc.login(DEFAULT_USERNAME, DEFAULT_PASSWORD, "10.0.0.1")
        assert result.ok is True and result.token and result.username == "admin"
        assert result.expires_at == 1600.0
        assert result.token != hash_session_token(result.token)
        record = db.get_session(hash_session_token(result.token))
        assert record is not None and record["username"] == "admin"
        assert result.token not in json.dumps(record)  # 库里只存 token 哈希
        assert svc.validate_token(result.token) == ("admin", 1600.0)
        assert svc.validate_token("bogus-token") is None
        assert svc.validate_token(None) is None

        clock[0] = 1599.0
        assert svc.validate_token(result.token) is not None
        clock[0] = 1600.0  # 到期
        assert svc.validate_token(result.token) is None
        assert db.count_sessions() == 0  # 过期会话在验证时清理

        second = svc.login(DEFAULT_USERNAME, DEFAULT_PASSWORD, "10.0.0.1")
        assert second.ok and svc.validate_token(second.token) is not None
        assert svc.logout(second.token) is True
        assert svc.validate_token(second.token) is None
        assert svc.logout(second.token) is False
        db.close()

    def test_change_password_invalidates_other_sessions_keeps_current(self, tmp_path):
        settings = Settings(data_dir=tmp_path / "unit-data", pbkdf2_iterations=LOW_ITER)
        db = Database(settings.db_path)
        svc = AuthService(settings, db)
        svc.ensure_initialized()
        first = svc.login(DEFAULT_USERNAME, DEFAULT_PASSWORD, "10.0.0.1")
        second = svc.login(DEFAULT_USERNAME, DEFAULT_PASSWORD, "10.0.0.2")
        assert first.ok and second.ok

        with pytest.raises(AuthError, match="当前密码不正确"):
            svc.change_password("wrong", "NewPass#2026", "NewPass#2026", keep_token=first.token)
        with pytest.raises(AuthError, match="8"):
            svc.change_password(DEFAULT_PASSWORD, "short7!", "short7!", keep_token=first.token)
        with pytest.raises(AuthError, match="不一致"):
            svc.change_password(DEFAULT_PASSWORD, "NewPass#2026", "OtherPass#2026", keep_token=first.token)
        with pytest.raises(AuthError, match="不能与当前密码相同"):
            svc.change_password(DEFAULT_PASSWORD, DEFAULT_PASSWORD, DEFAULT_PASSWORD, keep_token=first.token)
        assert db.count_sessions() == 2  # 失败的修改不影响现有会话

        old_record = db.get_password_record()
        revoked = svc.change_password(
            DEFAULT_PASSWORD, "NewPass#2026", "NewPass#2026", keep_token=first.token
        )
        assert revoked == 1
        assert svc.validate_token(first.token) is not None  # 当前会话保留
        assert svc.validate_token(second.token) is None  # 其它会话失效
        assert db.count_sessions() == 1
        assert svc.verify_credentials("admin", DEFAULT_PASSWORD) is False
        assert svc.verify_credentials("admin", "NewPass#2026") is True
        new_record = db.get_password_record()
        assert new_record["salt_hex"] != old_record["salt_hex"]
        assert new_record["hash_hex"] != old_record["hash_hex"]
        db_path = db.path
        db.close()
        raw = raw_db_bytes(db_path)
        assert b"NewPass#2026" not in raw
        assert DEFAULT_PASSWORD.encode() not in raw

    def test_rate_limiter_per_ip_and_account_with_clock(self, tmp_path):
        clock = [1000.0]
        limiter = LoginRateLimiter(max_fails=5, lock_seconds=300, now=lambda: clock[0])
        for _ in range(4):
            limiter.record_failure("1.1.1.1", "admin")
        assert limiter.retry_after("1.1.1.1", "admin") == 0
        limiter.record_failure("1.1.1.1", "admin")  # 第 5 次 → 锁定
        assert limiter.retry_after("1.1.1.1", "admin") == 300
        # 账号维度：换 IP 仍被锁
        assert limiter.retry_after("2.2.2.2", "admin") == 300
        # IP 维度：同 IP 换账号仍被锁
        assert limiter.retry_after("1.1.1.1", "someone") == 300
        # 无关组合不受影响
        assert limiter.retry_after("3.3.3.3", "other") == 0

        clock[0] += 299
        assert limiter.retry_after("1.1.1.1", "admin") == 1
        clock[0] += 2
        assert limiter.retry_after("1.1.1.1", "admin") == 0  # 锁到期自动解锁
        limiter.record_failure("1.1.1.1", "admin")
        assert limiter.retry_after("1.1.1.1", "admin") == 0  # 重新从 1 次开始计数
        assert limiter.retry_after("2.2.2.2", "admin") == 0  # 账号维度也解锁

        limiter.reset("1.1.1.1", "admin")
        for _ in range(4):
            limiter.record_failure("1.1.1.1", "admin")
        assert limiter.retry_after("1.1.1.1", "admin") == 0  # 重置后需重新累计

    def test_service_login_rate_limit_and_success_reset(self, tmp_path):
        clock = [5000.0]
        settings = Settings(
            data_dir=tmp_path / "unit-data",
            pbkdf2_iterations=LOW_ITER,
            auth_max_fails=3,
            auth_lock_seconds=120,
        )
        db = Database(settings.db_path)
        svc = AuthService(settings, db, now=lambda: clock[0])
        svc.ensure_initialized()
        for _ in range(3):
            failed = svc.login("admin", "bad-password", "10.0.0.9")
            assert failed.ok is False and failed.retry_after is None
            assert failed.error == "用户名或密码错误"
        locked = svc.login("admin", DEFAULT_PASSWORD, "10.0.0.9")
        assert locked.ok is False and locked.retry_after == 120
        assert "失败次数过多" in (locked.error or "") and "分钟" in (locked.error or "")
        clock[0] += 121
        ok = svc.login("admin", DEFAULT_PASSWORD, "10.0.0.9")
        assert ok.ok is True and ok.token

        # 成功后清零：再失败 2 次（<3）不会锁，第 3 次成功仍可登录
        assert svc.login("admin", "bad", "10.0.1.5").ok is False
        assert svc.login("admin", "bad", "10.0.1.5").ok is False
        assert svc.login("admin", DEFAULT_PASSWORD, "10.0.1.5").ok is True
        db.close()


class TestAuthApiBasics:
    async def test_health_public_and_me_unauthenticated(self, tmp_path):
        async with auth_env(tmp_path) as env:
            health = await env.client.get("/api/health")
            assert health.status_code == 200 and health.json() == {"ok": True}
            me = await env.client.get("/api/auth/me")
            assert me.status_code == 200
            assert me.json() == {"authenticated": False, "username": None, "expires_at": None}
            # 静态前端（登录页载体）不要求登录，也不会返回 401
            root = await env.client.get("/")
            assert root.status_code == 200
            assert root.status_code != 401

    @pytest.mark.parametrize(
        "method, path, body",
        [
            ("GET", "/api/status", None),
            ("GET", "/api/apps", None),
            ("GET", "/api/events", None),
            ("GET", "/api/events/cleanup", None),
            ("POST", "/api/events/cleanup", {"scope": "done"}),
            ("PATCH", "/api/events/cleanup", {"enabled": True}),
            ("GET", "/api/settings", None),
            ("GET", "/api/version", None),
            ("GET", "/api/openapi.json", None),
            ("GET", "/api/nope", None),
            ("POST", "/api/apps", {"input": "1000002"}),
            ("POST", "/api/apps/batch", {"input": "1000002"}),
            ("PATCH", "/api/apps/1000002", {"enabled": False}),
            ("DELETE", "/api/apps/1000002", None),
            ("POST", "/api/ip/check", None),
            ("POST", "/api/ip/update", None),
            ("POST", "/api/settings/notify/test", None),
            ("PATCH", "/api/settings", {"auto_update": False}),
            ("POST", "/api/login/start", None),
            ("POST", "/api/login/cancel", None),
            ("POST", "/api/logout", None),
            ("POST", "/api/auth/password", {"current_password": "x", "new_password": "y" * 10}),
        ],
    )
    async def test_protected_endpoints_require_login(self, tmp_path, method, path, body):
        async with auth_env(tmp_path) as env:
            res = await env.client.request(method, path, json=body)
            assert res.status_code == 401, f"{method} {path} -> {res.status_code}"
            detail = res.json()["detail"]
            assert "未登录" in detail or "登录" in detail
            assert res.headers.get("www-authenticate") == "Cookie"

    async def test_invalid_cookie_is_rejected_and_cleared(self, tmp_path):
        async with auth_env(tmp_path) as env:
            res = await env.client.get(
                "/api/status", headers={"Cookie": f"{COOKIE_NAME}=bogus-token-value"}
            )
            assert res.status_code == 401
            set_cookie = set_cookie_header(res).lower()
            assert COOKIE_NAME in set_cookie
            assert "max-age=0" in set_cookie

    async def test_login_success_sets_cookie_and_unlocks_api(self, tmp_path):
        async with auth_env(tmp_path) as env:
            res = await do_login(env.client)
            assert res.status_code == 200
            data = res.json()
            assert data["ok"] is True and data["username"] == "admin"
            assert "token" not in data and "password" not in data
            assert isinstance(data["expires_at"], float)
            cookie_header = set_cookie_header(res)
            low = cookie_header.lower()
            assert f"{COOKIE_NAME}=" in cookie_header
            assert "httponly" in low
            assert "path=/" in low
            assert "samesite=lax" in low
            assert "max-age=604800" in low  # 默认 7 天
            assert "secure" not in low  # HTTP 部署不强制 Secure
            token_value = cookie_header.split(";", 1)[0].split("=", 1)[1]
            assert len(token_value) >= 32

            me = await env.client.get("/api/auth/me")
            assert me.json()["authenticated"] is True
            assert me.json()["username"] == "admin"
            # 登录后可访问受保护接口
            assert (await env.client.get("/api/status")).status_code == 200
            assert (await env.client.get("/api/apps")).status_code == 200
            assert (await env.client.get("/api/settings")).status_code == 200
            # 数据库只存 token 哈希，不存明文 token
            assert env.db.get_session(hash_session_token(token_value)) is not None
            assert token_value not in json.dumps(env.db.list_events(limit=20))
            raw = raw_db_bytes(env.db.path)
            assert token_value.encode() not in raw

    async def test_https_request_gets_secure_cookie(self, tmp_path):
        async with auth_env(tmp_path) as env:
            res = await do_login(env.client, headers={"X-Forwarded-Proto": "https"})
            assert res.status_code == 200
            low = set_cookie_header(res).lower()
            assert "secure" in low and "httponly" in low

    async def test_wrong_username_or_password(self, tmp_path):
        async with auth_env(tmp_path) as env:
            bad_user = await do_login(env.client, username="nobody", password=DEFAULT_PASSWORD)
            assert bad_user.status_code == 401
            assert bad_user.json()["detail"] == "用户名或密码错误"
            assert set_cookie_header(bad_user) == ""
            bad_pass = await do_login(env.client, password="wrong-password")
            assert bad_pass.status_code == 401
            assert bad_pass.json()["detail"] == "用户名或密码错误"
            assert (await env.client.get("/api/status")).status_code == 401
            events = json.dumps(env.db.list_events(limit=50), ensure_ascii=False)
            assert "登录失败" in events
            assert "wrong-password" not in events and DEFAULT_PASSWORD not in events


class TestAuthRateLimitApi:
    async def test_lockout_429_then_unlock_and_success_reset(self, tmp_path):
        clock = [2000.0]
        async with auth_env(tmp_path, clock=clock) as env:
            for _ in range(5):
                res = await do_login(env.client, password="bad-password")
                assert res.status_code == 401
            # 第 6 次即使密码正确也返回 429（已锁定）
            locked = await do_login(env.client)
            assert locked.status_code == 429
            detail = locked.json()["detail"]
            assert "失败次数过多" in detail and "分钟" in detail
            retry_after = int(locked.headers["retry-after"])
            assert 1 <= retry_after <= 300
            assert set_cookie_header(locked) == ""

            # 账号维度锁定：换 IP 仍被锁
            other_ip = await do_login(
                env.client, headers={"X-Forwarded-For": "10.9.9.9"}
            )
            assert other_ip.status_code == 429
            # IP 维度锁定：同 IP 换用户名也被锁（不影响账号状态判定顺序，仍是 429）
            other_user = await do_login(env.client, username="someone", password="whatever")
            assert other_user.status_code == 429

            # 锁到期后解锁
            clock[0] += 301
            ok = await do_login(env.client)
            assert ok.status_code == 200

            # 成功后清零：4 次失败 + 1 次成功 + 4 次失败仍不锁
            await env.client.post("/api/auth/logout")
            for _ in range(4):
                assert (await do_login(env.client, password="bad")).status_code == 401
            assert (await do_login(env.client)).status_code == 200
            await env.client.post("/api/auth/logout")
            for _ in range(4):
                assert (await do_login(env.client, password="bad")).status_code == 401
            final = await do_login(env.client)
            assert final.status_code == 200

    async def test_lockout_is_per_ip_for_other_accounts(self, tmp_path):
        clock = [3000.0]
        async with auth_env(
            tmp_path, clock=clock, settings_overrides={"username": "boss"}
        ) as env:
            for _ in range(5):
                assert (await do_login(env.client, username="xxx", password="bad")).status_code == 401
            # 同 IP 即使账号正确也被 IP 维度锁定
            assert (await do_login(env.client, username="boss")).status_code == 429
            # 换 IP 且换账号（但该账号不存在）不受账号锁定影响 → 401 而不是 429
            fresh = await do_login(
                env.client, username="another", password="bad", headers={"X-Forwarded-For": "8.8.8.8"}
            )
            assert fresh.status_code == 401


class TestAuthLogoutAndPassword:
    async def test_logout_invalidates_token_and_clears_cookie(self, tmp_path):
        async with auth_env(tmp_path) as env:
            res = await do_login(env.client)
            token = set_cookie_header(res).split(";", 1)[0].split("=", 1)[1]
            assert (await env.client.get("/api/auth/me")).json()["authenticated"] is True

            logout = await env.client.post("/api/auth/logout")
            assert logout.status_code == 200 and logout.json()["ok"] is True
            low = set_cookie_header(logout).lower()
            assert COOKIE_NAME in low and "max-age=0" in low
            assert (await env.client.get("/api/auth/me")).json()["authenticated"] is False
            assert (await env.client.get("/api/status")).status_code == 401
            # 旧 token 无论通过 Cookie 还是重放都失效
            replay = await env.client.get(
                "/api/status", headers={"Cookie": f"{COOKIE_NAME}={token}"}
            )
            assert replay.status_code == 401
            assert env.db.count_sessions() == 0
            events = json.dumps(env.db.list_events(limit=50), ensure_ascii=False)
            assert "退出登录（网页会话）" in events
            assert token not in events and DEFAULT_PASSWORD not in events

    async def test_password_change_flow_and_other_sessions_invalidated(self, tmp_path):
        async with auth_env(tmp_path) as env:
            app = env.app
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client_b, httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as anonymous:
                # 未登录不能改密码
                unauth = await anonymous.post(
                    "/api/auth/password",
                    json={"current_password": DEFAULT_PASSWORD, "new_password": "StrongPass#2026"},
                )
                assert unauth.status_code == 401

                res_a = await do_login(env.client)
                res_b = await do_login(client_b)
                assert res_a.status_code == 200 and res_b.status_code == 200
                token_a = set_cookie_header(res_a).split(";", 1)[0].split("=", 1)[1]
                old_record = env.db.get_password_record()

                async def change(payload):
                    return await env.client.post("/api/auth/password", json=payload)

                wrong_current = await change(
                    {"current_password": "wrong", "new_password": "StrongPass#2026", "confirm_password": "StrongPass#2026"}
                )
                assert wrong_current.status_code == 400
                assert "当前密码不正确" in wrong_current.json()["detail"]

                short = await change(
                    {"current_password": DEFAULT_PASSWORD, "new_password": "1234567", "confirm_password": "1234567"}
                )
                assert short.status_code == 400
                assert "8" in short.json()["detail"]

                mismatch = await change(
                    {"current_password": DEFAULT_PASSWORD, "new_password": "StrongPass#2026", "confirm_password": "Other#2026"}
                )
                assert mismatch.status_code == 400
                assert "不一致" in mismatch.json()["detail"]

                same = await change(
                    {"current_password": DEFAULT_PASSWORD, "new_password": DEFAULT_PASSWORD, "confirm_password": DEFAULT_PASSWORD}
                )
                assert same.status_code == 400
                assert "不能与当前密码相同" in same.json()["detail"]

                # 失败的修改不影响两个会话
                assert (await env.client.get("/api/auth/me")).json()["authenticated"] is True
                assert (await client_b.get("/api/auth/me")).json()["authenticated"] is True

                new_password = "StrongPass#2026"
                ok = await change(
                    {
                        "current_password": DEFAULT_PASSWORD,
                        "new_password": new_password,
                        "confirm_password": new_password,
                    }
                )
                assert ok.status_code == 200
                body = ok.json()
                assert body["ok"] is True and body["revoked_sessions"] == 1
                assert "密码已修改" in body["message"]
                assert new_password not in ok.text and DEFAULT_PASSWORD not in ok.text

                # 当前会话保留，其它会话失效
                assert (await env.client.get("/api/auth/me")).json()["authenticated"] is True
                assert (await env.client.get("/api/status")).status_code == 200
                assert (await client_b.get("/api/auth/me")).json()["authenticated"] is False
                assert (await client_b.get("/api/status")).status_code == 401
                assert env.db.count_sessions() == 1

                # 旧密码失效、新密码可登录、用户名不变
                assert (await anonymous.post(
                    "/api/auth/login", json={"username": "admin", "password": DEFAULT_PASSWORD}
                )).status_code == 401
                relogin = await anonymous.post(
                    "/api/auth/login", json={"username": "admin", "password": new_password}
                )
                assert relogin.status_code == 200
                assert relogin.json()["username"] == "admin"

                new_record = env.db.get_password_record()
                assert new_record["salt_hex"] != old_record["salt_hex"]
                assert new_record["hash_hex"] != old_record["hash_hex"]
                events = json.dumps(env.db.list_events(limit=50), ensure_ascii=False)
                assert "修改了登录密码" in events
                assert new_password not in events and DEFAULT_PASSWORD not in events
                assert old_record["hash_hex"] not in events
                assert token_a not in events

        raw = raw_db_bytes(tmp_path / "data" / "wechatip.db")
        assert new_password.encode() not in raw
        assert DEFAULT_PASSWORD.encode() not in raw

    async def test_username_initial_from_env_and_editable(self, tmp_path):
        async with auth_env(tmp_path, settings_overrides={"username": "boss"}) as env:
            assert (await do_login(env.client, username="admin")).status_code == 401
            res = await do_login(env.client, username="boss")
            assert res.status_code == 200 and res.json()["username"] == "boss"
            me = await env.client.get("/api/auth/me")
            assert me.json()["username"] == "boss"

            # 页面可修改用户名：当前会话保持有效并显示新用户名
            changed = await env.client.post(
                "/api/auth/username", json={"username": "  alice  "}
            )
            assert changed.status_code == 200, changed.text
            assert changed.json()["ok"] is True
            assert changed.json()["username"] == "alice"
            me = await env.client.get("/api/auth/me")
            assert me.json()["authenticated"] is True
            assert me.json()["username"] == "alice"
            assert env.app.state.auth.username == "alice"
            events = json.dumps(env.db.list_events(limit=50), ensure_ascii=False)
            assert "修改了登录用户名为 alice" in events

            # 旧用户名立即失效，新用户名 + 原密码可登录
            assert (await do_login(env.client, username="boss")).status_code == 401
            relogin = await do_login(env.client, username="alice")
            assert relogin.status_code == 200 and relogin.json()["username"] == "alice"

            # 校验失败返回 400 中文，且不改变当前用户名
            for bad in ("", "   ", "bad name", "a" * 65, "中文名", "abc/def"):
                bad_res = await env.client.post("/api/auth/username", json={"username": bad})
                assert bad_res.status_code == 400, bad
                assert bad_res.json()["detail"]
            assert (await env.client.get("/api/auth/me")).json()["username"] == "alice"
            # 修改为相同用户名：幂等成功
            same = await env.client.post("/api/auth/username", json={"username": "alice"})
            assert same.status_code == 200 and same.json()["username"] == "alice"

            # 改密码不改变用户名
            ok = await env.client.post(
                "/api/auth/password",
                json={
                    "current_password": DEFAULT_PASSWORD,
                    "new_password": "AlicePass#2026",
                    "confirm_password": "AlicePass#2026",
                },
            )
            assert ok.status_code == 200
            assert (await env.client.get("/api/auth/me")).json()["username"] == "alice"
            assert (await do_login(env.client, username="alice", password="AlicePass#2026")).status_code == 200

    async def test_username_requires_login(self, tmp_path):
        async with auth_env(tmp_path) as env:
            res = await env.client.post("/api/auth/username", json={"username": "hacker"})
            assert res.status_code == 401
            assert env.app.state.auth.username == "admin"

    async def test_initial_username_env_and_persistence_across_restart(self, tmp_path):
        data_dir = tmp_path / "username-data"
        async with auth_env(
            tmp_path, data_dir=data_dir, settings_overrides={"username": "boss"}
        ) as env:
            assert (await do_login(env.client, username="boss")).status_code == 200
            renamed = await env.client.post("/api/auth/username", json={"username": "alice"})
            assert renamed.status_code == 200

        # 重启后以数据库里保存的用户名为准；环境变量只作为首次初始值
        async with auth_env(
            tmp_path, data_dir=data_dir, settings_overrides={"username": "someoneelse"}
        ) as env2:
            assert (await do_login(env2.client, username="someoneelse")).status_code == 401
            assert (await do_login(env2.client, username="boss")).status_code == 401
            ok = await do_login(env2.client, username="alice")
            assert ok.status_code == 200 and ok.json()["username"] == "alice"

    async def test_initial_password_env_and_persistence_across_restart(self, tmp_path):
        data_dir = tmp_path / "persist-data"
        async with auth_env(
            tmp_path,
            data_dir=data_dir,
            settings_overrides={"initial_password": "InitPass#2024"},
        ) as env:
            assert (await do_login(env.client)).status_code == 401  # 默认密码不生效
            assert (await do_login(env.client, password="InitPass#2024")).status_code == 200
            changed = await env.client.post(
                "/api/auth/password",
                json={
                    "current_password": "InitPass#2024",
                    "new_password": "Persist#2026",
                    "confirm_password": "Persist#2026",
                },
            )
            assert changed.status_code == 200

        # 重启（同一 data 目录），即使环境变量换了初始密码也不影响已保存密码
        async with auth_env(
            tmp_path,
            data_dir=data_dir,
            settings_overrides={"initial_password": "Another#888"},
        ) as env2:
            assert (await do_login(env2.client)).status_code == 401  # 默认/初始都不再生效
            assert (await do_login(env2.client, password="InitPass#2024")).status_code == 401
            assert (await do_login(env2.client, password="Another#888")).status_code == 401
            ok = await do_login(env2.client, password="Persist#2026")
            assert ok.status_code == 200
            assert ok.json()["username"] == "admin"

    async def test_session_expiry_and_ttl_env(self, tmp_path):
        clock = [4000.0]
        async with auth_env(
            tmp_path, clock=clock, settings_overrides={"session_ttl": 3600}
        ) as env:
            res = await do_login(env.client)
            assert res.status_code == 200
            assert res.json()["expires_at"] == 4000.0 + 3600
            assert "max-age=3600" in set_cookie_header(res).lower()
            assert (await env.client.get("/api/auth/me")).json()["authenticated"] is True

            clock[0] += 3599
            assert (await env.client.get("/api/auth/me")).json()["authenticated"] is True
            clock[0] += 2  # 超过有效期
            me = await env.client.get("/api/auth/me")
            assert me.json()["authenticated"] is False
            assert (await env.client.get("/api/status")).status_code == 401
            assert env.db.count_sessions() == 0

    async def test_default_password_works_out_of_box(self, tmp_path):
        async with auth_env(tmp_path) as env:
            res = await do_login(env.client, username="admin", password="admin123456")
            assert res.status_code == 200
            assert res.json()["username"] == "admin"

    async def test_no_secrets_in_events_or_db_files(self, tmp_path):
        async with auth_env(tmp_path) as env:
            await do_login(env.client, username="admin", password="wrong")
            res = await do_login(env.client)
            token = set_cookie_header(res).split(";", 1)[0].split("=", 1)[1]
            await env.client.post("/api/auth/logout")
            dump = json.dumps(env.db.list_events(limit=100), ensure_ascii=False)
            for secret in (DEFAULT_PASSWORD, "wrong", token, "pbkdf2_sha256"):
                assert secret not in dump
            raw = raw_db_bytes(env.db.path)
            assert DEFAULT_PASSWORD.encode() not in raw
            assert token.encode() not in raw
            record = env.db.get_password_record()
            assert record is not None and record["hash_hex"] not in dump
