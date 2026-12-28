"""调度器核心逻辑测试（不启动浏览器，纯内存替身）。"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from fakes import FakeAutomation, FakeDetector, failed_detection, ok_detection
from wechatip.config import Settings
from wechatip.db import Database
from wechatip.scheduler import BusyError, Scheduler
from wechatip.session import SessionStore
from wechatip.wecom import UpdateResult

pytestmark = pytest.mark.asyncio


def make_scheduler(
    tmp_path,
    *,
    detection=None,
    auto_update: bool = True,
    session_exists: bool = True,
    apps=("1000002",),
    disabled=(),
    **overrides,
):
    settings = Settings(
        data_dir=tmp_path / "data",
        scheduler_enabled=False,
        auto_update=auto_update,
        **overrides,
    )
    db = Database(settings.db_path)
    session = SessionStore(settings.session_path)
    if session_exists:
        session.save({"cookies": [{"name": "sid", "value": "fake"}], "origins": []})
    for app_id in apps:
        if db.get_app(app_id) is None:
            db.add_app(app_id)
    for app_id in disabled:
        db.set_app_enabled(app_id, False)
    detector = FakeDetector(detection)
    automation = FakeAutomation(session, db)
    scheduler = Scheduler(db, detector, automation, settings)
    return SimpleNamespace(
        db=db,
        session=session,
        detector=detector,
        automation=automation,
        scheduler=scheduler,
        settings=settings,
    )


class TestIpCheck:
    async def test_first_check_updates_apps_and_records_sync(self, tmp_path):
        env = make_scheduler(tmp_path)
        result = await env.scheduler.run_ip_check()
        assert result["ok"] is True
        assert result["changed"] is True
        assert result["ip_text"] == "203.0.113.5"
        assert [r["app_id"] for r in result["results"]] == ["1000002"]
        assert env.automation.update_calls == [("1000002", ["203.0.113.5"])]
        assert env.db.get_kv("last_ip") == "203.0.113.5"
        assert env.db.get_kv("last_check_ok") is True
        assert env.db.get_kv("last_synced_ip") == "203.0.113.5"
        assert env.db.get_kv("last_update_ok") is True
        app = env.db.get_app("1000002")
        assert app.last_status == "success"
        assert "203.0.113.5" in app.last_message

    async def test_same_ip_does_not_trigger_update_again(self, tmp_path):
        env = make_scheduler(tmp_path)
        await env.scheduler.run_ip_check()
        second = await env.scheduler.run_ip_check()
        assert second["ok"] is True
        assert second["changed"] is False
        assert second["results"] == []
        assert len(env.automation.update_calls) == 1

    async def test_ip_change_triggers_update_with_new_ip(self, tmp_path):
        env = make_scheduler(tmp_path)
        await env.scheduler.run_ip_check()
        env.detector.result = ok_detection("203.0.113.6")
        result = await env.scheduler.run_ip_check()
        assert result["changed"] is True
        assert result["ip_text"] == "203.0.113.6"
        assert env.automation.update_calls[-1] == ("1000002", ["203.0.113.6"])
        assert env.db.get_kv("last_synced_ip") == "203.0.113.6"
        change_events = [
            e for e in env.db.list_events(limit=50) if "检测到公网 IP" in e["message"]
        ]
        assert len(change_events) == 2

    async def test_auto_update_disabled_skips_update_then_enables(self, tmp_path):
        env = make_scheduler(tmp_path, auto_update=False)
        result = await env.scheduler.run_ip_check()
        assert result["ok"] is True
        assert result["results"] == []
        assert env.automation.update_calls == []
        assert env.db.get_kv("last_synced_ip") is None
        assert env.db.get_kv("last_ip") == "203.0.113.5"

        updated = env.scheduler.apply_settings({"auto_update": True})
        assert updated["auto_update"] is True
        result = await env.scheduler.run_ip_check()
        assert result["results"] and result["ok"] is True
        assert env.automation.update_calls == [("1000002", ["203.0.113.5"])]

    async def test_failed_update_is_retried_on_next_check(self, tmp_path):
        env = make_scheduler(tmp_path)
        env.automation.results["1000002"] = UpdateResult(False, "保存失败：弹窗未关闭")
        first = await env.scheduler.run_ip_check()
        assert first["ok"] is False
        assert env.db.get_kv("last_update_ok") is False
        assert env.db.get_kv("last_synced_ip") is None
        assert env.db.get_app("1000002").last_status == "failed"

        env.automation.results.pop("1000002")
        second = await env.scheduler.run_ip_check()  # IP 未变，但上次失败 → 重试
        assert second["ok"] is True
        assert len(env.automation.update_calls) == 2
        assert env.db.get_kv("last_update_ok") is True
        assert env.db.get_kv("last_synced_ip") == "203.0.113.5"

    async def test_disabled_apps_are_skipped(self, tmp_path):
        env = make_scheduler(tmp_path, apps=("1000002", "2000003"), disabled=("2000003",))
        result = await env.scheduler.run_ip_check()
        assert [r["app_id"] for r in result["results"]] == ["1000002"]
        assert env.automation.update_calls == [("1000002", ["203.0.113.5"])]
        assert env.db.get_app("2000003").last_status == "never"

    async def test_multiple_ips_joined_with_semicolon(self, tmp_path):
        env = make_scheduler(tmp_path, detection=ok_detection("192.0.2.1", "192.0.2.2"))
        result = await env.scheduler.run_ip_check()
        assert result["ip_text"] == "192.0.2.1;192.0.2.2"
        assert env.automation.update_calls == [("1000002", ["192.0.2.1", "192.0.2.2"])]
        assert env.db.get_kv("last_synced_ip") == "192.0.2.1;192.0.2.2"

    async def test_no_enabled_apps_still_detects(self, tmp_path):
        env = make_scheduler(tmp_path, apps=())
        result = await env.scheduler.run_ip_check()
        assert result["ok"] is True
        assert result["results"] == []
        assert env.automation.update_calls == []
        assert env.db.get_kv("last_ip") == "203.0.113.5"
        assert env.db.get_kv("last_synced_ip") is None

    async def test_detection_failure_keeps_previous_state(self, tmp_path):
        env = make_scheduler(tmp_path)
        await env.scheduler.run_ip_check()
        env.detector.result = failed_detection()
        result = await env.scheduler.run_ip_check()
        assert result["ok"] is False
        assert "检测失败" in result["message"]
        assert env.db.get_kv("last_ip") == "203.0.113.5"
        assert env.db.get_kv("last_check_ok") is False
        assert env.db.get_kv("last_check_error")
        assert env.db.get_kv("last_synced_ip") == "203.0.113.5"  # 保持不变
        assert len(env.automation.update_calls) == 1

    async def test_detector_exception_is_handled(self, tmp_path):
        env = make_scheduler(tmp_path)
        env.detector.result = RuntimeError("全部查询源超时")
        result = await env.scheduler.run_ip_check()
        assert result["ok"] is False
        assert env.db.get_kv("last_check_ok") is False
        assert "全部查询源超时" in env.db.get_kv("last_check_error")


class TestUpdateAll:
    async def test_manual_update_detects_then_updates_all(self, tmp_path):
        env = make_scheduler(tmp_path, apps=("1000002", "2000003"))
        result = await env.scheduler.run_update_all()
        assert result["ok"] is True
        assert [r["app_id"] for r in result["results"]] == ["1000002", "2000003"]
        assert env.detector.calls == 1
        assert env.db.get_kv("last_ip") == "203.0.113.5"
        assert env.db.get_kv("last_synced_ip") == "203.0.113.5"

    async def test_manual_update_without_apps(self, tmp_path):
        env = make_scheduler(tmp_path, apps=())
        result = await env.scheduler.run_update_all()
        assert result["ok"] is False
        assert "没有已启用的应用" in result["message"]

    async def test_manual_update_without_session(self, tmp_path):
        env = make_scheduler(tmp_path, session_exists=False)
        result = await env.scheduler.run_update_all()
        assert result["ok"] is False
        assert "登录" in result["message"]
        assert env.automation.update_calls == []
        assert env.db.get_kv("last_update_ok") is False

    async def test_manual_update_detection_failure(self, tmp_path):
        env = make_scheduler(tmp_path, detection=failed_detection())
        result = await env.scheduler.run_update_all()
        assert result["ok"] is False
        assert "检测失败" in result["message"]
        assert env.automation.update_calls == []

    async def test_no_session_warns_only_once(self, tmp_path):
        env = make_scheduler(tmp_path, session_exists=False)
        await env.scheduler.run_update_all()
        await env.scheduler.run_update_all()
        await env.scheduler.run_ip_check()
        warnings = [e for e in env.db.list_events(limit=50) if "尚未登录" in e["message"]]
        assert len(warnings) == 1

    async def test_expired_session_skips_auto_update_and_manual_reports(self, tmp_path):
        env = make_scheduler(tmp_path)
        env.db.set_kv("session_status", "expired")

        auto_result = await env.scheduler.run_ip_check()
        assert auto_result["ok"] is True  # 检测本身成功，但不同步
        assert env.automation.update_calls == []

        manual = await env.scheduler.run_update_all()
        assert manual["ok"] is False
        assert manual["session_expired"] is True
        assert "登录已失效" in manual["message"]
        assert env.automation.update_calls == []

        # 反复自动检测不会刷出重复的过期/失败事件
        await env.scheduler.run_ip_check()
        await env.scheduler.run_ip_check()
        expired_events = [
            e
            for e in env.db.list_events(limit=200)
            if "登录已失效" in e["message"] or "尚未登录" in e["message"]
        ]
        assert expired_events == []

    async def test_expired_session_auto_update_resumes_after_relogin(self, tmp_path):
        env = make_scheduler(tmp_path)
        env.db.set_kv("session_status", "expired")
        await env.scheduler.run_ip_check()
        assert env.automation.update_calls == []
        env.db.set_kv("session_status", "valid")  # 模拟重新扫码登录成功
        result = await env.scheduler.run_ip_check()
        assert result["ok"] is True
        assert env.automation.update_calls == [("1000002", ["203.0.113.5"])]

    async def test_session_expired_during_update_marks_state(self, tmp_path):
        from wechatip.wecom import SessionExpiredError

        env = make_scheduler(tmp_path, apps=("1000002", "2000003"))
        env.automation.results["1000002"] = SessionExpiredError("登录已失效，请重新扫码登录")
        result = await env.scheduler.run_update_all()
        assert result["ok"] is False
        assert result["session_expired"] is True
        assert "登录已失效" in result["message"]
        assert len(result["results"]) == 1
        assert env.automation.update_calls == [("1000002", ["203.0.113.5"])]
        assert env.db.get_kv("last_update_ok") is False
        assert env.db.get_kv("last_synced_ip") is None
        assert env.db.get_app("1000002").last_status == "failed"
        assert env.db.get_app("2000003").last_status == "never"


class TestKeepaliveAndBusy:
    async def test_run_keepalive_delegates(self, tmp_path):
        env = make_scheduler(tmp_path)
        assert await env.scheduler.run_keepalive() is True
        assert env.automation.keepalive_calls == 1
        env.automation.keepalive_ok = False
        assert await env.scheduler.run_keepalive() is False

    async def test_busy_guard(self, tmp_path):
        env = make_scheduler(tmp_path)

        class SlowDetector(FakeDetector):
            def __init__(self):
                super().__init__()
                self.gate = asyncio.Event()
                self.started = asyncio.Event()

            async def detect(self):
                self.started.set()
                await self.gate.wait()
                return ok_detection("203.0.113.5")

        slow = SlowDetector()
        env.scheduler.detector = slow
        task = asyncio.create_task(env.scheduler.run_ip_check())
        await slow.started.wait()
        with pytest.raises(BusyError):
            await env.scheduler.run_update_all()
        with pytest.raises(BusyError):
            await env.scheduler.run_ip_check()
        assert await env.scheduler.run_keepalive() is False
        slow.gate.set()
        await task

    async def test_detection_result_recorded_under_double_check(self, tmp_path):
        env = make_scheduler(tmp_path)
        await env.scheduler.run_ip_check()
        await env.scheduler.run_ip_check()
        assert env.detector.calls == 2

    async def test_keepalive_inconclusive_does_not_fire_notify_hook(self, tmp_path):
        from wechatip.wecom import SessionCheckInconclusive

        env = make_scheduler(tmp_path)
        fired: list[int] = []

        async def hook() -> None:
            fired.append(1)

        env.scheduler.on_session_invalid = hook
        # 页面加载超时等不确定情况：不判定失效、不触发登录通知
        env.automation.keepalive_exception = SessionCheckInconclusive("页面加载超时")
        assert await env.scheduler.run_keepalive() is False
        assert fired == []
        # 普通异常同样不当作登录失效
        env.automation.keepalive_exception = RuntimeError("浏览器崩溃")
        assert await env.scheduler.run_keepalive() is False
        assert fired == []
        # 明确保活失败（会话失效）才触发通知回调
        env.automation.keepalive_exception = None
        env.automation.keepalive_ok = False
        assert await env.scheduler.run_keepalive() is False
        assert fired == [1]
        assert env.db.get_kv("session_status") == "expired"


class TestSettings:
    async def test_apply_settings_validates_and_persists(self, tmp_path):
        env = make_scheduler(tmp_path)
        updated = env.scheduler.apply_settings(
            {"ip_check_interval": 300, "keepalive_interval": 120, "auto_update": False}
        )
        assert updated == {
            "ip_check_interval": 300,
            "keepalive_interval": 120,
            "auto_update": False,
            "trusted_ip_limit": 3,
        }
        assert env.db.get_kv("settings")["ip_check_interval"] == 300
        event = env.db.list_events(limit=5)[0]
        assert "设置" in event["message"]

    @pytest.mark.parametrize(
        "patch",
        [
            {"ip_check_interval": 10},
            {"ip_check_interval": 3601},
            {"keepalive_interval": 10},
            {"keepalive_interval": 99999},
            {"ip_check_interval": "abc"},
            {"auto_update": "yes"},
        ],
    )
    async def test_apply_settings_rejects_invalid(self, tmp_path, patch):
        env = make_scheduler(tmp_path)
        with pytest.raises(ValueError):
            env.scheduler.apply_settings(patch)
        assert env.db.get_kv("settings") is None

    async def test_settings_survive_restart(self, tmp_path):
        env = make_scheduler(tmp_path)
        env.scheduler.apply_settings({"ip_check_interval": 600})
        env.db.close()
        env2 = make_scheduler(tmp_path)
        assert env2.scheduler.effective_settings()["ip_check_interval"] == 600


class TestLoops:
    async def test_loops_run_and_stop(self, tmp_path):
        env = make_scheduler(tmp_path, ip_check_interval=1, keepalive_interval=1)
        env.scheduler.start()
        try:
            assert env.scheduler.is_running is True
            deadline = time.monotonic() + 5
            while env.detector.calls < 1 and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            assert env.detector.calls >= 1
            assert env.scheduler.next_ip_check_at is not None
            assert env.scheduler.next_keepalive_at is not None

            deadline = time.monotonic() + 5
            while env.automation.keepalive_calls < 1 and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            assert env.automation.keepalive_calls >= 1
        finally:
            await env.scheduler.stop()
        assert env.scheduler.is_running is False
        calls_at_stop = env.detector.calls
        await asyncio.sleep(1.3)
        assert env.detector.calls == calls_at_stop

    async def test_start_twice_is_safe(self, tmp_path):
        env = make_scheduler(tmp_path, ip_check_interval=1, keepalive_interval=1)
        env.scheduler.start()
        env.scheduler.start()
        try:
            await asyncio.sleep(0.3)
            assert env.scheduler.is_running is True
        finally:
            await env.scheduler.stop()

    async def test_loop_survives_failing_detection(self, tmp_path):
        env = make_scheduler(
            tmp_path, detection=failed_detection(), ip_check_interval=1, keepalive_interval=10
        )
        env.scheduler.start()
        try:
            await asyncio.sleep(0.5)
            assert env.detector.calls >= 1
            assert env.scheduler.is_running is True
        finally:
            await env.scheduler.stop()


class TestUserConfigFailureCategory:
    async def test_result_includes_ip_fields_category_and_changed(self, tmp_path):
        from wechatip.wecom import FAILURE_NEED_RECEIVE_CONFIG

        env = make_scheduler(tmp_path)
        env.automation.results["1000002"] = UpdateResult(
            False,
            "保存后配置弹窗未关闭：请先配置「接收消息 → 设置 API 接收」",
            category=FAILURE_NEED_RECEIVE_CONFIG,
        )
        result = await env.scheduler.run_update_all()
        assert result["ip_text"] == "203.0.113.5"
        assert result["previous_ip"] == ""
        assert result["changed"] is True
        item = result["results"][0]
        assert item["app_id"] == "1000002"
        assert item["ok"] is False
        assert item["changed"] is False
        assert item["category"] == FAILURE_NEED_RECEIVE_CONFIG

    async def test_hook_called_every_round_with_results(self, tmp_path):
        from wechatip.wecom import FAILURE_NEED_RECEIVE_CONFIG

        env = make_scheduler(tmp_path)
        seen: list[list[dict]] = []

        async def hook(results) -> None:
            seen.append(results)

        env.scheduler.on_user_config_required = hook
        env.automation.results["1000002"] = UpdateResult(
            False, "失败", category=FAILURE_NEED_RECEIVE_CONFIG
        )
        await env.scheduler.run_update_all()
        assert len(seen) == 1
        assert seen[0][0]["app_id"] == "1000002"
        assert seen[0][0]["category"] == FAILURE_NEED_RECEIVE_CONFIG
        # 成功后也会回调（通知模块据此重置节流标记）
        env.automation.results.pop("1000002")
        await env.scheduler.run_update_all()
        assert len(seen) == 2 and seen[1][0]["ok"] is True

    async def test_unexpected_exception_message_classified(self, tmp_path):
        from wechatip.wecom import FAILURE_NEED_RECEIVE_CONFIG

        env = make_scheduler(tmp_path)
        env.automation.results["1000002"] = RuntimeError(
            "页面提示：请先配置「接收消息 → 设置 API 接收」"
        )
        result = await env.scheduler.run_update_all()
        assert result["results"][0]["ok"] is False
        assert result["results"][0]["category"] == FAILURE_NEED_RECEIVE_CONFIG

    async def test_hook_exception_does_not_break_update(self, tmp_path):
        env = make_scheduler(tmp_path)

        async def hook(results) -> None:
            raise RuntimeError("hook boom")

        env.scheduler.on_user_config_required = hook
        result = await env.scheduler.run_update_all()
        assert result["ok"] is True

    async def test_classify_and_predicate(self):
        from wechatip.wecom import (
            FAILURE_NEED_RECEIVE_CONFIG,
            UpdateResult,
            classify_update_failure,
            is_user_config_failure,
        )

        assert (
            classify_update_failure("请先在管理后台为该应用配置「接收消息 → 设置 API 接收」")
            == FAILURE_NEED_RECEIVE_CONFIG
        )
        assert classify_update_failure("页面提示：设置API接收") == FAILURE_NEED_RECEIVE_CONFIG
        assert classify_update_failure("保存接口返回 errcode 500") == ""
        assert is_user_config_failure(FAILURE_NEED_RECEIVE_CONFIG) is True
        assert is_user_config_failure("") is False
        assert is_user_config_failure(None) is False
        assert UpdateResult(False, "x", category=FAILURE_NEED_RECEIVE_CONFIG).needs_user_config is True
        assert UpdateResult(True, "x", category=FAILURE_NEED_RECEIVE_CONFIG).needs_user_config is False
        assert UpdateResult(False, "x").needs_user_config is False
