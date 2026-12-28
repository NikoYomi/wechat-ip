"""企业微信通知功能测试：Notifier（真实 httpx 调本地 mock API）、配置校验、通知触发流程。"""

from __future__ import annotations

import asyncio
import base64
import inspect
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from fakes import FakeAutomation, FakeDetector, FakeNotifyLogin, ok_detection
from mock_wecom import PNG_BYTES
from mock_wecom_api import MockWecomApiServer, MockWecomApiState
from wechatip.config import Settings
from wechatip.db import Database
from wechatip.notify import (
    LOGOUT_SUPPRESS_KV_KEY,
    NOTIFY_KV_KEY,
    NOTIFY_USER_CONFIG_MARKER_KV_KEY,
    NotifyConfig,
    NotifyCoordinator,
    NotifyError,
    WeComNotifier,
    decode_qr_data_url,
    load_notify_config,
    public_notify_settings,
)
from wechatip.session import SessionStore
from wechatip.wecom import FAILURE_NEED_RECEIVE_CONFIG, UpdateResult

pytestmark = pytest.mark.asyncio

CORPID = "wwtestcorp"
SECRET = "test-secret-abc123"
AGENT = 1000002
BASE = "http://192.0.2.50:8723"
QR_DATA_URL = "data:image/png;base64," + base64.b64encode(PNG_BYTES).decode("ascii")


@pytest.fixture
def mock_api():
    state = MockWecomApiState(corpid=CORPID, secret=SECRET, agent_id=AGENT)
    server = MockWecomApiServer(state).start()
    try:
        yield state, server.origin
    finally:
        server.close()


