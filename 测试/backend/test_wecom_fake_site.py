"""Playwright 端到端测试：针对本地假企业微信管理后台验证登录/保活/更新流程。

需要本机已安装 Playwright Chromium（`uv run playwright install chromium-headless-shell`）；
未安装时整组跳过。
"""

from __future__ import annotations

import asyncio
import base64
import os
import time
from contextlib import asynccontextmanager

import pytest

import mock_wecom
from wechatip.browser import BrowserManager
from wechatip.config import Settings
from wechatip.db import Database
from wechatip.login import LoginFlowError, LoginManager
from wechatip.session import SessionStore
from wechatip.wecom import SessionExpiredError, WeComAutomation

pytestmark = pytest.mark.asyncio


class Env:
    def __init__(self, tmp_path, state: mock_wecom.MockWecomState, **setting_overrides):
        self.server = mock_wecom.MockWecomServer(state).start()
        settings = Settings(
            data_dir=tmp_path / "data",
            wecom_origin=self.server.origin,
            scheduler_enabled=False,
            login_qr_ttl=setting_overrides.pop("login_qr_ttl", 115),
            trusted_ip_limit=setting_overrides.pop("trusted_ip_limit", 3),
            trusted_ip_separator=setting_overrides.pop("trusted_ip_separator", ";"),
            **setting_overrides,
        )
        self.state = state
        self.settings = settings
        self.db = Database(settings.db_path)
        self.session = SessionStore(settings.session_path)
        self.browser = BrowserManager(
            headless=True,
            user_agent=settings.user_agent,
            executable_path=os.environ.get("WECHATIP_BROWSER_EXECUTABLE") or None,
        )
        self.automation = WeComAutomation(self.browser, settings, self.session, self.db)
        self.login_success_calls = 0
        self.login = LoginManager(
            self.automation, on_login_success=self._on_login_success
        )

    async def _on_login_success(self) -> None:
        self.login_success_calls += 1

    async def close(self) -> None:
        try:
            await self.login.shutdown()
        finally:
            await self.browser.close()
            self.db.close()
            self.server.close()


@asynccontextmanager
async def make_env(tmp_path, state=None, **setting_overrides):
    env = Env(tmp_path, state or mock_wecom.MockWecomState(), **setting_overrides)
    try:
        try:
            await env.browser.browser()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"本机 Playwright Chromium 不可用：{exc}")
        yield env
    finally:
        await env.close()


async def wait_login_state(login: LoginManager, expected: str | set[str], timeout: float = 20.0) -> dict:
    expected_set = {expected} if isinstance(expected, str) else set(expected)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        public = login.to_public()
        if public["state"] in expected_set:
            return public
        await asyncio.sleep(0.1)
    public = login.to_public()
    raise AssertionError(f"等待登录状态 {expected_set} 超时，当前={public['state']}，消息={public['message']}")


async def do_login(env: Env) -> dict:
    public = await env.login.start()
    assert public["state"] == "qr_pending"
    assert public["qr_image"]
    env.state.mark_scanned()
    public = await wait_login_state(env.login, "success")
    # 等成功回调完成
    await asyncio.sleep(0.1)
    return public


