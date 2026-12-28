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
from wechatip.wecom import (
    SessionCheckInconclusive,
    SessionExpiredError,
    WeComAutomation,
    url_diag,
)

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
            # 测试默认用较短预算（正常 mock 页面瞬间渲染）；慢渲染测试单独覆盖 page_timeout
            page_timeout=setting_overrides.pop("page_timeout", 8.0),
            action_timeout=setting_overrides.pop("action_timeout", 1.5),
            confirm_timeout=setting_overrides.pop("confirm_timeout", 1.5),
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
        """接口回 ok 但弹窗不关且服务端未落库：仍按重新打开回读校验判失败（不会误报成功）。"""
        state = mock_wecom.MockWecomState(save_behavior="stuck")
        async with make_env(tmp_path, state) as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            assert result.ok is False
            assert "回读校验失败" in result.message
            assert "192.0.2.99" in result.message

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


class TestUpdateAppRobustness:
    """可信 IP 为空的新应用 / 编辑框不可编辑 / 弹窗关闭重试 / 失败诊断。"""

    async def test_new_app_with_empty_trusted_ip_succeeds(self, tmp_path):
        """从未配置过可信 IP 的新应用（列表为空）能正常写入并回读确认。"""
        state = mock_wecom.MockWecomState(app_ips={"1000005": []})
        async with make_env(tmp_path, state) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            assert result.ok is True, result.message
            assert result.changed is True
            assert state.app_ips["1000005"] == ["192.0.2.99"]
            assert "192.0.2.99" in result.message

    async def test_legacy_dialog_selectors_fallback(self, tmp_path):
        """弹窗里没有 js_ipConfig_* 类名时，靠兜底选择器（.ip_config_dialog textarea / 文本按钮）完成保存。"""
        state = mock_wecom.MockWecomState(app_ips={"1000002": []}, dialog_mode="legacy")
        async with make_env(tmp_path, state) as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            assert result.ok is True, result.message
            assert state.app_ips["1000002"] == ["192.0.2.99"]

    async def test_readonly_textarea_uses_js_fallback(self, tmp_path):
        """编辑框一直 readonly：fill 超时后走键盘/JS 兜底写入，保存与回读仍成功。"""
        state = mock_wecom.MockWecomState(app_ips={"1000002": []}, dialog_mode="readonly")
        async with make_env(tmp_path, state, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            assert result.ok is True, result.message
            assert state.app_ips["1000002"] == ["192.0.2.99"]
            assert len(state.save_attempts) == 1

    async def test_textarea_visible_but_disabled_waits_until_editable(self, tmp_path):
        """编辑框先可见但 disabled，稍后才可编辑：等待可编辑再写入，不因过早 fill 超时失败。"""
        state = mock_wecom.MockWecomState(
            app_ips={"1000002": []}, textarea_enable_delay_ms=500
        )
        async with make_env(tmp_path, state, action_timeout=2.0) as env:
            await do_login(env)
            started = time.monotonic()
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            elapsed = time.monotonic() - started
            assert result.ok is True, result.message
            assert state.app_ips["1000002"] == ["192.0.2.99"]
            assert elapsed >= 0.4, f"应等待编辑框变为可编辑，实际 {elapsed:.2f}s"

    async def test_dialog_closes_after_open_reclicks_config(self, tmp_path):
        """弹窗打开后立即关闭（新应用未初始化时的异常态）：自动重新点击「配置」再试并成功。"""
        state = mock_wecom.MockWecomState(app_ips={"1000002": []}, dialog_mode="close_first")
        async with make_env(tmp_path, state, action_timeout=0.7) as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            assert result.ok is True, result.message
            assert state.app_ips["1000002"] == ["192.0.2.99"]
            # 打开弹窗（首次异常关闭 + 重开 + 保存后回读）= 至少 3 次加载可信 IP
            assert state.dialog_open_count >= 3

    async def test_write_failure_reports_dialog_diagnostics(self, tmp_path):
        """写入全部兜底失败：错误信息含弹窗/编辑框状态、弹窗文案与页面摘要，且不含 Cookie/HTML。"""
        state = mock_wecom.MockWecomState(
            app_ips={"1000002": []}, dialog_mode="readonly_clear"
        )
        async with make_env(tmp_path, state, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            msg = result.message
            assert result.ok is False
            assert "写入可信 IP 失败" in msg
            assert "弹窗=打开" in msg
            assert "编辑框[textarea.js_ipConfig_textarea]=readonly" in msg
            assert "弹窗文字=" in msg and "配置企业可信IP" in msg
            assert "弹窗文案=" in msg and "确定" in msg
            assert "确定按钮=可见" in msg
            assert "URL=" in msg and "/wework_admin/frame#apps/modApiApp/1000002" in msg
            assert "标题=" in msg and "正文=" in msg
            assert "<textarea" not in msg and "<div" not in msg
            assert "sid=" not in msg and "Cookie" not in msg
            assert state.save_attempts == []
            assert state.app_ips["1000002"] == []

    async def test_missing_confirm_button_reports_diagnostics(self, tmp_path):
        """写入成功但找不到「确定」按钮：失败信息里能看到弹窗状态与可见文案。"""
        state = mock_wecom.MockWecomState(app_ips={"1000002": []}, dialog_mode="no_confirm")
        async with make_env(tmp_path, state) as env:
            await do_login(env)
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            msg = result.message
            assert result.ok is False
            assert "未找到「确定」按钮" in msg
            assert "弹窗=打开" in msg
            assert "编辑框[textarea.js_ipConfig_textarea]=可见可编辑" in msg
            assert "确定按钮=未找到" in msg
            assert "弹窗文字=" in msg and "配置企业可信IP" in msg
            assert "弹窗文案=" in msg and "取消" in msg
            assert "URL=" in msg
            assert state.app_ips["1000002"] == []

    async def test_secondary_confirm_dialog_is_clicked_automatically(self, tmp_path):
        """点击确定后出现二次确认弹窗（配置弹窗之外的 dialog）：自动点其中的「确定」并保存成功。"""
        state = mock_wecom.MockWecomState(app_ips={"1000005": []}, secondary_confirm=True)
        async with make_env(tmp_path, state) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            assert result.ok is True, result.message
            assert state.app_ips["1000005"] == ["192.0.2.99"]
            assert len(state.save_attempts) == 1

    async def test_save_ok_but_dialog_stays_open_verified_by_readback(self, tmp_path):
        """保存接口成功但弹窗不关（编辑框 disabled）：重新打开回读确认 IP 已生效即算成功。"""
        state = mock_wecom.MockWecomState(app_ips={"1000005": []}, save_behavior="ok_open")
        async with make_env(tmp_path, state, confirm_timeout=1.0, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            assert result.ok is True, result.message
            assert result.changed is True
            assert state.app_ips["1000005"] == ["192.0.2.99"]
            assert state.dialog_open_count >= 2  # 保存前打开 + 回读重新打开

    async def test_slow_save_beyond_action_timeout_succeeds(self, tmp_path):
        """保存接口较慢（超过 action_timeout 但在 confirm_timeout 内）：等到响应后正常成功。"""
        state = mock_wecom.MockWecomState(app_ips={"1000005": []}, save_delay_ms=1200)
        async with make_env(tmp_path, state, confirm_timeout=4.0, action_timeout=0.5) as env:
            await do_login(env)
            started = time.monotonic()
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            elapsed = time.monotonic() - started
            assert result.ok is True, result.message
            assert state.app_ips["1000005"] == ["192.0.2.99"]
            assert elapsed >= 1.0, f"应等待慢保存响应，实际 {elapsed:.2f}s"

    async def test_save_errcode_failure_reports_network_diag(self, tmp_path):
        """接口返回 errcode 但页面无错误提示：失败信息里能看到 errcode/errmsg 与 host+path（去 query）。"""
        state = mock_wecom.MockWecomState(app_ips={"1000005": []}, save_behavior="errcode_fail")
        async with make_env(tmp_path, state, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            msg = result.message
            assert result.ok is False
            assert "errcode=60020" in msg
            assert "not allow to access from your ip" in msg
            assert "POST 127.0.0.1:" in msg and "/wework_admin/api/app/trusted_ips" in msg
            assert "网络=" in msg
            assert "弹窗=打开" in msg
            assert "编辑框[textarea.js_ipConfig_textarea]=disabled" in msg
            assert "写入校验=一致" in msg
            net_part = msg.split("网络=", 1)[1].split("；", 1)[0]
            assert "?" not in net_part and "token" not in net_part.lower()
            assert state.app_ips["1000005"] == []

    async def test_toast_error_text_surfaces_with_diagnostics(self, tmp_path):
        """页面出现 toast 提示（保存未完成）：把它作为错误原因写进结果，并附弹窗/编辑框/写入校验诊断。"""
        state = mock_wecom.MockWecomState(
            app_ips={"1000005": []},
            save_behavior="stuck",
            hint_text="操作过于频繁，请稍后再试",
            hint_class="weui_toast",
        )
        async with make_env(tmp_path, state, confirm_timeout=2.0, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            msg = result.message
            assert result.ok is False
            assert "操作过于频繁，请稍后再试" in msg
            assert "弹窗=打开" in msg
            assert "编辑框[textarea.js_ipConfig_textarea]=disabled" in msg
            assert "写入校验=一致" in msg
            assert "页面提示=" in msg and "操作过于频繁" in msg
            assert "网络=" in msg and "errcode=0" in msg

    async def test_timeout_when_save_hangs_reports_diagnostics(self, tmp_path):
        """保存请求一直没响应、编辑框持续 disabled：在 confirm_timeout 后结束并给出完整诊断。"""
        state = mock_wecom.MockWecomState(
            app_ips={"1000005": []},
            save_delay_ms=3000,
            hint_text="请稍候，正在处理",
            hint_class="notice_tip",
        )
        async with make_env(tmp_path, state, confirm_timeout=0.8, action_timeout=0.5) as env:
            await do_login(env)
            started = time.monotonic()
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            elapsed = time.monotonic() - started
            msg = result.message
            assert result.ok is False
            assert "保存后配置弹窗未关闭" in msg
            assert "弹窗=打开" in msg
            assert "编辑框[textarea.js_ipConfig_textarea]=disabled" in msg
            assert "写入校验=一致" in msg and "期望" in msg and "实际" in msg
            assert "确定按钮=可见/文字=确定/class=js_ipConfig_confirmBtn" in msg
            assert "点击命中=" in msg
            assert "探测=" in msg
            assert "安全验证=无" in msg
            assert "原生对话框=无" in msg
            assert "弹窗文字=" in msg and "配置企业可信IP" in msg
            assert "弹窗文案=" in msg and "确定" in msg
            assert "页面提示=请稍候，正在处理" in msg
            assert "网络=POST 127.0.0.1:" in msg and "[fetch]→无响应" in msg
            assert "DOM=" in msg and "ipConfig" in msg
            assert "frames=" in msg and "新窗口=无" in msg and "iframe=0" in msg
            assert "URL=" in msg
            assert elapsed < 2.5, f"应按 confirm_timeout 预算结束，实际 {elapsed:.2f}s"

    async def test_no_request_after_confirm_reports_full_diagnostics(self, tmp_path):
        """点击确定后完全没发请求（0.1.9 线上场景）：超时诊断含探测动作、点击命中、DOM、安全验证、frames 等。"""
        state = mock_wecom.MockWecomState(app_ips={"1000005": []}, confirm_mode="no_request")
        async with make_env(tmp_path, state, confirm_timeout=2.0, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            msg = result.message
            assert result.ok is False
            assert "保存后配置弹窗未关闭" in msg
            assert "网络=未捕获到任何请求" in msg
            assert "点击命中=a.js_ipConfig_confirmBtn「确定」(命中确定按钮)" in msg
            assert "确定按钮=可见/文字=确定/class=js_ipConfig_confirmBtn" in msg
            assert "探测=" in msg and "再次点击确定" in msg and "按 Enter" in msg
            assert "键盘编辑(编辑框不可编辑，跳过)" in msg
            assert "安全验证=无" in msg
            assert "原生对话框=无" in msg
            assert "DOM=" in msg and "ipConfig" in msg and "toast" in msg
            assert "frames=" in msg and "/wework_admin/frame" in msg
            assert "新窗口=无" in msg
            assert "iframe=0" in msg
            assert state.save_attempts == []

    async def test_no_request_timeout_gives_receive_message_config_hint(self, tmp_path):
        """新应用未配置「接收消息→设置API接收」时点确定不发请求：超时消息给出明确配置提示与页面文案。"""
        state = mock_wecom.MockWecomState(
            app_ips={"1000005": []}, confirm_mode="no_request", show_receive_msg=True
        )
        async with make_env(tmp_path, state, confirm_timeout=1.5, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            msg = result.message
            assert result.ok is False
            assert "保存后配置弹窗未关闭" in msg
            assert "网络=未捕获到任何请求" in msg
            assert "提示=点击确定后未发出任何保存请求" in msg
            assert "接收消息 → 设置 API 接收" in msg
            assert "URL / Token / EncodingAESKey" in msg
            assert "接收消息=" in msg and "设置API接收" in msg
            assert "页面提示=" in msg and "接收消息未配置" in msg
            assert result.category == "need_receive_config"
            assert result.needs_user_config is True

    async def test_retry_click_triggers_save(self, tmp_path):
        """首次点击确定没发请求：探测阶段再次点击确定后触发保存并成功。"""
        state = mock_wecom.MockWecomState(app_ips={"1000005": []}, confirm_mode="retry_click")
        async with make_env(tmp_path, state, confirm_timeout=3.0, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            assert result.ok is True, result.message
            assert state.app_ips["1000005"] == ["192.0.2.99"]
            assert len(state.save_attempts) == 1

    async def test_enter_key_triggers_save(self, tmp_path):
        """再次点击确定仍无请求时，按 Enter 触发保存并成功。"""
        state = mock_wecom.MockWecomState(app_ips={"1000005": []}, confirm_mode="enter_only")
        async with make_env(tmp_path, state, confirm_timeout=3.0, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            assert result.ok is True, result.message
            assert state.app_ips["1000005"] == ["192.0.2.99"]
            assert len(state.save_attempts) == 1

    async def test_keyboard_edit_then_click_triggers_save(self, tmp_path):
        """点击/Enter 都无效时：聚焦编辑框退格重输最后一个字符（触发 input）后再点确定，保存成功。"""
        state = mock_wecom.MockWecomState(app_ips={"1000005": []}, confirm_mode="keyboard_edit")
        async with make_env(tmp_path, state, confirm_timeout=4.0, action_timeout=0.8) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            assert result.ok is True, result.message
            assert state.app_ips["1000005"] == ["192.0.2.99"]
            assert state.save_attempts and state.save_attempts[-1]["text"] == "192.0.2.99"

    async def test_native_confirm_dialog_accepted_and_recorded(self, tmp_path):
        """点击确定触发原生 confirm()：自动接受不卡住，并记录 dialog 类型/消息到诊断。"""
        state = mock_wecom.MockWecomState(
            app_ips={"1000005": []}, confirm_mode="no_request", native_confirm=True
        )
        async with make_env(tmp_path, state, confirm_timeout=1.5, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            msg = result.message
            assert result.ok is False
            assert "原生对话框=confirm「确认保存可信 IP 修改吗" in msg
            assert "网络=未捕获到任何请求" in msg
            assert "探测=" in msg

    async def test_captcha_panel_gives_clear_manual_hint(self, tmp_path):
        """点击确定后出现验证码面板/验证 iframe：立即给出明确中文提示，不再空等。"""
        state = mock_wecom.MockWecomState(app_ips={"1000005": []}, show_captcha=True)
        async with make_env(tmp_path, state, confirm_timeout=5.0, action_timeout=0.5) as env:
            await do_login(env)
            started = time.monotonic()
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            elapsed = time.monotonic() - started
            msg = result.message
            assert result.ok is False
            assert "企业微信要求安全验证，请在管理后台手动保存一次该应用的可信 IP" in msg
            assert "安全验证=检测到" in msg
            assert "iframe=1(/empty_frame)" in msg
            # 验证 iframe 加载的 document 请求会被全量请求记录捕获（不再只记 XHR/fetch）
            assert "网络=" in msg and "/empty_frame[document]" in msg
            assert elapsed < 2.5, f"检测到安全验证应立即返回，实际 {elapsed:.2f}s"
            assert state.save_attempts == []

    async def test_covered_confirm_button_hit_test_reports_overlay(self, tmp_path):
        """确定按钮被透明遮罩盖住：点击被拦截后回退 JS 点击；诊断里 elementFromPoint 命中遮罩。"""
        state = mock_wecom.MockWecomState(
            app_ips={"1000005": []}, dialog_mode="covered", confirm_mode="no_request"
        )
        async with make_env(tmp_path, state, confirm_timeout=1.5, action_timeout=0.5) as env:
            await do_login(env)
            result = await env.automation.update_app("1000005", ["192.0.2.99"])
            msg = result.message
            assert result.ok is False
            assert "点击命中=div.modal_mask(未命中确定按钮)" in msg
            assert "确定按钮=可见/文字=确定/class=js_ipConfig_confirmBtn" in msg
            assert "网络=未捕获到任何请求" in msg
            assert "探测=" in msg and "再次点击确定(JS)" in msg

    async def test_network_diag_strips_query_and_never_includes_headers(self):
        from wechatip.wecom import _format_network_diag

        text = _format_network_diag(
            [
                {
                    "method": "POST",
                    "url": "https://work.weixin.qq.com/wework_admin/x?token=SECRET&sid=abc",
                    "resource_type": "fetch",
                    "status": 200,
                    "errcode": 0,
                    "errmsg": "ok",
                }
            ],
            ["wss://work.weixin.qq.com/wework_admin/ws?token=SECRET"],
        )
        assert text == (
            "网络=POST work.weixin.qq.com/wework_admin/x[fetch]→200,errcode=0,errmsg=ok；"
            "WS=work.weixin.qq.com/wework_admin/ws"
        )
        assert "SECRET" not in text and "token=" not in text and "sid=" not in text
        assert _format_network_diag([]) == "网络=未捕获到任何请求"


class TestFetchAppName:
    async def test_fetch_app_name_reads_name_from_app_page(self, tmp_path):
        state = mock_wecom.MockWecomState(app_names={"1000002": "影视插件"})
        async with make_env(tmp_path, state=state) as env:
            await do_login(env)
            name = await env.automation.fetch_app_name("1000002")
            assert name == "影视插件"

    async def test_fetch_app_name_collapses_spaces_and_trims(self, tmp_path):
        state = mock_wecom.MockWecomState(app_names={"1000002": "  影视  插件  "})
        async with make_env(tmp_path, state=state) as env:
            await do_login(env)
            name = await env.automation.fetch_app_name("1000002")
            assert name == "影视 插件"

    async def test_fetch_app_name_missing_in_page_returns_none(self, tmp_path):
        state = mock_wecom.MockWecomState(app_names={})
        async with make_env(tmp_path, state=state) as env:
            await do_login(env)
            assert await env.automation.fetch_app_name("1000002") is None

    async def test_fetch_app_name_unknown_app_returns_none(self, tmp_path):
        async with make_env(tmp_path) as env:
            await do_login(env)
            assert await env.automation.fetch_app_name("9999999") is None

    async def test_fetch_app_name_without_session_returns_none(self, tmp_path):
        state = mock_wecom.MockWecomState(app_names={"1000002": "影视插件"})
        async with make_env(tmp_path, state=state) as env:
            assert env.session.load() is None
            assert await env.automation.fetch_app_name("1000002") is None

    async def test_fetch_app_name_session_expired_marks_expired(self, tmp_path):
        state = mock_wecom.MockWecomState(app_names={"1000002": "影视插件"})
        async with make_env(tmp_path, state=state) as env:
            await do_login(env)
            state.expire_all_sessions()
            assert await env.automation.fetch_app_name("1000002") is None
            assert env.db.get_kv("session_status") == "expired"
            events = [e["message"] for e in env.db.list_events(limit=20)]
            assert any("登录已失效" in m for m in events)

    async def test_fetch_app_names_returns_outcomes_for_multiple_apps(self, tmp_path):
        """一次调用获取多个应用名称（管理后台应用清单接口），逐个给出结果与原因。"""
        state = mock_wecom.MockWecomState(
            app_ips={"1000002": [], "2000003": []},
            app_names={"1000002": "影视插件", "2000003": "消息助手"},
        )
        async with make_env(tmp_path, state=state) as env:
            await do_login(env)
            outcomes = await env.automation.fetch_app_names(
                ["1000002", "2000003", "3000004"], inter_app_delay=0
            )
            assert outcomes["1000002"].ok and outcomes["1000002"].name == "影视插件"
            assert outcomes["2000003"].ok and outcomes["2000003"].name == "消息助手"
            assert outcomes["3000004"].name is None
            assert outcomes["3000004"].status == "not_found"
            assert "应用不存在" in outcomes["3000004"].reason

    async def test_fetch_app_names_without_session_reports_login_reason(self, tmp_path):
        state = mock_wecom.MockWecomState(app_names={"1000002": "影视插件"})
        async with make_env(tmp_path, state=state) as env:
            assert env.session.load() is None
            outcomes = await env.automation.fetch_app_names(["1000002"])
            assert outcomes["1000002"].name is None
            assert outcomes["1000002"].status == "not_logged_in"
            assert "尚未登录" in outcomes["1000002"].reason

    async def test_fetch_app_names_expired_reports_reason(self, tmp_path):
        state = mock_wecom.MockWecomState(app_names={"1000002": "影视插件"})
        async with make_env(tmp_path, state=state) as env:
            await do_login(env)
            state.expire_all_sessions()
            outcomes = await env.automation.fetch_app_names(["1000002"])
            assert outcomes["1000002"].status == "not_logged_in"
            assert "登录已失效" in outcomes["1000002"].reason
            assert env.db.get_kv("session_status") == "expired"

    async def test_fetch_names_falls_back_to_list_page_xhr(self, tmp_path):
        """直连接口不可用时，从应用管理列表页自身发出的 XHR 捕获应用清单。"""
        state = mock_wecom.MockWecomState(
            app_names={"1000002": "影视插件"}, app_list_direct_api=False
        )
        async with make_env(tmp_path, state=state) as env:
            await do_login(env)
            outcomes = await env.automation.fetch_app_names(["1000002"], inter_app_delay=0)
            assert outcomes["1000002"].name == "影视插件"
            assert any(path.startswith("/wework_admin/api/apps") for _, path in state.requests)
            # 列表页已拿到名称，无需再打开应用详情页
            assert not any("/wework_admin/api/app?" in path for _, path in state.requests)

    async def test_fetch_names_falls_back_to_detail_page_selector(self, tmp_path):
        """接口与列表页都不可用时，逐个打开应用详情页按选择器读取。"""
        state = mock_wecom.MockWecomState(
            app_names={"1000002": "影视插件"},
            app_list_direct_api=False,
            app_list_page_xhr=False,
        )
        async with make_env(tmp_path, state=state) as env:
            await do_login(env)
            outcomes = await env.automation.fetch_app_names(["1000002"], inter_app_delay=0)
            assert outcomes["1000002"].name == "影视插件"
            assert any("/wework_admin/api/app?" in path for _, path in state.requests)

    async def test_fetch_names_label_and_title_fallbacks(self, tmp_path):
        """详情页没有 .app_name 时，兜底读取「应用名称」标签附近的输入框或页面标题。"""
        for style in ("label", "title"):
            state = mock_wecom.MockWecomState(
                app_names={"1000002": "影视插件"},
                app_list_direct_api=False,
                app_list_page_xhr=False,
                app_name_style=style,
            )
            async with make_env(tmp_path / style, state=state) as env:
                await do_login(env)
                outcomes = await env.automation.fetch_app_names(["1000002"], inter_app_delay=0)
                assert outcomes["1000002"].name == "影视插件", f"style={style}"

    async def test_fetch_names_not_found_reports_page_changed_reason(self, tmp_path):
        state = mock_wecom.MockWecomState(
            app_names={"1000002": ""},
            app_list_direct_api=False,
            app_list_page_xhr=False,
            app_name_style="none",
        )
        async with make_env(tmp_path, state=state) as env:
            await do_login(env)
            outcomes = await env.automation.fetch_app_names(["1000002"], inter_app_delay=0)
            assert outcomes["1000002"].name is None
            assert outcomes["1000002"].status == "not_found"
            assert "未找到应用名称" in outcomes["1000002"].reason

    async def test_fetch_names_timeout_reports_reason_without_expiring_session(self, tmp_path):
        """页面慢/超时只给出超时原因，不误判登录失效；多个应用也不会逐个等满超时。"""
        state = mock_wecom.MockWecomState(
            app_names={"1000002": "影视插件", "2000003": "消息助手"},
            app_list_direct_api=False,
            app_list_page_xhr=False,
        )
        async with make_env(tmp_path, state=state, page_timeout=0.8, action_timeout=0.5) as env:
            await do_login(env)
            state.frame_render_delay_ms = 60000
            started = time.monotonic()
            outcomes = await env.automation.fetch_app_names(
                ["1000002", "2000003"], inter_app_delay=0
            )
            elapsed = time.monotonic() - started
            for app_id in ("1000002", "2000003"):
                assert outcomes[app_id].name is None
                assert outcomes[app_id].status == "timeout"
                assert "超时" in outcomes[app_id].reason
            assert env.db.get_kv("session_status") == "valid"
            assert elapsed < 6.0, f"超时后不应逐个应用重复等待，实际 {elapsed:.2f}s"


class TestSlowRenderAndDiagnostics:
    async def test_url_diag_strips_query_and_keeps_hash(self):
        assert (
            url_diag(
                "https://work.weixin.qq.com/wework_admin/frame?code=secret123#apps/modApiApp/1000002?x=1"
            )
            == "work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002"
        )
        login = url_diag("https://work.weixin.qq.com/wework_admin/loginpage_wx?from=myhome&token=SECRET")
        assert login == "work.weixin.qq.com/wework_admin/loginpage_wx"
        assert "secret" not in login.lower() and "token" not in login.lower()
        assert url_diag("") == "空"
        assert url_diag("not a url") == "not a url"

    async def test_slow_render_over_8s_still_succeeds(self, tmp_path):
        """DOM 延迟 12 秒才出现（远超旧的 8s 固定等待）也能成功更新。"""
        state = mock_wecom.MockWecomState(app_ips={"1000002": ["198.51.100.1"]})
        async with make_env(tmp_path, state, page_timeout=20.0, action_timeout=8.0) as env:
            await do_login(env)
            state.frame_render_delay_ms = 12000
            started = time.monotonic()
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            elapsed = time.monotonic() - started
            assert result.ok is True, result.message
            assert elapsed >= 11.5, f"应真的等待了慢渲染，实际 {elapsed:.2f}s"
            assert state.app_ips["1000002"] == ["198.51.100.1", "192.0.2.99"]
            # 只加载了一次（没白重试）
            assert state.frame_views >= 2  # 之前登录一次 + 本次更新一次

    async def test_timeout_retries_once_then_succeeds(self, tmp_path):
        """第一次加载超过预算（模拟卡住 60s 才渲染），自动重试第二次立即就绪并成功。"""
        state = mock_wecom.MockWecomState(app_ips={"1000002": []})
        async with make_env(tmp_path, state, page_timeout=1.2, action_timeout=3.0) as env:
            await do_login(env)
            before = state.frame_views
            state.frame_delay_queue = [60000, 0]
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            assert result.ok is True, result.message
            assert state.frame_views - before >= 2, "超时后应重新加载一次"
            assert state.app_ips["1000002"] == ["192.0.2.99"]

    async def test_timeout_twice_reports_actionable_diagnostics(self, tmp_path):
        """两次都超时：不再等满 8s，而是按配置预算失败并给出 URL/标题/正文诊断（不含 query）。"""
        state = mock_wecom.MockWecomState()
        async with make_env(tmp_path, state, page_timeout=0.8, action_timeout=0.5) as env:
            await do_login(env)
            before = state.frame_views
            state.frame_render_delay_ms = 60000
            started = time.monotonic()
            result = await env.automation.update_app("1000002", ["192.0.2.99"])
            elapsed = time.monotonic() - started
            msg = result.message
            assert result.ok is False
            assert "已重试 1 次" in msg and "未能进入管理后台" in msg
            assert "URL=" in msg and "/wework_admin/frame#apps/modApiApp/1000002" in msg
            url_part = msg.split("URL=", 1)[1].split("；", 1)[0]
            assert "?" not in url_part, f"诊断 URL 不应包含 query：{url_part}"
            assert "标题=企业微信管理后台" in msg
            assert "正文=" in msg
            assert state.frame_views - before >= 2
            assert 1.2 <= elapsed < 8.0, f"应按配置预算失败而非旧 8s，实际 {elapsed:.2f}s"
            assert state.app_ips["1000002"] == ["198.51.100.1", "203.0.113.2"]

    async def test_redirected_away_page_diagnostic(self, tmp_path):
        """页面被带到非管理后台地址时，超时诊断里能看到实际跳转的 host+path（去掉 query）。"""
        state = mock_wecom.MockWecomState()
        async with make_env(tmp_path, state, page_timeout=0.6, action_timeout=0.4) as env:
            await do_login(env)
            from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
            import threading

            class RedirectHandler(BaseHTTPRequestHandler):
                def log_message(self, *args):  # noqa: D401
                    return

                def do_GET(self):  # noqa: N802
                    if self.path.startswith("/wework_admin/frame"):
                        self.send_response(302)
                        self.send_header("Location", "/other/page?token=SECRET")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    body = b"<html><head><title>Other Page</title></head><body>redirected away</body></html>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
            httpd.daemon_threads = True
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                env.settings.wecom_origin = f"http://127.0.0.1:{httpd.server_address[1]}"
                result = await env.automation.update_app("1000002", ["192.0.2.99"])
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=3)
            assert result.ok is False
            msg = result.message
            assert "已重试 1 次" in msg
            assert "URL=127.0.0.1:" in msg and "/other/page" in msg
            assert "SECRET" not in msg and "token=" not in msg
            assert "标题=Other Page" in msg
            assert "redirected away" in msg

    async def test_keepalive_slow_render_is_inconclusive_not_expired(self, tmp_path):
        """保活校验页面超时：不判定登录失效、不记录「登录已失效」事件、错误只记一次，恢复后清除。"""
        state = mock_wecom.MockWecomState()
        async with make_env(tmp_path, state, page_timeout=0.8, action_timeout=0.5) as env:
            await do_login(env)
            assert await env.automation.keepalive() is True
            state.frame_render_delay_ms = 60000
            with pytest.raises(SessionCheckInconclusive) as excinfo:
                await env.automation.keepalive()
            detail = str(excinfo.value)
            assert "等待管理后台渲染超时" in detail and "URL=" in detail
            assert env.db.get_kv("session_status") == "valid"
            assert env.db.get_kv("session_check_error")

            def warn_events():
                return [
                    e for e in env.db.list_events(limit=50) if "暂未判定登录失效" in e["message"]
                ]

            assert len(warn_events()) == 1
            assert not any(
                "登录已失效，请重新扫码登录" == e["message"] for e in env.db.list_events(limit=50)
            )
            with pytest.raises(SessionCheckInconclusive):
                await env.automation.keepalive()
            assert len(warn_events()) == 1  # 同一错误不刷屏

            state.frame_render_delay_ms = 0
            assert await env.automation.keepalive() is True
            assert env.db.get_kv("session_check_error") is None