async def eventually(predicate, timeout: float = 5.0, interval: float = 0.02, message: str = "条件"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if inspect.isawaitable(result):
            result = await result
        if result:
            return result
        await asyncio.sleep(interval)
    raise AssertionError(f"等待超时：{message}")


def make_cfg(**overrides) -> NotifyConfig:
    values = dict(
        enabled=True,
        corpid=CORPID,
        agent_id=AGENT,
        secret=SECRET,
        touser="@all",
        base_url=BASE,
        max_qr_pushes=5,
        min_interval=30,
    )
    values.update(overrides)
    return NotifyConfig(**values)


@asynccontextmanager
async def coordinator_env(tmp_path, mock_origin: str, *, session_exists: bool = True, **overrides):
    kwargs = dict(
        data_dir=tmp_path / "data",
        wecom_api_origin=mock_origin,
        notify_enabled=True,
        notify_corpid=CORPID,
        notify_agent_id=AGENT,
        notify_secret=SECRET,
        notify_touser="@all",
        notify_base_url=BASE,
        notify_max_qr_pushes=3,
        notify_min_interval=0,
    )
    kwargs.update(overrides)
    settings = Settings(**kwargs)
    db = Database(settings.db_path)
    session = SessionStore(settings.session_path)
    if session_exists:
        session.save({"cookies": [{"name": "sid", "value": "fake"}], "origins": []})
    login = FakeNotifyLogin(QR_DATA_URL)
    coord = NotifyCoordinator(
        settings, db, session, SimpleNamespace(), login, poll_interval=0.02
    )
    try:
        yield SimpleNamespace(
            coord=coord, db=db, session=session, login=login, settings=settings
        )
    finally:
        await coord.shutdown()
        db.close()


@asynccontextmanager
async def notify_api_env(
    tmp_path,
    mock_origin: str,
    *,
    session_cookie: str | None = None,
    keepalive_ok: bool = True,
    **overrides,
):
    kwargs = dict(
        data_dir=tmp_path / "data",
        scheduler_enabled=False,
        wecom_api_origin=mock_origin,
        pbkdf2_iterations=1000,
    )
    kwargs.update(overrides)
    settings = Settings(**kwargs)
    db = Database(settings.db_path)
    session = SessionStore(settings.session_path)
    if session_cookie:
        session.save(
            {
                "cookies": [
                    {"name": "sid", "value": session_cookie, "domain": "127.0.0.1", "path": "/"}
                ],
                "origins": [],
            }
        )
    detector = FakeDetector()
    automation = FakeAutomation(session, db)
    automation.keepalive_ok = keepalive_ok
    login = FakeNotifyLogin(QR_DATA_URL)
    from wechatip.main import create_app

    app = create_app(
        settings,
        detector=detector,
        automation=automation,
        login_manager=login,
        start_scheduler=False,
        notify_poll_interval=0.02,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            login_res = await client.post(
                "/api/auth/login", json={"username": "admin", "password": "admin123456"}
            )
            assert login_res.status_code == 200, login_res.text
            yield SimpleNamespace(
                app=app,
                client=client,
                db=db,
                session=session,
                detector=detector,
                automation=automation,
                login=login,
                settings=settings,
                notify=app.state.notify,
            )
    db.close()


def event_messages(db: Database) -> list[str]:
    return [event["message"] for event in db.list_events(limit=200)]


class TestWeComNotifier:
    async def test_send_text_caches_token_and_builds_body(self, mock_api):
        state, origin = mock_api
        notifier = WeComNotifier(origin)
        cfg = make_cfg(touser="zhangsan|lisi")
        try:
            await notifier.send_text(cfg, "hello")
            await notifier.send_text(cfg, "world")
        finally:
            await notifier.aclose()
        assert state.token_requests == [{"corpid": CORPID, "corpsecret": SECRET}]
        assert len(state.messages) == 2
        first = state.messages[0]
        assert first == {
            "touser": "zhangsan|lisi",
            "msgtype": "text",
            "agentid": AGENT,
            "text": {"content": "hello"},
            "safe": 0,
        }
        assert state.token_requests and "access_token" not in str(state.token_requests[0])

    async def test_textcard_and_image_upload_flow(self, mock_api):
        state, origin = mock_api
        notifier = WeComNotifier(origin)
        cfg = make_cfg()
        try:
            await notifier.send_textcard(
                cfg, title="WeChatIP 登录已失效", description="请扫码", url=f"{BASE}/?login=1"
            )
            media_id = await notifier.upload_image(cfg, PNG_BYTES)
            await notifier.send_image(cfg, media_id)
        finally:
            await notifier.aclose()
        assert state.message_types() == ["textcard", "image"]
        card = state.cards()[0]
        assert card["title"] == "WeChatIP 登录已失效"
        assert card["url"] == f"{BASE}/?login=1"
        assert card["btntxt"] == "打开 WeChatIP"
        assert state.uploads[0]["filename"] == "wechatip_qrcode.png"
        assert state.uploads[0]["content_type"] == "image/png"
        assert state.uploads[0]["type"] == "image"
        assert state.uploads[0]["data"] == PNG_BYTES
        assert media_id == "mock-media-1"
        assert state.images()[0]["media_id"] == "mock-media-1"
        # 三次调用复用同一个缓存的 access_token
        assert len(state.token_requests) == 1

    async def test_token_invalid_40014_triggers_refresh_and_retry(self, mock_api):
        state, origin = mock_api
        notifier = WeComNotifier(origin)
        try:
            await notifier.send_text(make_cfg(), "first")  # 拿 token 并成功发送
            assert len(state.token_requests) == 1
            state.token_expire_on_next_send = True
            await notifier.send_text(make_cfg(), "second")  # 第一次 40014 → 刷新 token 重试
        finally:
            await notifier.aclose()
        assert len(state.token_requests) == 2
        assert state.texts() == ["first", "second"]

    async def test_token_cache_expires_by_ttl(self, mock_api):
        state, origin = mock_api
        clock = [1000.0]
        notifier = WeComNotifier(origin, now=lambda: clock[0])
        cfg = make_cfg()
        try:
            await notifier.send_text(cfg, "a")
            assert len(state.token_requests) == 1
            clock[0] = 5000.0
            await notifier.send_text(cfg, "b")  # 仍在有效期内，复用
            assert len(state.token_requests) == 1
            clock[0] = 1000.0 + 7200 - 30  # 进入 60 秒缓冲期，提前刷新
            await notifier.send_text(cfg, "c")
            assert len(state.token_requests) == 2
        finally:
            await notifier.aclose()

    async def test_errors_are_readable_and_never_leak_secret(self, mock_api):
        state, origin = mock_api
        notifier = WeComNotifier(origin)
        cfg = make_cfg()
        try:
            # gettoken 返回错误码
            state.token_error = (40013, "invalid corpid")
            with pytest.raises(NotifyError) as excinfo:
                await notifier.send_text(cfg, "x")
            assert excinfo.value.errcode == 40013
            message = str(excinfo.value)
            assert "invalid corpid" in message and "40013" in message
            assert SECRET not in message and CORPID not in message

            state.token_error = None
            # send 返回错误码（如 IP 不在白名单）
            state.send_error = (60020, "not allow to access from your ip")
            with pytest.raises(NotifyError) as excinfo:
                await notifier.send_text(cfg, "x")
            assert excinfo.value.errcode == 60020
            assert "60020" in str(excinfo.value) and "not allow to access" in str(excinfo.value)

            state.send_error = None
            # 接收人无效（errcode=0 但 invaliduser 非空）
            state.invalid_user = "ghost"
            with pytest.raises(NotifyError) as excinfo:
                await notifier.send_text(cfg, "x")
            assert "ghost" in str(excinfo.value) and "接收人无效" in str(excinfo.value)

            state.invalid_user = ""
            # 错误 Secret：gettoken 返回 invalid credential，错误消息里不能出现 Secret
            bad_cfg = make_cfg(secret="wrong-secret-value")
            with pytest.raises(NotifyError) as excinfo:
                await notifier.send_text(bad_cfg, "x")
            assert "invalid credential" in str(excinfo.value)
            assert "wrong-secret-value" not in str(excinfo.value)

            # HTTP 网关错误
            notifier.invalidate_token(CORPID, SECRET)
            state.token_http_status = 502
            with pytest.raises(NotifyError) as excinfo:
                await notifier.send_text(cfg, "x")
            assert "HTTP 502" in str(excinfo.value)
            assert SECRET not in str(excinfo.value)
        finally:
            await notifier.aclose()

    async def test_send_test_success_failure_and_incomplete(self, mock_api):
        state, origin = mock_api
        notifier = WeComNotifier(origin)
        try:
            ok, message = await notifier.send_test(make_cfg())
            assert ok is True
            assert "已发送" in message
            sent = state.texts()[0]
            assert "测试" in sent and BASE in sent

            state.send_error = (81013, "user & party & tag all invalid")
            ok, message = await notifier.send_test(make_cfg())
            assert ok is False
            assert "发送失败" in message and "81013" in message
            assert SECRET not in message

            ok, message = await notifier.send_test(make_cfg(secret=""))
            assert ok is False
            assert "应用 Secret" in message
        finally:
            await notifier.aclose()

    async def test_upload_failure_reported(self, mock_api):
        state, origin = mock_api
        notifier = WeComNotifier(origin)
        try:
            state.upload_error = (40009, "invalid image size")
            with pytest.raises(NotifyError) as excinfo:
                await notifier.upload_image(make_cfg(), PNG_BYTES)
            assert "40009" in str(excinfo.value) and "invalid image size" in str(excinfo.value)
        finally:
            await notifier.aclose()


class TestNotifyConfig:
    async def test_env_defaults_and_kv_overrides(self, tmp_path):
        settings = Settings(
            data_dir=tmp_path / "data",
            notify_corpid="envcorp",
            notify_agent_id=42,
            notify_secret="env-secret",
            notify_touser="@all",
            notify_base_url="http://env.example:8723/",
        )
        db = Database(settings.db_path)
        try:
            cfg = load_notify_config(settings, db)
            assert cfg.corpid == "envcorp" and cfg.agent_id == 42
            assert cfg.secret == "env-secret" and cfg.base_url == "http://env.example:8723"
            assert cfg.enabled is False
            assert cfg.configured is True

            db.set_kv(NOTIFY_KV_KEY, {"touser": "u1|u2", "enabled": True})
            cfg = load_notify_config(settings, db)
            assert cfg.touser == "u1|u2" and cfg.enabled is True
            assert cfg.corpid == "envcorp" and cfg.secret == "env-secret"  # 其余仍取 env

            # 旧数据里的 base_url="" 视为未设置，回退环境变量默认值（不能顶掉 env）
            db.set_kv(NOTIFY_KV_KEY, {"base_url": ""})
            assert load_notify_config(settings, db).base_url == "http://env.example:8723"

            db.set_kv(NOTIFY_KV_KEY, {"secret": "   "})
            assert load_notify_config(settings, db).secret == "env-secret"  # 空白不覆盖
        finally:
            db.close()

    async def test_public_settings_never_contains_secret(self):
        public = public_notify_settings(make_cfg(secret="super-secret-xyz"), active=True, pushes=2)
        assert "super-secret-xyz" not in str(public)
        assert public["has_secret"] is True
        assert public["configured"] is True
        assert public["active"] is True and public["pushes"] == 2
        assert "secret" not in public

    async def test_update_config_validation(self, tmp_path, mock_api):
        state, origin = mock_api
        async with coordinator_env(
            tmp_path, origin, notify_enabled=False, notify_corpid="", notify_agent_id=0,
            notify_secret="", notify_touser="@all", notify_base_url="",
        ) as env:
            coord = env.coord
            with pytest.raises(ValueError):
                await coord.update_config({"corpid": ""})
            with pytest.raises(ValueError):
                await coord.update_config({"agent_id": "abc"})
            with pytest.raises(ValueError):
                await coord.update_config({"agent_id": 0})
            with pytest.raises(ValueError):
                await coord.update_config({"touser": "bad user"})
            with pytest.raises(ValueError):
                await coord.update_config({"touser": ""})
            with pytest.raises(ValueError):
                await coord.update_config({"base_url": "ftp://example.com"})
            with pytest.raises(ValueError):
                await coord.update_config({"unknown_field": 1})
            with pytest.raises(ValueError) as excinfo:
                await coord.update_config({"enabled": "yes"})
            assert "布尔" in str(excinfo.value)

            # 启用前必须填齐必填项
            with pytest.raises(ValueError) as excinfo:
                await coord.update_config({"enabled": True})
            detail = str(excinfo.value)
            for label in ("企业ID", "应用 AgentId", "应用 Secret"):
                assert label in detail
            assert env.db.get_kv(NOTIFY_KV_KEY) is None  # 校验失败不落盘

            # 未启用时允许保存部分配置
            public = await coord.update_config(
                {"corpid": "ww1", "agent_id": "1000002", "secret": "s3cr3t-value"}
            )
            assert public["configured"] is True and public["has_secret"] is True
            assert "s3cr3t-value" not in str(public)
            assert env.db.get_kv(NOTIFY_KV_KEY)["agent_id"] == 1000002
            assert coord.config().secret == "s3cr3t-value"
            assert "企业微信通知设置已更新（未启用）" in event_messages(env.db)[0]

            with pytest.raises(ValueError) as excinfo:
                await coord.update_config({"enabled": True, "touser": "a b"})
            assert "接收人" in str(excinfo.value)

            public = await coord.update_config({"enabled": True, "touser": "zhangsan|lisi"})
            assert public["enabled"] is True and public["configured"] is True
            assert "s3cr3t-value" not in str(public)
            assert "企业微信通知设置已更新（已启用）" in event_messages(env.db)[0]

    async def test_update_config_empty_secret_keeps_existing(self, tmp_path, mock_api):
        state, origin = mock_api
        async with coordinator_env(tmp_path, origin) as env:
            coord = env.coord
            # 显式空字符串 / None 都不应清空或覆盖 Secret
            await coord.update_config({"secret": ""})
            assert coord.config().secret == SECRET
            await coord.update_config({"secret": None})
            assert coord.config().secret == SECRET
            await coord.update_config({"touser": "only-user"})
            assert coord.config().secret == SECRET
            # 旧 Secret 仍可用于发送（mock 校验期望 SECRET）
            ok, _ = await env.coord.notifier.send_test(coord.config())
            assert ok is True

            # 提供新 Secret 才覆盖
            await coord.update_config({"secret": "new-secret-456"})
            assert coord.config().secret == "new-secret-456"
            assert "new-secret-456" not in str(coord.public_settings())
            assert "new-secret-456" not in str(event_messages(env.db))


class TestNotifyCoordinator:
    async def test_pushes_qr_and_textcard_once_per_qr(self, tmp_path, mock_api):
        state, origin = mock_api
        async with coordinator_env(tmp_path, origin) as env:
            coord, login = env.coord, env.login
            assert await coord.handle_session_invalid() is True
            await eventually(lambda: len(state.messages) >= 2, message="推送 textcard + image")
            assert state.message_types() == ["textcard", "image"]
            card = state.cards()[0]
            assert card["title"] == "WeChatIP 登录已失效"
            assert "重新登录" in card["description"] and "第 1/3 次" in card["description"]
            assert card["url"] == f"{BASE}/?login=1"
            assert state.uploads[0]["data"] == PNG_BYTES
            assert state.images()[0]["media_id"] == "mock-media-1"
            assert login.start_calls == 1
            assert coord.is_notifying is True and coord.pushes == 1

            # 同一二维码/同一状态不重复推送
            assert await coord.handle_session_invalid() is False
            await asyncio.sleep(0.15)
            assert len(state.messages) == 2
            assert login.start_calls == 1
            events = event_messages(env.db)
            await eventually(
                lambda: any("已通过企业微信推送登录二维码（第 1/3 次）" in m for m in event_messages(env.db)),
                message="推送事件",
            )
            events = event_messages(env.db)
            assert any("已通过企业微信推送登录二维码（第 1/3 次）" in m for m in events)
            assert all(SECRET not in m for m in events)
            assert all("mock-token" not in m for m in events)

    async def test_qr_expiry_repushes_until_limit(self, tmp_path, mock_api):
        state, origin = mock_api
        async with coordinator_env(tmp_path, origin) as env:
            coord, login = env.coord, env.login
            await coord.handle_session_invalid()
            await eventually(lambda: len(state.messages) == 2, message="第 1 次推送")
            assert login.refresh_calls == 0

            login.expire()
            await eventually(
                lambda: len(state.messages) == 4 and login.refresh_calls == 1, message="第 2 次推送"
            )
            assert "第 2/3 次" in state.cards()[1]["description"]
            assert coord.pushes == 2

            login.expire()
            await eventually(
                lambda: len(state.messages) == 6 and login.refresh_calls == 2, message="第 3 次推送"
            )
            assert "第 3/3 次" in state.cards()[2]["description"]
            assert coord.pushes == 3
            assert len(state.uploads) == 3

            # 达到上限：二维码再过期也不再重发，只记一次事件并停止
            login.expire()
            await eventually(
                lambda: any("已连续推送 3 次仍未登录" in m for m in event_messages(env.db)),
                message="达到上限事件",
            )
            await eventually(lambda: coord.is_notifying is False, message="通知流程结束")
            await asyncio.sleep(0.15)
            assert len(state.messages) == 6
            assert login.refresh_calls == 2
            assert "已暂停自动推送" in next(
                m for m in event_messages(env.db) if "已连续推送 3 次" in m
            )
            # 达到上限后新的失效事件不会再开启一轮推送
            assert await coord.handle_session_invalid() is False
            await asyncio.sleep(0.1)
            assert len(state.messages) == 6

    async def test_min_interval_defers_repush(self, tmp_path, mock_api):
        state, origin = mock_api
        async with coordinator_env(tmp_path, origin, notify_min_interval=0.4) as env:
            coord, login = env.coord, env.login
            await coord.handle_session_invalid()
            await eventually(lambda: len(state.messages) == 2, message="第 1 次推送")
            first_push_at = coord._last_push_at  # noqa: SLF001

            # 在最小间隔内换了一张新二维码（模拟网页上刷新）→ 暂不推送，等到间隔满足
            login.expire()
            t0 = time.monotonic()
            await eventually(lambda: len(state.messages) == 4, message="第 2 次推送")
            elapsed = time.monotonic() - t0
            assert elapsed >= 0.3, f"未遵守最小间隔，仅等待了 {elapsed:.2f}s"
            assert coord._last_push_at - first_push_at >= 0.35  # noqa: SLF001
            assert coord.pushes == 2

    async def test_captcha_and_success_notices_sent_once(self, tmp_path, mock_api):
        state, origin = mock_api
        async with coordinator_env(tmp_path, origin) as env:
            coord, login = env.coord, env.login
            await coord.handle_session_invalid()
            await eventually(lambda: len(state.messages) == 2, message="第 1 次推送")

            login.set_need_captcha()
            await eventually(lambda: len(state.messages) == 3, message="验证码提示")
            assert state.messages[-1]["msgtype"] == "text"
            captcha_text = state.texts()[-1]
            assert "已扫码" in captcha_text and "短信验证码" in captcha_text
            assert f"{BASE}/?login=1" in captcha_text
            await asyncio.sleep(0.15)  # 多轮轮询后不重复推送
            assert len(state.messages) == 3

            login.succeed()
            await eventually(lambda: len(state.messages) == 4, message="成功提示")
            success_text = state.texts()[-1]
            assert "WeChatIP 重新登录成功，Cookie 已恢复保活" in success_text
            await eventually(lambda: coord.is_notifying is False, message="通知流程结束")
            await asyncio.sleep(0.1)
            assert len(state.messages) == 4
            events = event_messages(env.db)
            assert any("短信验证码提示" in m for m in events)
            assert any("重新登录成功通知" in m for m in events)

            # 登录成功后再次失效 → 可以开启新一轮通知
            login.succeed()  # 模拟之后又被服务端判失效前的登录成功状态
            assert await coord.handle_session_invalid() is True
            await eventually(lambda: len(state.messages) == 6, message="新一轮推送")
            assert state.messages[-2]["msgtype"] == "textcard"
            login.succeed()
            await eventually(lambda: len(state.messages) == 7, message="第二次成功提示")

    async def test_qr_generation_error_retries_then_gives_up(self, tmp_path, mock_api):
        state, origin = mock_api
        async with coordinator_env(tmp_path, origin, notify_max_qr_pushes=2) as env:
            coord, login = env.coord, env.login
            login.fail_next_start = True
            assert await coord.handle_session_invalid() is True
            await eventually(
                lambda: any("生成登录二维码失败" in m for m in event_messages(env.db)),
                message="失败提示",
            )
            # 第一次失败后会自动重试并成功推送
            await eventually(lambda: len(state.messages) >= 2, message="重试后推送成功")
            assert coord.pushes == 1
            assert state.message_types() == ["textcard", "image"]

    async def test_disabled_or_unconfigured_does_nothing(self, tmp_path, mock_api):
        state, origin = mock_api
        async with coordinator_env(tmp_path, origin, notify_enabled=False) as env:
            assert await env.coord.handle_session_invalid() is False
            await asyncio.sleep(0.1)
            assert state.messages == [] and env.login.start_calls == 0
            assert event_messages(env.db) == []
        async with coordinator_env(tmp_path / "b", origin, notify_secret="") as env:
            assert env.coord.config().configured is False
            assert await env.coord.handle_session_invalid() is False
            await asyncio.sleep(0.1)
            assert state.messages == [] and env.login.start_calls == 0

    async def test_logout_suppresses_until_login_success(self, tmp_path, mock_api):
        state, origin = mock_api
        async with coordinator_env(tmp_path, origin) as env:
            coord, login = env.coord, env.login
            # 先启动一轮通知，再模拟用户退出登录（含取消登录流程）
            assert await coord.handle_session_invalid() is True
            await eventually(lambda: len(state.messages) == 2, message="首次推送")
            await coord.handle_logout()
            await login.cancel()
            assert env.db.get_kv(LOGOUT_SUPPRESS_KV_KEY) is True
            assert coord.is_notifying is False
            assert await coord.handle_session_invalid() is False
            await asyncio.sleep(0.15)
            assert len(state.messages) == 2
            assert login.start_calls == 1

            # 登录成功后恢复：清除静默，可再次推送
            coord.handle_login_success()
            assert env.db.get_kv(LOGOUT_SUPPRESS_KV_KEY) is False
            assert await coord.handle_session_invalid() is True
            await eventually(lambda: len(state.messages) == 4, message="恢复后推送")
            assert state.message_types() == ["textcard", "image", "textcard", "image"]

    async def test_site_url_fallback_to_origin_hint(self, tmp_path, mock_api):
        state, origin = mock_api
        async with coordinator_env(tmp_path, origin, notify_base_url="") as env:
            env.db.set_kv("site_origin_hint", "http://nas.local:8723")
            assert env.coord.site_base_url() == "http://nas.local:8723"
            assert env.coord.login_link() == "http://nas.local:8723/?login=1"
            # 没有提示地址时退回到 localhost
            env.db.set_kv("site_origin_hint", "")
            assert env.coord.site_base_url() == "http://localhost:8723"


class TestNotifyApi:
    async def test_settings_secret_never_returned(self, tmp_path, mock_api):
        state, origin = mock_api
        async with notify_api_env(tmp_path, origin, session_cookie="sid-valid") as env:
            res = await env.client.patch(
                "/api/settings",
                json={
                    "notify": {
                        "enabled": True,
                        "corpid": CORPID,
                        "agent_id": AGENT,
                        "secret": SECRET,
                        "touser": "@all",
                        "base_url": BASE,
                    }
                },
            )
            assert res.status_code == 200
            assert SECRET not in res.text
            notify = res.json()["notify"]
            assert notify["enabled"] is True
            assert notify["configured"] is True
            assert notify["has_secret"] is True
            assert notify["corpid"] == CORPID
            assert notify["agent_id"] == AGENT
            assert notify["base_url"] == BASE
            assert "secret" not in notify
            assert notify["max_qr_pushes"] == 5 and notify["min_interval"] == 30

            for path in ("/api/status", "/api/settings", "/api/events", "/api/apps"):
                body = (await env.client.get(path)).text
                assert SECRET not in body, f"{path} 泄漏了 Secret"
            assert all(SECRET not in m for m in event_messages(env.db))

            # kv 里保存的是覆盖项，含 Secret（仅服务端本地文件）
            stored = env.db.get_kv(NOTIFY_KV_KEY)
            assert stored["secret"] == SECRET
            assert stored["agent_id"] == AGENT

    async def test_patch_secret_empty_or_absent_keeps_previous(self, tmp_path, mock_api):
        state, origin = mock_api
        async with notify_api_env(tmp_path, origin, session_cookie="sid-valid") as env:
            payload = {
                "notify": {
                    "enabled": True,
                    "corpid": CORPID,
                    "agent_id": AGENT,
                    "secret": SECRET,
                    "touser": "@all",
                    "base_url": BASE,
                }
            }
            assert (await env.client.patch("/api/settings", json=payload)).status_code == 200

            # 空字符串 / 不传 secret：保持原 Secret
            res = await env.client.patch(
                "/api/settings", json={"notify": {"secret": "", "touser": "zhangsan"}}
            )
            assert res.status_code == 200
            assert res.json()["notify"]["touser"] == "zhangsan"
            assert res.json()["notify"]["has_secret"] is True
            res = await env.client.patch(
                "/api/settings", json={"notify": {"enabled": True, "base_url": BASE}}
            )
            assert res.status_code == 200
            assert env.notify.config().secret == SECRET

            # 测试发送仍用保存的旧 Secret（mock 端严格校验 CORPID/SECRET）
            test_res = await env.client.post("/api/settings/notify/test")
            assert test_res.status_code == 200
            assert test_res.json()["ok"] is True
            assert SECRET not in test_res.text
            assert state.token_requests[-1] == {"corpid": CORPID, "corpsecret": SECRET}
            sent = state.texts()[0]
            assert "测试" in sent
            assert state.messages[0]["touser"] == "zhangsan"

    async def test_patch_validation_errors(self, tmp_path, mock_api):
        state, origin = mock_api
        async with notify_api_env(tmp_path, origin, session_cookie="sid-valid") as env:
            async def patch(notify):
                return await env.client.patch("/api/settings", json={"notify": notify})

            res = await patch({"enabled": True})
            assert res.status_code == 400
            detail = res.json()["detail"]
            assert "企业ID" in detail and "应用 Secret" in detail

            res = await patch({"corpid": "ww1", "agent_id": "abc"})
            assert res.status_code == 400
            assert "AgentId" in res.json()["detail"]

            res = await patch({"touser": "bad user"})
            assert res.status_code == 400
            assert "接收人" in res.json()["detail"]

            res = await patch({"base_url": "ftp://example.com"})
            assert res.status_code == 400
            assert "站点地址" in res.json()["detail"]

            # 未配置完整时发送测试 → 400
            test_res = await env.client.post("/api/settings/notify/test")
            assert test_res.status_code == 400
            assert "请先填写" in test_res.json()["detail"]

            # 同时更新调度器设置与通知设置
            res = await env.client.patch(
                "/api/settings",
                json={
                    "ip_check_interval": 300,
                    "notify": {
                        "enabled": True,
                        "corpid": CORPID,
                        "agent_id": AGENT,
                        "secret": SECRET,
                        "touser": "@all",
                        "base_url": BASE,
                    },
                },
            )
            assert res.status_code == 200
            body = res.json()
            assert body["ip_check_interval"] == 300
            assert body["notify"]["enabled"] is True
            assert SECRET not in res.text

    async def test_test_send_success_and_failure(self, tmp_path, mock_api):
        state, origin = mock_api
        async with notify_api_env(tmp_path, origin, session_cookie="sid-valid") as env:
            await env.client.patch(
                "/api/settings",
                json={
                    "notify": {
                        "enabled": True,
                        "corpid": CORPID,
                        "agent_id": AGENT,
                        "secret": SECRET,
                        "base_url": BASE,
                    }
                },
            )
            res = await env.client.post("/api/settings/notify/test")
            assert res.status_code == 200
            assert res.json() == {"ok": True, "message": "测试消息已发送，请在企业微信中查看"}
            assert state.messages[0]["msgtype"] == "text"
            assert state.messages[0]["touser"] == "@all"
            assert "企业微信通知测试：测试消息已发送" in " ".join(event_messages(env.db))

            state.send_error = (60020, "not allow to access from your ip")
            res = await env.client.post("/api/settings/notify/test")
            assert res.status_code == 200
            body = res.json()
            assert body["ok"] is False
            assert "发送失败" in body["message"] and "60020" in body["message"]
            assert SECRET not in res.text
            assert "企业微信通知测试：发送失败" in " ".join(event_messages(env.db))

    async def test_logout_does_not_trigger_notification(self, tmp_path, mock_api):
        state, origin = mock_api
        async with notify_api_env(tmp_path, origin, session_cookie="sid-valid") as env:
            await env.client.patch(
                "/api/settings",
                json={
                    "notify": {
                        "enabled": True,
                        "corpid": CORPID,
                        "agent_id": AGENT,
                        "secret": SECRET,
                        "base_url": BASE,
                    }
                },
            )
            await asyncio.sleep(0.1)
            assert state.messages == []  # 配置保存时仍有会话文件，不应触发

            res = await env.client.post("/api/logout")
            assert res.status_code == 200
            assert env.db.get_kv(LOGOUT_SUPPRESS_KV_KEY) is True
            assert env.session.load() is None

            # 退出后保活失败 / 未登录更新，都不应推送登录二维码
            env.automation.keepalive_ok = False
            await env.app.state.scheduler.run_keepalive()
            update = (await env.client.post("/api/ip/update")).json()
            assert update["ok"] is False
            assert await env.notify.handle_session_invalid() is False
            await asyncio.sleep(0.15)
            assert state.messages == []
            assert env.login.start_calls == 0

            # 重新登录成功后恢复通知能力
            env.notify.handle_login_success()
            assert env.db.get_kv(LOGOUT_SUPPRESS_KV_KEY) is False
            assert await env.notify.handle_session_invalid() is True
            await eventually(lambda: len(state.messages) == 2, message="恢复后推送二维码")

    async def test_keepalive_failure_triggers_push(self, tmp_path, mock_api):
        state, origin = mock_api
        async with notify_api_env(
            tmp_path,
            origin,
            session_cookie="sid-valid",
            notify_enabled=True,
            notify_corpid=CORPID,
            notify_agent_id=AGENT,
            notify_secret=SECRET,
            notify_touser="@all",
            notify_base_url=BASE,
        ) as env:
            # 启动时会话文件存在且状态 unknown → 自动跑一次保活校验（FakeAutomation 默认成功）→ 不推送
            await eventually(lambda: env.automation.keepalive_calls >= 1, message="启动保活校验")
            await asyncio.sleep(0.1)
            assert state.messages == []
            assert env.login.start_calls == 0

            env.automation.keepalive_ok = False
            assert await env.app.state.scheduler.run_keepalive() is False
            await eventually(lambda: len(state.messages) == 2, message="保活失败后推送")
            assert state.message_types() == ["textcard", "image"]
            assert env.login.start_calls == 1
            assert env.db.get_kv("session_status") == "expired"
            status = (await env.client.get("/api/status")).json()
            assert status["settings"]["notify"]["active"] is True
            assert status["settings"]["notify"]["pushes"] == 1
            assert SECRET not in (await env.client.get("/api/status")).text

            # 扫码/验证码/成功过程的状态提示
            env.login.set_need_captcha()
            await eventually(lambda: len(state.messages) == 3, message="验证码提示")
            env.login.succeed()
            await eventually(lambda: len(state.messages) == 4, message="成功提示")
            assert "重新登录成功" in state.texts()[-1]
            await eventually(lambda: env.notify.is_notifying is False, message="通知流程结束")
            status = (await env.client.get("/api/status")).json()
            assert status["settings"]["notify"]["active"] is False

    async def test_startup_without_session_triggers_push(self, tmp_path, mock_api):
        state, origin = mock_api
        async with notify_api_env(
            tmp_path,
            origin,
            notify_enabled=True,
            notify_corpid=CORPID,
            notify_agent_id=AGENT,
            notify_secret=SECRET,
            notify_base_url=BASE,
        ) as env:
            assert env.session.load() is None
            await eventually(lambda: len(state.messages) == 2, message="启动时无会话推送")
            assert state.message_types() == ["textcard", "image"]
            assert env.login.start_calls == 1
            assert state.cards()[0]["url"] == f"{BASE}/?login=1"

    async def test_startup_with_invalid_session_triggers_push(self, tmp_path, mock_api):
        state, origin = mock_api
        async with notify_api_env(
            tmp_path,
            origin,
            session_cookie="sid-stale",
            keepalive_ok=False,  # 启动时候校验会话：失败
            notify_enabled=True,
            notify_corpid=CORPID,
            notify_agent_id=AGENT,
            notify_secret=SECRET,
            notify_base_url=BASE,
        ) as env:
            await eventually(lambda: len(state.messages) == 2, message="启动时会话失效推送")
            assert state.message_types() == ["textcard", "image"]
            assert env.login.start_calls == 1
            assert env.automation.keepalive_calls >= 1

    async def test_update_without_session_triggers_push(self, tmp_path, mock_api):
        state, origin = mock_api
        async with notify_api_env(tmp_path, origin, session_cookie="sid-valid") as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            await env.client.patch(
                "/api/settings",
                json={
                    "notify": {
                        "enabled": True,
                        "corpid": CORPID,
                        "agent_id": AGENT,
                        "secret": SECRET,
                        "base_url": BASE,
                    }
                },
            )
            await asyncio.sleep(0.1)
            assert state.messages == []
            # 模拟会话文件丢失（未登录状态），再手动更新可信 IP
            env.session.delete()
            env.db.set_kv("session_status", "none")
            res = await env.client.post("/api/ip/update")
            assert res.status_code == 200
            assert res.json()["ok"] is False
            await eventually(lambda: len(state.messages) == 2, message="更新时未登录推送")

    async def test_update_when_session_expired_triggers_push(self, tmp_path, mock_api):
        state, origin = mock_api
        async with notify_api_env(tmp_path, origin, session_cookie="sid-stale") as env:
            env.automation.keepalive_ok = True  # 避免启动时误触发
            await env.client.post("/api/apps", json={"input": "1000002"})
            await env.client.patch(
                "/api/settings",
                json={
                    "notify": {
                        "enabled": True,
                        "corpid": CORPID,
                        "agent_id": AGENT,
                        "secret": SECRET,
                        "base_url": BASE,
                    }
                },
            )
            env.db.set_kv("session_status", "expired")
            res = await env.client.post("/api/ip/update")
            assert res.status_code == 200
            assert res.json()["session_expired"] is True
            await eventually(lambda: len(state.messages) == 2, message="会话过期更新推送")

    async def test_update_midway_session_expired_triggers_push(self, tmp_path, mock_api):
        state, origin = mock_api
        from wechatip.wecom import SessionExpiredError

        async with notify_api_env(tmp_path, origin, session_cookie="sid-stale") as env:
            env.automation.keepalive_ok = True
            await env.client.patch(
                "/api/settings",
                json={
                    "notify": {
                        "enabled": True,
                        "corpid": CORPID,
                        "agent_id": AGENT,
                        "secret": SECRET,
                        "base_url": BASE,
                    }
                },
            )
            await env.client.post("/api/apps", json={"input": "1000002"})
            env.automation.results["1000002"] = SessionExpiredError("登录已失效，请重新扫码登录")
            res = await env.client.post("/api/ip/update")
            assert res.status_code == 200
            assert res.json()["session_expired"] is True
            await eventually(lambda: len(state.messages) == 2, message="更新中途失效推送")

    async def test_decode_qr_data_url(self):
        assert decode_qr_data_url(QR_DATA_URL) == PNG_BYTES
        assert decode_qr_data_url("data:image/png,abc") is None
        assert decode_qr_data_url("not-a-data-url") is None
        assert decode_qr_data_url(None) is None


# ============================ IP 变化并更新成功通知（0.1.5） ============================


async def ip_notify_env(tmp_path, mock_origin: str, **overrides):
    kwargs = dict(
        session_cookie="sid-valid",
        notify_enabled=True,
        notify_corpid=CORPID,
        notify_agent_id=AGENT,
        notify_secret=SECRET,
        notify_touser="@all",
        notify_base_url=BASE,
    )
    kwargs.update(overrides)
    return notify_api_env(tmp_path, mock_origin, **kwargs)


async def wait_startup_keepalive(env):
    await eventually(
        lambda: env.automation.keepalive_calls >= 1 and not env.app.state.scheduler.busy,
        message="启动保活完成",
    )


class TestIpUpdateNotify:
    pytestmark = pytest.mark.asyncio

    async def test_ip_change_update_success_sends_message_once(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin) as env:
            await wait_startup_keepalive(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            await env.client.post("/api/apps", json={"input": "2000003"})
            env.db.set_app_name("1000002", "影视插件")
            env.db.set_app_name("2000003", "消息助手")
            env.db.set_kv("last_ip", "198.51.100.7")
            env.db.set_kv("last_synced_ip", "198.51.100.7")
            env.detector.result = ok_detection("203.0.113.5")

            res = await env.app.state.scheduler.run_ip_check()
            assert res["ok"] is True and res["changed"] is True
            await eventually(lambda: len(state.texts()) == 1, message="IP 变更通知")
            msg = state.texts()[0]
            assert "🌐 公网 IP 已变化并更新完成" in msg
            assert "旧 IP：198.51.100.7" in msg and "新 IP：203.0.113.5" in msg
            assert "🕒 时间：" in msg
            assert "✅ 已更新：" in msg
            assert "影视插件（1000002）" in msg and "消息助手（2000003）" in msg
            assert "❌ 失败" not in msg
            await eventually(
                lambda: any("已推送公网 IP 变更通知" in m for m in event_messages(env.db)),
                message="IP 变更通知事件",
            )

            # 再次检测：IP 没变化 → 不发
            res2 = await env.app.state.scheduler.run_ip_check()
            assert res2["changed"] is False
            await asyncio.sleep(0.15)
            assert len(state.texts()) == 1

            # 手动更新流程但 IP 没变化 → 不发
            await env.app.state.scheduler.run_update_all()
            await asyncio.sleep(0.15)
            assert len(state.texts()) == 1

            # 同一新 IP 即使再次被判定变化，也只通知一次（去重标记）
            env.db.set_kv("last_ip", "198.51.100.7")
            env.db.set_kv("last_synced_ip", "198.51.100.7")
            res3 = await env.app.state.scheduler.run_ip_check()
            assert res3["changed"] is True and res3["ok"] is True
            await asyncio.sleep(0.15)
            assert len(state.texts()) == 1
            assert env.db.get_kv("notify_last_ip_notified") == "203.0.113.5"

    async def test_partial_failure_message_lists_ok_and_fail(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin) as env:
            await wait_startup_keepalive(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            await env.client.post("/api/apps", json={"input": "2000003"})
            env.db.set_app_name("2000003", "消息助手")
            env.automation.results["2000003"] = UpdateResult(False, "保存后配置弹窗未关闭")
            env.db.set_kv("last_ip", "198.51.100.7")
            env.db.set_kv("last_synced_ip", "198.51.100.7")
            env.detector.result = ok_detection("203.0.113.5")

            res = await env.app.state.scheduler.run_ip_check()
            assert res["ok"] is False  # 整体部分失败
            await eventually(lambda: len(state.texts()) == 1, message="部分失败也发通知")
            msg = state.texts()[0]
            assert "✅ 已更新：" in msg and "1000002" in msg
            assert "❌ 失败：" in msg and "消息助手（2000003）" in msg
            assert "保存后配置弹窗未关闭" in msg
            assert "旧 IP：198.51.100.7" in msg

    async def test_all_failed_sends_nothing(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin) as env:
            await wait_startup_keepalive(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            env.automation.results["1000002"] = UpdateResult(False, "保存失败")
            env.db.set_kv("last_ip", "198.51.100.7")
            env.db.set_kv("last_synced_ip", "198.51.100.7")
            env.detector.result = ok_detection("203.0.113.5")

            res = await env.app.state.scheduler.run_ip_check()
            assert res["ok"] is False and res["changed"] is True
            await asyncio.sleep(0.15)
            assert state.texts() == []
            assert env.db.get_kv("notify_last_ip_notified") is None
            assert not any("已推送公网 IP 变更通知" in m for m in event_messages(env.db))

    async def test_switch_off_sends_nothing(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin, notify_on_ip_update=False) as env:
            await wait_startup_keepalive(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            env.db.set_kv("last_ip", "198.51.100.7")
            env.db.set_kv("last_synced_ip", "198.51.100.7")
            env.detector.result = ok_detection("203.0.113.5")
            res = await env.app.state.scheduler.run_ip_check()
            assert res["ok"] is True
            await asyncio.sleep(0.15)
            assert state.texts() == []
            # 通过设置接口关闭开关也生效（默认开启 → PATCH false）
            assert env.notify.public_settings()["notify_on_ip_update"] is False
            assert env.notify.config().notify_on_ip_update is False

    async def test_switch_patch_off_and_env_default(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin) as env:
            await wait_startup_keepalive(env)
            pub = env.notify.public_settings()
            assert pub["notify_on_ip_update"] is True
            res = await env.client.patch("/api/settings", json={"notify": {"notify_on_ip_update": False}})
            assert res.status_code == 200, res.text
            assert res.json()["notify"]["notify_on_ip_update"] is False
            assert env.notify.config().notify_on_ip_update is False
            bad = await env.client.patch("/api/settings", json={"notify": {"notify_on_ip_update": "maybe"}})
            assert bad.status_code == 422  # 类型校验拒绝非布尔输入
            with pytest.raises(ValueError) as exc_info:
                await env.notify.update_config({"notify_on_ip_update": "yes"})
            assert "布尔" in str(exc_info.value)
            env_on = load_notify_config(
                Settings(data_dir=tmp_path / "x", notify_on_ip_update=False), env.db
            )
            assert env_on.notify_on_ip_update is False

    async def test_notify_disabled_sends_nothing(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin, notify_enabled=False) as env:
            await asyncio.sleep(0.05)
            await env.client.post("/api/apps", json={"input": "1000002"})
            env.db.set_kv("last_ip", "198.51.100.7")
            env.db.set_kv("last_synced_ip", "198.51.100.7")
            env.detector.result = ok_detection("203.0.113.5")
            res = await env.app.state.scheduler.run_ip_check()
            assert res["ok"] is True
            await asyncio.sleep(0.15)
            assert state.texts() == []

    async def test_env_default_for_notify_on_ip_update(self, tmp_path):
        settings = Settings.from_env({"WECHATIP_DATA_DIR": str(tmp_path / "d")})
        assert settings.notify_on_ip_update is True
        settings_off = Settings.from_env(
            {"WECHATIP_DATA_DIR": str(tmp_path / "d2"), "WECHATIP_NOTIFY_ON_IP_UPDATE": "0"}
        )
        assert settings_off.notify_on_ip_update is False
        with pytest.raises(ValueError) as exc_info:
            Settings.from_env(
                {"WECHATIP_DATA_DIR": str(tmp_path / "d3"), "WECHATIP_NOTIFY_ON_IP_UPDATE": "maybe"}
            )
        assert "WECHATIP_NOTIFY_ON_IP_UPDATE" in str(exc_info.value)


# ============================ 「需要用户手动配置」失败提醒（0.1.12） ============================


class TestUserConfigRequiredNotify:
    pytestmark = pytest.mark.asyncio

    REASON = (
        "保存后配置弹窗未关闭（等待 20 秒）：提示=点击确定后未发出任何保存请求："
        "请先在管理后台为该应用配置「接收消息 → 设置 API 接收」（URL / Token / EncodingAESKey）"
    )

    async def _settle(self, env) -> None:
        await asyncio.sleep(0.05)
        while env.app.state.scheduler.busy:
            await asyncio.sleep(0.01)

    async def test_notifies_once_per_app_with_reason_and_instructions(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin) as env:
            await wait_startup_keepalive(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            env.db.set_app_name("1000002", "股票复盘")
            env.automation.results["1000002"] = UpdateResult(
                False, self.REASON, category=FAILURE_NEED_RECEIVE_CONFIG
            )
            res = await env.app.state.scheduler.run_update_all()
            assert res["ok"] is False
            await eventually(lambda: len(state.texts()) == 1, message="配置提醒通知")

            msg = state.texts()[0]
            assert "⚠️ WeChatIP 可信 IP 更新失败，需要你手动配置" in msg
            assert "📱 应用：股票复盘（1000002）" in msg
            assert "❌ 原因：" in msg and "设置 API 接收" in msg
            assert "URL / Token / EncodingAESKey" in msg
            assert "「立即更新可信 IP」" in msg and "「更新IP」" in msg
            assert state.messages[0]["touser"] == "@all"
            assert state.messages[0]["msgtype"] == "text"
            assert env.db.get_kv(NOTIFY_USER_CONFIG_MARKER_KV_KEY) == {
                "1000002": FAILURE_NEED_RECEIVE_CONFIG
            }
            await eventually(
                lambda: any("已推送可信 IP 配置提醒" in m for m in event_messages(env.db)),
                message="配置提醒事件",
            )
            joined = "\n".join(event_messages(env.db))
            assert SECRET not in joined

            # 同一应用同一类别再次失败：不重复通知
            res2 = await env.app.state.scheduler.run_update_all()
            assert res2["ok"] is False
            await asyncio.sleep(0.15)
            assert len(state.texts()) == 1

    async def test_reset_after_success_then_notifies_again(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin) as env:
            await wait_startup_keepalive(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            env.automation.results["1000002"] = UpdateResult(
                False, self.REASON, category=FAILURE_NEED_RECEIVE_CONFIG
            )
            await env.app.state.scheduler.run_update_all()
            await eventually(lambda: len(state.texts()) == 1, message="首次配置提醒")

            # 成功后重置该应用的节流标记
            env.automation.results["1000002"] = UpdateResult(True, "可信 IP 已更新：203.0.113.5", changed=True)
            await env.app.state.scheduler.run_update_all()
            assert env.db.get_kv(NOTIFY_USER_CONFIG_MARKER_KV_KEY) == {}
            await asyncio.sleep(0.1)
            assert len(state.texts()) == 1

            # 再次出现同类失败：重新通知一次
            env.automation.results["1000002"] = UpdateResult(
                False, self.REASON, category=FAILURE_NEED_RECEIVE_CONFIG
            )
            await env.app.state.scheduler.run_update_all()
            await eventually(lambda: len(state.texts()) == 2, message="重置后再次提醒")

    async def test_reset_when_failure_reason_changes(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin) as env:
            await wait_startup_keepalive(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            env.automation.results["1000002"] = UpdateResult(
                False, self.REASON, category=FAILURE_NEED_RECEIVE_CONFIG
            )
            await env.app.state.scheduler.run_update_all()
            await eventually(lambda: len(state.texts()) == 1, message="首次配置提醒")

            # 失败原因变为普通失败（不再是「需要用户配置」）：重置标记、不推送
            env.automation.results["1000002"] = UpdateResult(False, "保存接口返回 errcode 500")
            await env.app.state.scheduler.run_update_all()
            await asyncio.sleep(0.1)
            assert env.db.get_kv(NOTIFY_USER_CONFIG_MARKER_KV_KEY) == {}
            assert len(state.texts()) == 1

            # 之后再次出现需要配置的失败 → 重新通知
            env.automation.results["1000002"] = UpdateResult(
                False, self.REASON, category=FAILURE_NEED_RECEIVE_CONFIG
            )
            await env.app.state.scheduler.run_update_all()
            await eventually(lambda: len(state.texts()) == 2, message="原因恢复后重新提醒")

    async def test_multiple_apps_notified_once_each(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin) as env:
            await wait_startup_keepalive(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            await env.client.post("/api/apps", json={"input": "2000003"})
            env.db.set_app_name("1000002", "股票复盘")
            env.db.set_app_name("2000003", "消息助手")
            for app_id in ("1000002", "2000003"):
                env.automation.results[app_id] = UpdateResult(
                    False, self.REASON, category=FAILURE_NEED_RECEIVE_CONFIG
                )
            await env.app.state.scheduler.run_update_all()
            await eventually(lambda: len(state.texts()) == 1, message="多应用配置提醒")
            msg = state.texts()[0]
            assert "股票复盘（1000002）" in msg and "消息助手（2000003）" in msg
            assert env.db.get_kv(NOTIFY_USER_CONFIG_MARKER_KV_KEY) == {
                "1000002": FAILURE_NEED_RECEIVE_CONFIG,
                "2000003": FAILURE_NEED_RECEIVE_CONFIG,
            }
            # 新增另一个应用失败时只提醒新应用
            await env.client.post("/api/apps", json={"input": "3000004"})
            env.automation.results["3000004"] = UpdateResult(
                False, self.REASON, category=FAILURE_NEED_RECEIVE_CONFIG
            )
            await env.app.state.scheduler.run_update_all()
            await eventually(lambda: len(state.texts()) == 2, message="新增应用单独提醒")
            second = state.texts()[1]
            assert "3000004" in second
            assert "1000002" not in second and "2000003" not in second

    async def test_auto_ip_check_update_also_notifies(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin) as env:
            await wait_startup_keepalive(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            env.db.set_kv("last_ip", "198.51.100.7")
            env.db.set_kv("last_synced_ip", "198.51.100.7")
            env.detector.result = ok_detection("203.0.113.5")
            env.automation.results["1000002"] = UpdateResult(
                False, self.REASON, category=FAILURE_NEED_RECEIVE_CONFIG
            )
            res = await env.app.state.scheduler.run_ip_check()
            assert res["ok"] is False
            await eventually(lambda: len(state.texts()) == 1, message="自动更新失败提醒")
            assert "需要你手动配置" in state.texts()[0]

    @pytest.mark.parametrize(
        "overrides",
        [
            {"notify_enabled": False},
            {"notify_secret": ""},  # 配置不完整
            {"notify_on_ip_update": False},
        ],
    )
    async def test_disabled_unconfigured_or_switch_off_sends_nothing(
        self, tmp_path, mock_api, overrides
    ):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin, **overrides) as env:
            await self._settle(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            env.automation.results["1000002"] = UpdateResult(
                False, self.REASON, category=FAILURE_NEED_RECEIVE_CONFIG
            )
            await env.app.state.scheduler.run_update_all()
            await asyncio.sleep(0.15)
            assert state.texts() == []
            assert env.db.get_kv(NOTIFY_USER_CONFIG_MARKER_KV_KEY) is None
            # 打开后下一轮仍可正常提醒
            if overrides.get("notify_enabled") is False:
                await env.client.patch("/api/settings", json={"notify": {"enabled": True}})
            if overrides.get("notify_on_ip_update") is False:
                await env.client.patch(
                    "/api/settings", json={"notify": {"notify_on_ip_update": True}}
                )
            if overrides.get("notify_secret") == "":
                await env.client.patch(
                    "/api/settings", json={"notify": {"secret": SECRET}}
                )
            await env.app.state.scheduler.run_update_all()
            await eventually(lambda: len(state.texts()) == 1, message="开启后提醒")

    async def test_send_failure_records_event_and_marks_notified(self, tmp_path, mock_api):
        state, origin = mock_api
        async with await ip_notify_env(tmp_path, origin) as env:
            await wait_startup_keepalive(env)
            await env.client.post("/api/apps", json={"input": "1000002"})
            state.send_error = (60020, "not allow to access from your ip")
            env.automation.results["1000002"] = UpdateResult(
                False, self.REASON, category=FAILURE_NEED_RECEIVE_CONFIG
            )
            await env.app.state.scheduler.run_update_all()
            await eventually(
                lambda: any("可信 IP 配置提醒发送失败" in m for m in event_messages(env.db)),
                message="配置提醒发送失败事件",
            )
            assert state.texts() == []
            # 已记标记：同轮失败不会每轮重复发送刷事件
            assert env.db.get_kv(NOTIFY_USER_CONFIG_MARKER_KV_KEY) == {
                "1000002": FAILURE_NEED_RECEIVE_CONFIG
            }
            joined = "\n".join(event_messages(env.db))
            assert SECRET not in joined