class TestLoginFlow:
    async def test_qr_generated_then_scan_success_saves_session(self, tmp_path):
        async with make_env(tmp_path) as env:
            started = await env.login.start()
            assert started["state"] == "qr_pending"
            assert started["ttl"] == 115
            assert started["expires_at"] is not None
            assert started["expires_at"] > time.time() + 100
            assert started["qr_image"].startswith("data:image/png;base64,")
            raw = base64.b64decode(started["qr_image"].split(",", 1)[1])
            assert raw == mock_wecom.PNG_BYTES

            env.state.mark_scanned()
            done = await wait_login_state(env.login, "success")
            assert done["state"] == "success"
            assert done["qr_image"] is None
            assert "成功" in done["message"]

            # 会话已落盘，cookie 来自假站点签发的 sid
            saved = env.session.load()
            assert saved is not None
            sid_cookies = [c for c in saved["cookies"] if c.get("name") == "sid"]
            assert len(sid_cookies) == 1
            assert sid_cookies[0]["value"] in env.state.issued_sids
            assert env.db.get_kv("session_status") == "valid"

            events = env.db.list_events(limit=10)
            assert any(e["category"] == "login" and "扫码登录成功" in e["message"] for e in events)
            assert all("sid" not in e["message"] for e in events)

            await asyncio.sleep(0.2)
            assert env.login_success_calls == 1

    async def test_captcha_flow_wrong_then_correct(self, tmp_path):
        state = mock_wecom.MockWecomState(login_mode="captcha", captcha_code="654321")
        async with make_env(tmp_path, state) as env:
            await env.login.start()
            state.mark_scanned()
            waiting = await wait_login_state(env.login, "need_captcha")
            assert "验证码" in waiting["message"]
            assert env.session.load() is None

            wrong = await env.login.submit_captcha("000000")
            assert wrong["state"] == "need_captcha"
            assert "未通过" in wrong["message"]
            assert env.session.load() is None

            right = await env.login.submit_captcha("654321")
            assert right["state"] == "success"
            assert env.session.load() is not None

    async def test_captcha_input_validation(self, tmp_path):
        state = mock_wecom.MockWecomState(login_mode="captcha")
        async with make_env(tmp_path, state) as env:
            with pytest.raises(LoginFlowError):
                await env.login.submit_captcha("123456")  # 还没有登录流程
            await env.login.start()
            with pytest.raises(LoginFlowError):
                await env.login.submit_captcha("12ab")  # 非数字
            await env.login.cancel()
            assert env.login.to_public()["state"] == "idle"

    async def test_refresh_regenerates_qr_after_expiry(self, tmp_path):
        async with make_env(tmp_path, login_qr_ttl=30) as env:
            # 直接驱动状态：把过期时间改到过去，等待 expired
            await env.login.start()
            env.login._expires_at = time.time() - 1  # noqa: SLF001 - 测试夹具加快到期
            expired = await wait_login_state(env.login, "expired")
            assert expired["qr_image"] is None
            refreshed = await env.login.refresh()
            assert refreshed["state"] == "qr_pending"
            assert refreshed["qr_image"].startswith("data:image/png;base64,")
            assert refreshed["expires_at"] > time.time() + 20


class TestKeepalive:
    async def test_keepalive_persists_rotated_cookie(self, tmp_path):
        async with make_env(tmp_path) as env:
            await do_login(env)
            old_sid = next(c["value"] for c in env.session.load()["cookies"] if c["name"] == "sid")
            env.state.rotate_cookie_on_frame = True
            ok = await env.automation.keepalive()
            assert ok is True

            saved = env.session.load()
            new_sid = next(c["value"] for c in saved["cookies"] if c["name"] == "sid")
            assert new_sid != old_sid
            assert new_sid in env.state.issued_sids
            assert new_sid in env.state.sessions
            assert old_sid not in env.state.sessions
            assert env.db.get_kv("session_status") == "valid"
            assert env.db.get_kv("session_keepalive_at") >= env.db.get_kv("session_updated_at") - 1
            # 保活成功不刷事件
            login_events = [e for e in env.db.list_events(limit=50) if e["category"] == "login"]
            assert len(login_events) == 1

    async def test_keepalive_detects_expired_session_without_event_spam(self, tmp_path):
        async with make_env(tmp_path) as env:
            await do_login(env)
            env.state.expire_all_sessions()
            assert await env.automation.keepalive() is False
            assert await env.automation.keepalive() is False
            assert env.db.get_kv("session_status") == "expired"
            expired_events = [
                e for e in env.db.list_events(limit=50) if "登录已失效" in e["message"]
            ]
            assert len(expired_events) == 1

    async def test_keepalive_without_session_is_none(self, tmp_path):
        async with make_env(tmp_path) as env:
            assert await env.automation.keepalive() is False
            assert env.db.get_kv("session_status") == "none"


