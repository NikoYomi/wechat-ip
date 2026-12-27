"""应用名称解析与后台获取服务的纯逻辑测试（不启动浏览器）。"""

from __future__ import annotations

import asyncio
import time

import pytest

from wechatip.app_names import AppNameService
from wechatip.db import Database
from wechatip.session import SessionStore
from wechatip.wecom import (
    AppNameOutcome,
    extract_app_name_map,
    looks_like_app_name,
    name_from_page_title,
    payload_indicates_logout,
)


class TestParsingHelpers:
    def test_extract_app_name_map_from_corp_application_payload(self):
        payload = {
            "result": {"errCode": 0, "message": ""},
            "data": {
                "openapi_apps": [
                    {"app_id": "1000002", "app_open_id": "1000002", "name": "影视插件"},
                    {"appid": "1000003", "agentid": "1000003", "app_name": "消息助手"},
                    {"appId": "1000004", "appName": "  日程  提醒  "},
                ],
                "system_apps": [
                    {"app_open_id": "2000001", "name": "通讯录同步助手"},
                ],
            },
        }
        names = extract_app_name_map(payload)
        assert names["1000002"] == "影视插件"
        assert names["1000002"] == "影视插件"  # app_open_id 即 AgentId
        assert names["1000003"] == "消息助手"
        assert names["1000003"] == "消息助手"
        assert names["1000004"] == "日程 提醒"
        assert names["2000001"] == "通讯录同步助手"

    def test_extract_app_name_map_ignores_generic_or_invalid_entries(self):
        payload = {
            "items": [
                {"app_id": "1000002", "name": ""},
                {"app_id": "1000003", "name": "   "},
                {"app_id": "1000004", "name": "应用管理"},  # 通用文案
                {"app_id": "abc", "name": "非数字编号"},
                {"app_id": "1000005", "title": "请输入应用名称"},
                {"app_id": 123, "name": "太短的编号"},
            ]
        }
        assert extract_app_name_map(payload) == {}

    def test_name_from_page_title(self):
        assert name_from_page_title("影视插件 - 企业微信") == "影视插件"
        assert name_from_page_title("消息助手_企业微信管理后台") == "消息助手"
        assert name_from_page_title("企业微信管理后台") == ""
        assert name_from_page_title("企业微信登录") == ""
        assert name_from_page_title("登录 - 企业微信") == ""
        assert name_from_page_title("") == ""

    def test_looks_like_app_name(self):
        assert looks_like_app_name("影视插件")
        assert not looks_like_app_name("")
        assert not looks_like_app_name("应用管理")
        assert not looks_like_app_name("请输入应用名称")
        assert not looks_like_app_name("企业微信管理后台")

    def test_payload_indicates_logout(self):
        assert payload_indicates_logout({"result": {"errCode": -3, "message": "outsession"}})
        assert payload_indicates_logout({"errcode": 42001, "errmsg": "access_token expired"})
        assert payload_indicates_logout({"result": {"errCode": 40014}})
        assert not payload_indicates_logout({"result": {"errCode": 0, "message": ""}})
        assert not payload_indicates_logout({"result": {"errCode": 500, "message": "server error"}})
        assert not payload_indicates_logout({"data": {}})
        assert not payload_indicates_logout([])


class _SessionOnlyAutomation:
    """只实现旧接口 fetch_app_name 的替身（验证服务兼容逐个获取 + 串行 + 间隔）。"""

    def __init__(self, names: dict[str, str]) -> None:
        self.names = names
        self.calls: list[str] = []
        self.active = 0
        self.max_active = 0

    async def fetch_app_name(self, app_id: str, *, timeout_ms: int | None = None) -> str | None:
        self.calls.append(app_id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0.02)
            return self.names.get(app_id)
        finally:
            self.active -= 1


@pytest.fixture
def service_env(tmp_path):
    db = Database(tmp_path / "data" / "wechatip.db")
    session = SessionStore(tmp_path / "data" / "session.json")
    yield db, session
    db.close()


async def test_service_falls_back_to_fetch_app_name_when_batch_api_missing(service_env):
    db, session = service_env
    db.add_app("1000002")
    db.add_app("2000003")
    automation = _SessionOnlyAutomation({"1000002": "影视插件"})
    service = AppNameService(db, session, automation, delay=0.01)
    queued = service.schedule(None, source="startup")
    assert queued == ["1000002", "2000003"]
    await service.wait_idle()
    assert automation.max_active == 1  # 串行
    assert db.get_app("1000002").name == "影视插件"
    assert db.get_app("2000003").name == ""
    assert db.get_app("2000003").name_status == "failed"
    assert "未找到应用名称" in db.get_app("2000003").name_message


async def test_service_does_not_call_fetcher_for_manual_names(service_env):
    db, session = service_env
    db.add_app("1000002")
    db.set_app_name("1000002", "手动命名")
    automation = _SessionOnlyAutomation({"1000002": "自动名字"})
    service = AppNameService(db, session, automation, delay=0)
    assert service.schedule(None, source="startup") == []
    assert service.schedule(["1000002"], source="manual", force=True) == []
    await service.wait_idle()
    assert automation.calls == []
    assert db.get_app("1000002").name == "手动命名"
    assert db.get_app("1000002").name_status == "manual"


async def test_service_auto_source_skips_previously_failed_but_startup_retries(service_env):
    db, session = service_env
    db.add_app("1000002")
    db.record_app_name_failure("1000002", "页面已改版，未找到应用名称", ts=time.time())
    automation = _SessionOnlyAutomation({"1000002": "影视插件"})
    service = AppNameService(db, session, automation, delay=0)
    assert service.schedule(None, source="auto") == []
    assert service.schedule(None, source="startup") == ["1000002"]
    await service.wait_idle()
    assert db.get_app("1000002").name == "影视插件"


async def test_service_waits_for_busy_scheduler_before_fetching(service_env):
    db, session = service_env
    db.add_app("1000002")
    automation = _SessionOnlyAutomation({"1000002": "影视插件"})
    busy = {"value": True}
    service = AppNameService(
        db,
        session,
        automation,
        delay=0,
        busy_check=lambda: busy["value"],
        busy_wait=1.0,
    )
    service.schedule(["1000002"], source="manual", force=True)
    await asyncio.sleep(0.1)
    assert automation.calls == []  # 调度器忙时先等待
    busy["value"] = False
    await service.wait_idle()
    assert automation.calls == ["1000002"]
    assert db.get_app("1000002").name == "影视插件"


async def test_service_records_reason_change_events_once(service_env):
    db, session = service_env

    class _Failing:
        async def fetch_app_names(self, app_ids, *, timeout_ms=None):
            return {
                app_id: AppNameOutcome(status="not_found", reason="页面已改版，未找到应用名称")
                for app_id in app_ids
            }

    db.add_app("1000002")
    service = AppNameService(db, session, _Failing(), delay=0)
    service.schedule(["1000002"], source="manual", force=True)
    await service.wait_idle()
    service.schedule(["1000002"], source="manual", force=True)
    await service.wait_idle()
    events = [e["message"] for e in db.list_events(limit=50) if "名称失败" in e["message"]]
    assert len(events) == 1
    assert "获取应用 1000002 的名称失败" in events[0]
