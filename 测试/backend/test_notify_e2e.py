"""端到端通知测试：真实 Playwright 扫码登录流程 + 本地假企业微信后台 + 本地假企业微信消息 API。

验证：会话失效 → 自动启动真实 LoginManager 生成二维码 → 上传 PNG 并以 textcard+image 推送；
扫码后进入短信验证码 → 推送提示；验证码提交成功 → 推送「重新登录成功」；网页端与通知流程共享同一登录状态。
未安装 Playwright Chromium（且未设 WECHATIP_BROWSER_EXECUTABLE）时跳过。
"""

from __future__ import annotations

import asyncio
import base64
import os
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

import mock_wecom
from mock_wecom_api import MockWecomApiServer, MockWecomApiState
from wechatip.browser import BrowserManager
from wechatip.config import Settings
from wechatip.db import Database
from wechatip.login import LoginManager
from wechatip.notify import NotifyCoordinator
from wechatip.session import SessionStore
from wechatip.wecom import WeComAutomation

pytestmark = pytest.mark.asyncio

SECRET = "e2e-notify-secret"
BASE = "http://192.0.2.77:8723"


async def wait_for(predicate, timeout: float = 25.0, interval: float = 0.05, message: str = "条件"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if asyncio.iscoroutine(result):
            result = await result
        if result:
            return
        await asyncio.sleep(interval)
    raise AssertionError(f"等待超时：{message}")


async def wait_login_state(login: LoginManager, expected: str, timeout: float = 25.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        public = login.to_public()
        if public["state"] == expected:
            return public
        await asyncio.sleep(0.1)
    raise AssertionError(f"等待登录状态 {expected} 超时，当前 {login.to_public()}")


class NotifyE2EEnv:
    def __init__(self, tmp_path, site_state: mock_wecom.MockWecomState, api_state: MockWecomApiState):
        self.site_state = site_state
        self.api_state = api_state
        self.site_server = mock_wecom.MockWecomServer(site_state).start()
        self.api_server = MockWecomApiServer(api_state).start()
        self.settings = Settings(
            data_dir=tmp_path / "data",
            wecom_origin=self.site_server.origin,
            scheduler_enabled=False,
            wecom_api_origin=self.api_server.origin,
            notify_enabled=True,
            notify_corpid="wwcorp",
            notify_agent_id=1000002,
            notify_secret=SECRET,
            notify_touser="@all",
            notify_base_url=BASE,
            notify_max_qr_pushes=2,
            notify_min_interval=0,
        )
        self.db = Database(self.settings.db_path)
        self.session = SessionStore(self.settings.session_path)
        self.browser = BrowserManager(
            headless=True,
            user_agent=self.settings.user_agent,
            executable_path=os.environ.get("WECHATIP_BROWSER_EXECUTABLE") or None,
        )
        self.automation = WeComAutomation(self.browser, self.settings, self.session, self.db)
        self.notify_ref: NotifyCoordinator | None = None

        async def on_login_success() -> None:
            if self.notify_ref is not None:
                self.notify_ref.handle_login_success()

        self.login = LoginManager(self.automation, on_login_success=on_login_success)
        self.notify = NotifyCoordinator(
            self.settings,
            self.db,
            self.session,
            SimpleNamespace(),
            self.login,
            poll_interval=0.05,
        )
        self.notify_ref = self.notify

    async def close(self) -> None:
        try:
            await self.notify.shutdown()
        finally:
            try:
                await self.login.shutdown()
            finally:
                await self.browser.close()
                self.db.close()
                self.api_server.close()
                self.site_server.close()


@asynccontextmanager
async def make_env(tmp_path, site_state=None, api_state=None):
    env = NotifyE2EEnv(
        tmp_path,
        site_state or mock_wecom.MockWecomState(),
        api_state or MockWecomApiState(corpid="wwcorp", secret=SECRET, agent_id=1000002),
    )
    try:
        try:
            await env.browser.browser()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"本机 Playwright Chromium 不可用：{exc}")
        yield env
    finally:
        await env.close()


def event_messages(db: Database) -> list[str]:
    return [event["message"] for event in db.list_events(limit=100)]


async def test_notify_flow_with_real_login_and_captcha(tmp_path):
    site_state = mock_wecom.MockWecomState(login_mode="success")
    api_state = MockWecomApiState(corpid="wwcorp", secret=SECRET, agent_id=1000002)
    async with make_env(tmp_path, site_state, api_state) as env:
        # 1. 首次扫码登录（真实 LoginManager + 假企业微信后台）
        pub = await env.login.start()
        assert pub["state"] == "qr_pending"
        site_state.mark_scanned()
        await wait_login_state(env.login, "success")
        assert env.session.load() is not None
        assert api_state.messages == []  # 正常登录不推送任何消息

        # 2. 会话失效 → 协调器自动启动登录流程并推送二维码
        site_state.expire_all_sessions()
        site_state.login_mode = "captcha"  # 接下来这次扫码需要短信验证码
        assert await env.automation.keepalive() is False
        assert await env.notify.handle_session_invalid() is True

        await wait_for(lambda: len(api_state.messages) >= 2, message="推送 textcard + image")
        assert api_state.message_types()[:2] == ["textcard", "image"]
        card = api_state.cards()[0]
        assert card["title"] == "WeChatIP 登录已失效"
        assert card["url"] == f"{BASE}/?login=1"
        assert "第 1/2 次" in card["description"]
        # 推送的图片就是管理后台登录页 iframe 里的二维码字节
        assert api_state.uploads[0]["data"] == mock_wecom.PNG_BYTES
        assert api_state.images()[0]["media_id"] == "mock-media-1"
        # 网页端共享同一个登录流程/二维码
        shared = env.login.to_public()
        assert shared["state"] == "qr_pending"
        assert base64.b64decode(shared["qr_image"].split(",", 1)[1]) == mock_wecom.PNG_BYTES
        await wait_for(
            lambda: any("已通过企业微信推送登录二维码（第 1/2 次）" in m for m in event_messages(env.db)),
            message="推送事件",
        )

        # 3. 用户扫码（需要短信验证）→ 推送验证码提示（只推一次）
        site_state.mark_scanned()
        await wait_login_state(env.login, "need_captcha")
        await wait_for(lambda: len(api_state.messages) == 3, message="验证码提示")
        captcha_text = api_state.texts()[-1]
        assert "已扫码" in captcha_text and "短信验证码" in captcha_text
        assert f"{BASE}/?login=1" in captcha_text
        await asyncio.sleep(0.4)
        assert len(api_state.messages) == 3

        # 4. 通过共享的 LoginManager 提交验证码（等同网页端输入）→ 登录成功 → 推送成功提示
        result = await env.login.submit_captcha("123456")
        assert result["state"] == "success"
        await wait_for(lambda: len(api_state.messages) == 4, message="成功提示")
        assert "WeChatIP 重新登录成功，Cookie 已恢复保活" in api_state.texts()[-1]
        await wait_for(lambda: env.notify.is_notifying is False, message="通知流程结束")

        assert env.session.load() is not None
        events = event_messages(env.db)
        assert any("短信验证码提示" in m for m in events)
        assert any("重新登录成功通知" in m for m in events)
        assert all(SECRET not in m for m in events)
        assert api_state.token_requests and api_state.token_requests[0]["corpsecret"] == SECRET
