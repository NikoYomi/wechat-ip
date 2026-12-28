"""企业微信回调专用端口（WECHATIP_CALLBACK_PORT）测试：配置校验、端口隔离、主端口策略与优雅退出。"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import time
from types import SimpleNamespace
from contextlib import asynccontextmanager

import httpx
import pytest

from fakes import FakeAutomation, FakeDetector, FakeLogin
from mock_wecom_api import MockWecomApiServer, MockWecomApiState
from wechatip.config import Settings
from wechatip.db import Database
from wechatip.main import create_app
from wechatip.session import SessionStore
from wechatip.wecom_crypto import WeComCrypto

CORPID = "wwtestcorp"
SECRET = "test-secret-abc123"
AGENT = 1000002
BASE = "https://wechatip.example.test"
CB_TOKEN = "CallbackToken123"
CB_AES = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/abcde"


def make_crypto(token: str = CB_TOKEN, aes_key: str = CB_AES, corpid: str = CORPID) -> WeComCrypto:
    return WeComCrypto(token, aes_key, corpid)


def text_plain_xml(
    content: str,
    *,
    from_user: str = "zhangsan",
    msg_id: str = "1000000000000000001",
    agent_id: str | int = AGENT,
) -> str:
    return (
        "<xml>"
        f"<ToUserName><![CDATA[{CORPID}]]></ToUserName>"
        f"<FromUserName><![CDATA[{from_user}]]></FromUserName>"
        "<CreateTime>1700000000</CreateTime>"
        "<MsgType><![CDATA[text]]></MsgType>"
        f"<Content><![CDATA[{content}]]></Content>"
        f"<MsgId>{msg_id}</MsgId>"
        f"<AgentID>{agent_id}</AgentID>"
        "</xml>"
    )


def verify_params(*, echo: str = "1616140317555161061", ts: str = "1700000000", nonce: str = "n1"):
    crypto = make_crypto()
    echostr = crypto.encrypt(echo)
    return {
        "msg_signature": crypto.signature(ts, nonce, echostr),
        "timestamp": ts,
        "nonce": nonce,
        "echostr": echostr,
    }


def build_post(content: str, *, msg_id: str = "1000000000000000001") -> tuple[dict, str]:
    crypto = make_crypto()
    encrypt = crypto.encrypt(text_plain_xml(content, msg_id=msg_id))
    sig = crypto.signature("1700000000", "1372623149", encrypt)
    outer = (
        "<xml>"
        f"<ToUserName><![CDATA[{CORPID}]]></ToUserName>"
        f"<Encrypt><![CDATA[{encrypt}]]></Encrypt>"
        f"<AgentID><![CDATA[{AGENT}]]></AgentID>"
        "</xml>"
    )
    return {"msg_signature": sig, "timestamp": "1700000000", "nonce": "1372623149"}, outer


def free_ports(count: int) -> list[int]:
    """同时绑定若干临时端口后关闭，避免两次分配拿到同一个端口。"""
    socks: list[socket.socket] = []
    try:
        for _ in range(count):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            socks.append(sock)
        return [sock.getsockname()[1] for sock in socks]
    finally:
        for sock in socks:
            sock.close()


async def eventually(predicate, timeout: float = 5.0, interval: float = 0.02) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(interval)
    raise AssertionError("等待超时")


def texts_to(state: MockWecomApiState, touser: str) -> list[str]:
    with state.lock:
        return [
            m["text"]["content"]
            for m in state.messages
            if m.get("msgtype") == "text" and m.get("touser") == touser
        ]


@pytest.fixture
def mock_api():
    state = MockWecomApiState(corpid=CORPID, secret=SECRET, agent_id=AGENT)
    server = MockWecomApiServer(state).start()
    try:
        yield state, server.origin
    finally:
        server.close()


@asynccontextmanager
async def port_env(tmp_path, mock_api, *, callback_enabled: bool = True, **overrides):
    state, mock_origin = mock_api
    ports = free_ports(2)
    main_port = ports[0]
    callback_port = ports[1] if callback_enabled else None
    kwargs = dict(
        data_dir=tmp_path / "data",
        host="127.0.0.1",
        port=main_port,
        callback_port=callback_port,
        scheduler_enabled=False,
        wecom_api_origin=mock_origin,
        pbkdf2_iterations=1000,
        notify_corpid=CORPID,
        notify_agent_id=AGENT,
        notify_secret=SECRET,
        notify_touser="@all",
        notify_base_url=BASE,
        notify_callback_token=CB_TOKEN,
        notify_callback_aes_key=CB_AES,
    )
    kwargs.update(overrides)
    settings = Settings(**kwargs)
    db = Database(settings.db_path)
    session = SessionStore(settings.session_path)
    session.save(
        {"cookies": [{"name": "sid", "value": "fake", "domain": "127.0.0.1", "path": "/"}], "origins": []}
    )
    automation = FakeAutomation(session, db)
    fake_login = FakeLogin()
    app = create_app(
        settings,
        detector=FakeDetector(),
        automation=automation,
        login_manager=fake_login,
        start_scheduler=False,
        notify_poll_interval=0.02,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as main_client:
            async with contextlib.AsyncExitStack() as stack:
                callback_client = None
                if callback_port:
                    callback_client = await stack.enter_async_context(
                        httpx.AsyncClient(
                            base_url=f"http://127.0.0.1:{callback_port}", timeout=5.0
                        )
                    )
                yield SimpleNamespace(
                    app=app,
                    main=main_client,
                    callback=callback_client,
                    main_port=main_port,
                    callback_port=callback_port,
                    db=db,
                    login=fake_login,
                    settings=settings,
                    notify=app.state.notify,
                    state=state,
                )
    db.close()


# ============================ 配置校验 ============================


class TestCallbackPortConfig:
    def test_default_disabled(self):
        settings = Settings.from_env({})
        assert settings.callback_port is None

    def test_blank_disables(self):
        for raw in ("", "   "):
            assert Settings.from_env({"WECHATIP_CALLBACK_PORT": raw}).callback_port is None

    def test_valid_port_parsed(self):
        settings = Settings.from_env(
            {"WECHATIP_PORT": "10000", "WECHATIP_CALLBACK_PORT": " 8724 "}
        )
        assert settings.port == 10000
        assert settings.callback_port == 8724

    @pytest.mark.parametrize("raw", ["abc", "8723.5", "0", "-1", "65536", "99999"])
    def test_invalid_callback_port_raises_clear_error(self, raw):
        with pytest.raises(ValueError) as exc_info:
            Settings.from_env({"WECHATIP_CALLBACK_PORT": raw})
        message = str(exc_info.value)
        assert "WECHATIP_CALLBACK_PORT" in message
        assert "1–65535" in message or "必须是整数" in message

    def test_same_as_main_port_raises(self):
        with pytest.raises(ValueError) as exc_info:
            Settings.from_env(
                {"WECHATIP_PORT": "8723", "WECHATIP_CALLBACK_PORT": "8723"}
            )
        assert "不能与主端口" in str(exc_info.value)
        with pytest.raises(ValueError) as exc_info:
            Settings.from_env(
                {"WECHATIP_PORT": "9000", "WECHATIP_CALLBACK_PORT": "9000"}
            )
        assert "9000" in str(exc_info.value)

    @pytest.mark.parametrize("raw", ["0", "70000", "abc"])
    def test_invalid_main_port_raises(self, raw):
        with pytest.raises(ValueError) as exc_info:
            Settings.from_env({"WECHATIP_PORT": raw})
        assert "WECHATIP_PORT" in str(exc_info.value)


# ============================ 回调专用端口行为 ============================


class TestCallbackPortServer:
    pytestmark = pytest.mark.asyncio

    async def test_dedicated_port_handles_verify_get_and_post(self, tmp_path, mock_api):
        state, origin = mock_api
        async with port_env(tmp_path, mock_api) as env:
            # GET 验证：echostr 原样返回
            res = await env.callback.get("/api/wecom/callback", params=verify_params())
            assert res.status_code == 200
            assert res.text == "1616140317555161061"
            assert res.headers["content-type"].startswith("text/plain")

            # POST：正常去重/加解密/快速 200，并在后台回复命令
            params, body = build_post("查看IP")
            res = await env.callback.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200
            assert res.text == "success"
            await env.app.state.wecom_callback.wait_idle()
            await eventually(lambda: len(texts_to(state, "zhangsan")) >= 1)
            assert "还没有检测到公网 IP" in texts_to(state, "zhangsan")[0]

            # 同一 MsgId 重试仍返回 success
            res = await env.callback.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200 and res.text == "success"

    async def test_dedicated_port_404_for_every_other_path(self, tmp_path, mock_api):
        state, origin = mock_api
        async with port_env(tmp_path, mock_api) as env:
            paths = [
                "/",
                "/api/health",
                "/api/status",
                "/api/settings",
                "/api/auth/me",
                "/api/apps",
                "/api/events",
                "/api/version",
                "/api/docs",
                "/docs",
                "/openapi.json",
                "/api/openapi.json",
                "/favicon.ico",
                "/assets/index.js",
                "/robots.txt",
                "/api/wecom/callback/extra",
                "/api/wecom/callback/",
                "/login",
            ]
            for path in paths:
                res = await env.callback.get(path)
                assert res.status_code == 404, path
            # 非 GET 方法同样 404（包括登录/设置接口）
            res = await env.callback.post(
                "/api/auth/login", json={"username": "admin", "password": "admin123456"}
            )
            assert res.status_code == 404
            assert "set-cookie" not in res.headers
            for method in ("put", "patch", "delete"):
                res = await getattr(env.callback, method)("/api/settings")
                assert res.status_code == 404, method
                res = await getattr(env.callback, method)("/api/wecom/callback")
                assert res.status_code == 404, method
            # HEAD 也不落到回调
            res = await env.callback.head("/")
            assert res.status_code == 404
            # 回调路径本身缺参数时为 400（路由可达，不是 404）
            res = await env.callback.get("/api/wecom/callback")
            assert res.status_code == 400

    async def test_main_port_callback_returns_404_when_dedicated_enabled(self, tmp_path, mock_api):
        state, origin = mock_api
        async with port_env(tmp_path, mock_api) as env:
            res = await env.main.get("/api/wecom/callback", params=verify_params())
            assert res.status_code == 404
            assert "1616140317555161061" not in res.text
            params, body = build_post("查看IP")
            res = await env.main.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 404
            assert res.text != "success"
            # 主端口 Web/API 照常工作
            res = await env.main.get("/api/health")
            assert res.status_code == 200 and res.json() == {"ok": True}
            res = await env.main.get("/api/auth/me")
            assert res.status_code == 200 and res.json()["authenticated"] is False
            res = await env.main.get("/api/status")
            assert res.status_code == 401

    async def test_disabled_keeps_main_port_behavior_unchanged(self, tmp_path, mock_api):
        state, origin = mock_api
        async with port_env(tmp_path, mock_api, callback_enabled=False) as env:
            assert env.callback is None
            assert env.app.state.callback_app is None
            res = await env.main.get("/api/wecom/callback", params=verify_params())
            assert res.status_code == 200
            assert res.text == "1616140317555161061"
            params, body = build_post("查看IP")
            res = await env.main.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200 and res.text == "success"
            await env.app.state.wecom_callback.wait_idle()
            await eventually(lambda: len(texts_to(state, "zhangsan")) >= 1)
            res = await env.main.get("/api/health")
            assert res.status_code == 200

    async def test_dedicated_app_does_not_start_duplicate_background_tasks(self, tmp_path, mock_api):
        state, origin = mock_api
        async with port_env(tmp_path, mock_api) as env:
            callback_app = env.app.state.callback_app
            assert callback_app is not None
            # 共享同一个回调服务实例，但没有重复初始化调度器/通知/应用名称服务
            assert callback_app.state.wecom_callback is env.app.state.wecom_callback
            assert getattr(callback_app.state, "scheduler", None) is None
            assert getattr(callback_app.state, "notify", None) is None
            assert getattr(callback_app.state, "app_names", None) is None
            assert getattr(callback_app.state, "browser", None) is None
            assert getattr(callback_app.state, "db", None) is None
            # 只注册了回调路径 + 404 兜底
            paths = {getattr(route, "path", "") for route in callback_app.routes}
            assert "/api/wecom/callback" in paths
            assert paths == {"/api/wecom/callback", "/{full_path:path}"}

    async def test_settings_payload_exposes_server_ports(self, tmp_path, mock_api):
        state, origin = mock_api
        async with port_env(tmp_path, mock_api) as env:
            res = await env.main.post(
                "/api/auth/login", json={"username": "admin", "password": "admin123456"}
            )
            assert res.status_code == 200
            res = await env.main.get("/api/status")
            assert res.status_code == 200
            assert res.json()["settings"]["server"] == {
                "port": env.main_port,
                "callback_port": env.callback_port,
            }

    async def test_shutdown_closes_dedicated_port(self, tmp_path, mock_api):
        state, origin = mock_api
        captured_port = None
        async with port_env(tmp_path, mock_api) as env:
            captured_port = env.callback_port
            res = await env.callback.get("/api/wecom/callback", params=verify_params())
            assert res.status_code == 200
        assert captured_port is not None
        with pytest.raises(OSError):
            sock = socket.create_connection(("127.0.0.1", captured_port), timeout=0.5)
            sock.close()

    async def test_bind_failure_gives_clear_error(self, tmp_path, mock_api, caplog):
        state, origin = mock_api
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]
        try:
            settings = Settings(
                data_dir=tmp_path / "data",
                host="127.0.0.1",
                callback_port=busy_port,
                scheduler_enabled=False,
                wecom_api_origin=origin,
                pbkdf2_iterations=1000,
                notify_callback_token=CB_TOKEN,
                notify_callback_aes_key=CB_AES,
            )
            db = Database(settings.db_path)
            app = create_app(
                settings,
                detector=FakeDetector(),
                automation=FakeAutomation(SessionStore(settings.session_path), db),
                login_manager=FakeLogin(),
                start_scheduler=False,
                notify_poll_interval=0.02,
            )
            with caplog.at_level("ERROR", logger="wechatip"):
                with pytest.raises(RuntimeError) as exc_info:
                    async with app.router.lifespan_context(app):
                        pass
            db.close()
            assert "回调专用端口" in str(exc_info.value)
            assert str(busy_port) in str(exc_info.value)
            assert any("启动失败" in record.getMessage() for record in caplog.records)
        finally:
            blocker.close()