class TestUpdateApp:
    async def test_merges_and_evicts_oldest(self, tmp_path):
        state = mock_wecom.MockWecomState(
            app_ips={"1000002": ["198.51.100.1", "203.0.113.2", "192.0.2.3"]}
        )
        async with make_env(tmp_path, state) as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            assert result.ok is True
            assert result.changed is True
            assert state.app_ips["1000002"] == ["203.0.113.2", "192.0.2.3", "192.0.2.99"]
            assert "192.0.2.99" in result.message
            assert "198.51.100.1" not in result.message

    async def test_preserves_existing_and_skips_when_present(self, tmp_path):
        state = mock_wecom.MockWecomState(app_ips={"1000002": ["198.51.100.1"]})
        async with make_env(tmp_path, state) as env:
            await do_login(env)
            first = await env.automation.update_app("1000002", ["203.0.113.2"])
            assert first.ok is True and first.changed is True
            assert state.app_ips["1000002"] == ["198.51.100.1", "203.0.113.2"]
            attempts_after_first = len(state.save_attempts)
            assert attempts_after_first == 1

            second = await env.automation.update_app("1000002", ["203.0.113.2"])
            assert second.ok is True and second.changed is False
            assert "无需修改" in second.message
            assert len(state.save_attempts) == attempts_after_first

    async def test_reports_page_error_when_save_rejected(self, tmp_path):
        state = mock_wecom.MockWecomState(save_behavior="fail", save_error="保存失败：可信IP数量超限")
        async with make_env(tmp_path, state) as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            assert result.ok is False
            assert "弹窗未关闭" in result.message
            assert "可信IP数量超限" in result.message
            assert state.app_ips["1000002"] == ["198.51.100.1", "203.0.113.2"]

    async def test_fails_when_dialog_stays_open(self, tmp_path):
        state = mock_wecom.MockWecomState(save_behavior="stuck")
        async with make_env(tmp_path, state) as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            assert result.ok is False
            assert "弹窗未关闭" in result.message

    async def test_fails_when_save_silently_dropped(self, tmp_path):
        state = mock_wecom.MockWecomState(save_behavior="silent_drop")
        async with make_env(tmp_path, state) as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            assert result.ok is False
            assert "回读校验失败" in result.message
            assert "192.0.2.99" in result.message

    async def test_unknown_app_fails_with_clear_message(self, tmp_path):
        async with make_env(tmp_path) as env:
            await do_login(env)
            result = await env.automation.update_app("9999999", ["192.0.2.99"])
            assert result.ok is False
            assert "应用不存在" in result.message

    async def test_session_expired_mid_update_raises(self, tmp_path):
        async with make_env(tmp_path) as env:
            await do_login(env)
            env.state.expire_all_sessions()
            with pytest.raises(SessionExpiredError):
                await env.automation.update_app("1000002", ["192.0.2.99"])
            assert env.db.get_kv("session_status") == "expired"
            assert any("登录已失效" in e["message"] for e in env.db.list_events(limit=10))

    async def test_update_without_any_session_raises(self, tmp_path):
        async with make_env(tmp_path) as env:
            with pytest.raises(SessionExpiredError):
                await env.automation.update_app("1000002", ["192.0.2.99"])

    async def test_custom_separator_is_used_when_saving(self, tmp_path):
        state = mock_wecom.MockWecomState(app_ips={"1000002": []})
        async with make_env(tmp_path, state, trusted_ip_separator="\n") as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.9", "192.0.2.10"])
            assert result.ok is True
            assert state.save_attempts[-1]["text"] == "192.0.2.9\n192.0.2.10"
            assert state.app_ips["1000002"] == ["192.0.2.9", "192.0.2.10"]

    async def test_update_app_rotates_and_persists_cookie(self, tmp_path):
        async with make_env(tmp_path) as env:
            await do_login(env)
            old_sid = next(c["value"] for c in env.session.load()["cookies"] if c["name"] == "sid")
            env.state.rotate_cookie_on_frame = True
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            assert result.ok is True
            new_sid = next(c["value"] for c in env.session.load()["cookies"] if c["name"] == "sid")
            assert new_sid != old_sid
            assert new_sid in env.state.sessions
