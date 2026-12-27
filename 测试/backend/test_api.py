"""FastAPI 路由与调度器（使用内存替身，不启动浏览器、不访问外网）。"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from fakes import FakeAutomation, FakeDetector, FakeLogin, failed_detection, ok_detection
from wechatip.config import Settings
from wechatip.db import Database
from wechatip.main import create_app
from wechatip.session import SessionStore
from wechatip.wecom import UpdateResult

pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def make_api(
    tmp_path,
    *,
    detection=None,
    session_cookie: str | None = None,
    seed=None,
    setup_automation=None,
    **setting_overrides,
):
    setting_overrides.setdefault("pbkdf2_iterations", 1000)
    setting_overrides.setdefault("app_name_delay", 0.0)
    settings = Settings(
        data_dir=tmp_path / "data", scheduler_enabled=False, **setting_overrides
    )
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
    if seed is not None:
        seed(db, session)
    detector = FakeDetector(detection)
    automation = FakeAutomation(session, db)
    if setup_automation is not None:
        setup_automation(automation)
    login = FakeLogin()
    app = create_app(
        settings,
        detector=detector,
        automation=automation,
        login_manager=login,
        start_scheduler=False,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 登录鉴权上线后，现有 API 测试统一先用默认账号登录（鉴权专项测试见 test_auth.py）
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
            )
    db.close()


class TestHealthAndStatus:
    async def test_health(self, tmp_path):
        async with make_api(tmp_path) as env:
            res = await env.client.get("/api/health")
            assert res.status_code == 200
            assert res.json() == {"ok": True}

    async def test_initial_status_shape_and_defaults(self, tmp_path):
        async with make_api(tmp_path) as env:
            res = await env.client.get("/api/status")
            assert res.status_code == 200
            data = res.json()
            assert data["ip"]["current"] is None
            assert data["ip"]["check_ok"] is None
            assert data["ip"]["last_update_ok"] is None
            assert data["session"]["status"] == "none"
            assert data["login"]["state"] == "idle"
            assert data["login"]["ttl"] == 115
            assert data["apps_summary"] == {"total": 0, "enabled": 0, "ok": 0, "failed": 0}
            settings_payload = data["settings"]
            assert settings_payload["ip_check_interval"] == 180
            assert settings_payload["keepalive_interval"] == 300
            assert settings_payload["auto_update"] is True
            assert settings_payload["trusted_ip_limit"] == 3
            assert settings_payload["notify"] == {
                "enabled": False,
                "corpid": "",
                "agent_id": None,
                "touser": "@all",
                "base_url": "",
                "has_secret": False,
                "configured": False,
                "has_callback_token": False,
                "has_callback_aes_key": False,
                "callback_configured": False,
                "notify_on_ip_update": True,
                "max_qr_pushes": 5,
                "min_interval": 30,
                "active": False,
                "pushes": 0,
            }
            assert data["scheduler"]["running"] is False
            assert isinstance(data["server_time"], float)

    async def test_session_file_sets_unknown_status_on_startup(self, tmp_path):
        async with make_api(tmp_path, session_cookie="abc") as env:
            data = (await env.client.get("/api/status")).json()
            assert data["session"]["status"] == "unknown"

    async def test_status_and_events_never_leak_cookie_values(self, tmp_path):
        secret = "TOP_SECRET_SESSION_VALUE_123"
        async with make_api(tmp_path, session_cookie=secret) as env:
            for path in ("/api/status", "/api/events", "/api/apps", "/api/settings"):
                body = (await env.client.get(path)).text
                assert secret not in body, f"{path} 泄漏了 cookie 值"
            logout = await env.client.post("/api/logout")
            assert secret not in logout.text
            assert secret not in json.dumps(env.db.list_events(limit=100), ensure_ascii=False)


class TestAppsApi:
    async def test_add_app_by_id_and_by_url(self, tmp_path):
        async with make_api(tmp_path) as env:
            res = await env.client.post("/api/apps", json={"input": "1000002"})
            assert res.status_code == 201
            record = res.json()
            assert record["app_id"] == "1000002"
            assert record["enabled"] is True
            assert record["last_status"] == "never"
            assert record["last_run_at"] is None

            url = "https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/2000003"
            res2 = await env.client.post("/api/apps", json={"input": f"  {url} "})
            assert res2.status_code == 201
            assert res2.json()["app_id"] == "2000003"

            listed = (await env.client.get("/api/apps")).json()
            assert [a["app_id"] for a in listed] == ["1000002", "2000003"]
            events = env.db.list_events(limit=20)
            assert any("1000002" in e["message"] for e in events)

    async def test_duplicate_and_invalid_inputs(self, tmp_path):
        async with make_api(tmp_path) as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            dup = await env.client.post("/api/apps", json={"input": "modApiApp/1000002"})
            assert dup.status_code == 409
            assert "1000002" in dup.json()["detail"]
            assert "已在列表" in dup.json()["detail"]

            for bad in ("", "   ", "abc", "https://example.com/foo", "12"):
                res = await env.client.post("/api/apps", json={"input": bad})
                assert res.status_code == 400, bad
                assert isinstance(res.json()["detail"], str)
                assert res.json()["detail"]  # 中文错误说明

    async def test_toggle_and_delete_app(self, tmp_path):
        async with make_api(tmp_path) as env:
            await env.client.post("/api/apps", json={"input": "1000002"})

            res = await env.client.patch("/api/apps/1000002", json={"enabled": False})
            assert res.status_code == 200
            assert res.json()["enabled"] is False
            assert (await env.client.get("/api/apps")).json()[0]["enabled"] is False

            missing = await env.client.patch("/api/apps/9999999", json={"enabled": True})
            assert missing.status_code == 404

            res = await env.client.delete("/api/apps/1000002")
            assert res.status_code == 200
            assert res.json()["ok"] is True
            assert (await env.client.get("/api/apps")).json() == []

            missing = await env.client.delete("/api/apps/1000002")
            assert missing.status_code == 404

            messages = [e["message"] for e in env.db.list_events(limit=50)]
            assert any("停用" in m for m in messages)
            assert any("删除" in m for m in messages)

    async def test_app_name_auto_fetch_and_manual_edit(self, tmp_path):
        async def wait_name_tasks(env):
            await env.app.state.app_names.wait_idle()

        async with make_api(tmp_path) as env:
            env.automation.app_names["1000002"] = "影视插件"
            res = await env.client.post("/api/apps", json={"input": "1000002"})
            assert res.status_code == 201
            assert res.json()["name"] == ""  # 先添加成功，名称后台补齐
            await wait_name_tasks(env)
            assert env.automation.fetch_app_name_calls == ["1000002"]
            listed = (await env.client.get("/api/apps")).json()
            assert listed[0]["name"] == "影视插件"
            assert any(
                "已自动获取应用 1000002 的名称：影视插件" in e["message"]
                for e in env.db.list_events(limit=50)
            )

            # 手动改名：压空白并保存；后台再次自动获取不会覆盖手动名称
            res = await env.client.patch("/api/apps/1000002", json={"name": "  我的  应用 "})
            assert res.status_code == 200
            assert res.json()["name"] == "我的 应用"
            assert env.db.set_app_name_if_empty("1000002", "自动新名字") is None
            assert (await env.client.get("/api/apps")).json()[0]["name"] == "我的 应用"
            assert any(
                "应用 1000002 名称已更新为「我的 应用」" in e["message"]
                for e in env.db.list_events(limit=50)
            )

            # 清空名称后再自动获取可以写入
            res = await env.client.patch("/api/apps/1000002", json={"name": ""})
            assert res.status_code == 200 and res.json()["name"] == ""
            record = env.db.set_app_name_if_empty("1000002", "自动新名字")
            assert record is not None and record.name == "自动新名字"
            assert any(
                "已清空应用 1000002 的名称" in e["message"]
                for e in env.db.list_events(limit=50)
            )

    async def test_app_name_fetch_failure_does_not_block_add(self, tmp_path):
        async with make_api(tmp_path) as env:
            # 未配置 app_names → 自动获取返回 None，添加照常成功
            res = await env.client.post("/api/apps", json={"input": "1000002"})
            assert res.status_code == 201 and res.json()["name"] == ""
            await env.app.state.app_names.wait_idle()
            listed = (await env.client.get("/api/apps")).json()
            assert listed[0]["name"] == ""
            assert not any("已自动获取应用" in e["message"] for e in env.db.list_events(limit=50))

    async def test_batch_add_fetches_names_in_background(self, tmp_path):
        async with make_api(tmp_path) as env:
            env.automation.app_names["1000002"] = "影视插件"
            res = await env.client.post("/api/apps/batch", json={"input": "1000002, 2000003"})
            assert res.status_code == 200
            assert [a["app_id"] for a in res.json()["added"]] == ["1000002", "2000003"]
            await env.app.state.app_names.wait_idle()
            listed = {a["app_id"]: a for a in (await env.client.get("/api/apps")).json()}
            assert listed["1000002"]["name"] == "影视插件"
            assert listed["2000003"]["name"] == ""
            assert sorted(env.automation.fetch_app_name_calls) == ["1000002", "2000003"]

    async def test_patch_app_name_and_enabled_validation(self, tmp_path):
        async with make_api(tmp_path) as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            assert (await env.client.patch("/api/apps/1000002", json={})).status_code == 400
            too_long = await env.client.patch("/api/apps/1000002", json={"name": "x" * 65})
            assert too_long.status_code == 400
            assert "应用名称过长" in too_long.json()["detail"]
            missing = await env.client.patch("/api/apps/9999999", json={"name": "不存在"})
            assert missing.status_code == 404
            both = await env.client.patch(
                "/api/apps/1000002", json={"enabled": False, "name": "影视插件"}
            )
            assert both.status_code == 200
            body = both.json()
            assert body["enabled"] is False and body["name"] == "影视插件"

    async def test_existing_unnamed_apps_backfilled_on_startup(self, tmp_path):
        """0.1.5 之前添加的应用（名称为空）在启动后自动串行回填；手动命名的不动。"""

        def seed(db, _session):
            db.add_app("1000002")
            db.add_app("2000003")
            db.add_app("3000004")
            db.set_app_name("3000004", "手动命名")

        def setup(automation):
            automation.app_names["1000002"] = "影视插件"
            automation.app_names["2000003"] = "消息助手"

        async with make_api(
            tmp_path, session_cookie="sid-1", seed=seed, setup_automation=setup
        ) as env:
            await env.app.state.app_names.wait_idle()
            listed = {a["app_id"]: a for a in (await env.client.get("/api/apps")).json()}
            assert listed["1000002"]["name"] == "影视插件"
            assert listed["1000002"]["name_status"] == "ok"
            assert listed["1000002"]["name_message"] == ""
            assert listed["2000003"]["name"] == "消息助手"
            assert listed["3000004"]["name"] == "手动命名"
            assert listed["3000004"]["name_status"] == "manual"
            # 手动命名的应用不会进入自动获取；两个空名称应用在同一批里串行获取
            assert env.automation.fetch_app_names_calls == [["1000002", "2000003"]]
            assert "3000004" not in env.automation.fetch_app_name_calls
            events = [e["message"] for e in env.db.list_events(limit=50)]
            assert "已自动获取应用 1000002 的名称：影视插件" in events
            assert "已自动获取应用 2000003 的名称：消息助手" in events

    async def test_startup_backfill_records_failure_reason_without_spam(self, tmp_path):
        """启动回填失败时把中文原因写到应用上，并只记一条汇总事件；再次失败不重复记录。"""

        def seed(db, _session):
            db.add_app("1000002")
            db.add_app("2000003")

        def setup(automation):
            automation.app_name_statuses = {
                "1000002": "not_logged_in",
                "2000003": "not_logged_in",
            }
            automation.app_name_reasons = {
                "1000002": "登录已失效，请先扫码登录后再获取",
                "2000003": "登录已失效，请先扫码登录后再获取",
            }

        async with make_api(
            tmp_path, session_cookie="sid-1", seed=seed, setup_automation=setup
        ) as env:
            await env.app.state.app_names.wait_idle()
            listed = {a["app_id"]: a for a in (await env.client.get("/api/apps")).json()}
            assert listed["1000002"]["name"] == ""
            assert listed["1000002"]["name_status"] == "failed"
            assert "登录已失效" in listed["1000002"]["name_message"]
            assert listed["2000003"]["name_status"] == "failed"
            failure_events = [
                e for e in env.db.list_events(limit=50) if "获取" in e["message"] and "名称失败" in e["message"]
            ]
            assert len(failure_events) == 1
            assert "2 个应用的名称失败" in failure_events[0]["message"]
            assert "登录已失效" in failure_events[0]["message"]

            # 手动再次获取、原因不变：不重复记事件
            res = await env.client.post("/api/apps/fetch-names")
            assert res.status_code == 200 and res.json()["count"] == 2
            await env.app.state.app_names.wait_idle()
            failure_events = [
                e for e in env.db.list_events(limit=50) if "获取" in e["message"] and "名称失败" in e["message"]
            ]
            assert len(failure_events) == 1

    async def test_manual_fetch_name_endpoint_and_reason_in_api(self, tmp_path):
        async with make_api(tmp_path) as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            await env.app.state.app_names.wait_idle()
            listed = (await env.client.get("/api/apps")).json()
            assert listed[0]["name"] == ""
            assert listed[0]["name_status"] == "failed"
            assert "未找到应用名称" in listed[0]["name_message"]

            env.automation.app_names["1000002"] = "影视插件"
            res = await env.client.post("/api/apps/1000002/fetch-name")
            assert res.status_code == 200
            assert res.json()["queued"] is True
            assert "已开始获取" in res.json()["message"]
            await env.app.state.app_names.wait_idle()
            listed = (await env.client.get("/api/apps")).json()
            assert listed[0]["name"] == "影视插件"
            assert listed[0]["name_status"] == "ok"
            assert listed[0]["name_message"] == ""
            assert listed[0]["name_checked_at"] is not None
            assert any(
                "已自动获取应用 1000002 的名称：影视插件" in e["message"]
                for e in env.db.list_events(limit=50)
            )

            # 不存在的应用返回 404
            missing = await env.client.post("/api/apps/9999999/fetch-name")
            assert missing.status_code == 404

    async def test_manual_name_is_never_overwritten_by_auto_fetch(self, tmp_path):
        async with make_api(tmp_path) as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            await env.app.state.app_names.wait_idle()
            res = await env.client.patch("/api/apps/1000002", json={"name": "我的应用"})
            assert res.status_code == 200
            assert res.json()["name_status"] == "manual"

            # 手动命名的应用：单个重新获取被拒绝；批量获取也不会包含它
            env.automation.app_names["1000002"] = "自动名字"
            rejected = await env.client.post("/api/apps/1000002/fetch-name")
            assert rejected.status_code == 400
            assert "手动命名" in rejected.json()["detail"]
            batch = await env.client.post("/api/apps/fetch-names")
            assert batch.status_code == 200 and batch.json()["count"] == 0
            assert "无需获取" in batch.json()["message"]
            await env.app.state.app_names.wait_idle()
            listed = (await env.client.get("/api/apps")).json()
            assert listed[0]["name"] == "我的应用"
            assert listed[0]["name_status"] == "manual"

            # 清空名称后（回到未命名）可以重新自动获取
            cleared = await env.client.patch("/api/apps/1000002", json={"name": ""})
            assert cleared.status_code == 200 and cleared.json()["name_status"] == ""
            batch = await env.client.post("/api/apps/fetch-names")
            assert batch.status_code == 200 and batch.json()["queued"] == ["1000002"]
            await env.app.state.app_names.wait_idle()
            listed = (await env.client.get("/api/apps")).json()
            assert listed[0]["name"] == "自动名字"

    async def test_fetch_all_names_only_queues_unnamed_apps(self, tmp_path):
        async with make_api(tmp_path) as env:
            await env.client.post("/api/apps/batch", json={"input": "1000002, 2000003"})
            await env.app.state.app_names.wait_idle()
            await env.client.patch("/api/apps/2000003", json={"name": "手动"})
            env.automation.app_names["1000002"] = "影视插件"
            res = await env.client.post("/api/apps/fetch-names")
            assert res.status_code == 200
            data = res.json()
            assert data["queued"] == ["1000002"] and data["count"] == 1
            await env.app.state.app_names.wait_idle()
            listed = {a["app_id"]: a for a in (await env.client.get("/api/apps")).json()}
            assert listed["1000002"]["name"] == "影视插件"
            assert listed["2000003"]["name"] == "手动"
            again = await env.client.post("/api/apps/fetch-names")
            assert again.json()["count"] == 0
            assert "无需获取" in again.json()["message"]

    async def test_name_fetches_are_serialized(self, tmp_path):
        async with make_api(tmp_path, session_cookie="sid-1") as env:
            env.automation.fetch_app_names_delay = 0.05
            r1 = await env.client.post("/api/apps", json={"input": "1000002"})
            r2 = await env.client.post("/api/apps", json={"input": "2000003"})
            assert r1.status_code == 201 and r2.status_code == 201
            await env.app.state.app_names.wait_idle()
            assert env.automation.max_concurrent_fetches == 1
            assert env.automation.fetch_app_name_calls

    async def test_login_success_backfills_unnamed_apps(self, tmp_path):
        async with make_api(tmp_path, session_cookie="sid-1") as env:
            # 模拟已有应用（未命名）在登录成功后被回填
            env.db.add_app("1000002")
            env.automation.app_names["1000002"] = "影视插件"
            queued = env.app.state.app_names.schedule(None, source="login")
            assert queued == ["1000002"]
            await env.app.state.app_names.wait_idle()
            listed = (await env.client.get("/api/apps")).json()
            assert listed[0]["name"] == "影视插件"
            # 已有名称的应用不会被 login/startup 自动回填再次处理
            assert env.app.state.app_names.schedule(None, source="login") == []
            assert env.app.state.app_names.schedule(None, source="startup") == []


class TestIpApi:
    async def test_check_success_records_state_and_event(self, tmp_path):
        async with make_api(tmp_path) as env:
            res = await env.client.post("/api/ip/check")
            assert res.status_code == 200
            data = res.json()
            assert data["ok"] is True
            assert data["changed"] is True
            assert data["ip_text"] == "203.0.113.5"
            assert data["ips"] == ["203.0.113.5"]
            assert data["source"] == "https://myip.ipip.net"
            assert data["agreement"] == 2

            status = (await env.client.get("/api/status")).json()
            assert status["ip"]["current"] == "203.0.113.5"
            assert status["ip"]["check_ok"] is True
            assert status["ip"]["check_error"] is None
            assert status["ip"]["source"] == "https://myip.ipip.net"
            assert status["ip"]["agreement"] == 2
            assert status["ip"]["last_check_at"] is not None
            events = env.db.list_events(limit=20)
            ip_events = [e for e in events if e["category"] == "ip"]
            assert len(ip_events) == 1
            assert "203.0.113.5" in ip_events[0]["message"]
            # 仅检测不触发更新
            assert env.automation.update_calls == []

    async def test_check_unchanged_ip_adds_no_event(self, tmp_path):
        async with make_api(tmp_path) as env:
            await env.client.post("/api/ip/check")
            again = (await env.client.post("/api/ip/check")).json()
            assert again["ok"] is True
            assert again["changed"] is False
            ip_events = [e for e in env.db.list_events(limit=20) if e["category"] == "ip"]
            assert len(ip_events) == 1

    async def test_check_failure_keeps_previous_ip(self, tmp_path):
        async with make_api(tmp_path) as env:
            await env.client.post("/api/ip/check")
            env.detector.result = failed_detection()
            data = (await env.client.post("/api/ip/check")).json()
            assert data["ok"] is False
            assert "检测失败" in data["message"]
            assert data["changed"] is False

            status = (await env.client.get("/api/status")).json()
            assert status["ip"]["current"] == "203.0.113.5"
            assert status["ip"]["check_ok"] is False
            assert status["ip"]["check_error"]
            warn_events = [e for e in env.db.list_events(limit=20) if e["level"] == "warning"]
            assert len(warn_events) == 1

    async def test_update_without_apps(self, tmp_path):
        async with make_api(tmp_path) as env:
            data = (await env.client.post("/api/ip/update")).json()
            assert data["ok"] is False
            assert "没有已启用的应用" in data["message"]
            assert data["results"] == []

    async def test_update_all_enabled_apps(self, tmp_path):
        async with make_api(tmp_path, session_cookie="sid123") as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            await env.client.post("/api/apps", json={"input": "2000003"})
            await env.client.post("/api/apps", json={"input": "3000004"})
            await env.client.patch("/api/apps/3000004", json={"enabled": False})

            data = (await env.client.post("/api/ip/update")).json()
            assert data["ok"] is True
            assert data["session_expired"] is False
            assert [r["app_id"] for r in data["results"]] == ["1000002", "2000003"]
            assert all(r["ok"] for r in data["results"])
            assert env.automation.update_calls == [
                ("1000002", ["203.0.113.5"]),
                ("2000003", ["203.0.113.5"]),
            ]

            apps = {a["app_id"]: a for a in (await env.client.get("/api/apps")).json()}
            assert apps["1000002"]["last_status"] == "success"
            assert apps["2000003"]["last_status"] == "success"
            assert apps["3000004"]["last_status"] == "never"
            assert "203.0.113.5" in apps["1000002"]["last_message"]

            status = (await env.client.get("/api/status")).json()
            assert status["ip"]["last_synced_ip"] == "203.0.113.5"
            assert status["ip"]["last_update_ok"] is True
            assert status["ip"]["last_update_at"] is not None
            assert status["apps_summary"] == {"total": 3, "enabled": 2, "ok": 2, "failed": 0}
            update_events = [e for e in env.db.list_events(limit=20) if e["category"] == "update"]
            assert len(update_events) == 2
            assert all(e["level"] == "success" for e in update_events)

    async def test_update_partial_failure(self, tmp_path):
        async with make_api(tmp_path, session_cookie="sid123") as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            await env.client.post("/api/apps", json={"input": "2000003"})
            env.automation.results["2000003"] = UpdateResult(False, "保存后弹窗未关闭")

            data = (await env.client.post("/api/ip/update")).json()
            assert data["ok"] is False
            assert data["session_expired"] is False
            assert [r["ok"] for r in data["results"]] == [True, False]
            assert "2000003" in data["message"]

            apps = {a["app_id"]: a for a in (await env.client.get("/api/apps")).json()}
            assert apps["1000002"]["last_status"] == "success"
            assert apps["2000003"]["last_status"] == "failed"
            assert apps["2000003"]["last_message"] == "保存后弹窗未关闭"

            status = (await env.client.get("/api/status")).json()
            assert status["ip"]["last_update_ok"] is False
            assert status["ip"]["last_synced_ip"] is None
            assert status["apps_summary"] == {"total": 2, "enabled": 2, "ok": 1, "failed": 1}
            error_events = [
                e for e in env.db.list_events(limit=20) if e["category"] == "update" and e["level"] == "error"
            ]
            assert len(error_events) == 1

    async def test_update_aborts_when_session_expired_midway(self, tmp_path):
        async with make_api(tmp_path, session_cookie="sid123") as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            await env.client.post("/api/apps", json={"input": "2000003"})
            from wechatip.wecom import SessionExpiredError

            env.automation.results["1000002"] = SessionExpiredError("登录已失效，请重新扫码登录")

            data = (await env.client.post("/api/ip/update")).json()
            assert data["ok"] is False
            assert data["session_expired"] is True
            assert "登录已失效" in data["message"]
            assert len(data["results"]) == 1
            assert data["results"][0]["ok"] is False
            assert env.automation.update_calls == [("1000002", ["203.0.113.5"])]

            status = (await env.client.get("/api/status")).json()
            assert status["session"]["status"] == "expired"
            assert status["ip"]["last_update_ok"] is False
            apps = {a["app_id"]: a for a in (await env.client.get("/api/apps")).json()}
            assert apps["1000002"]["last_status"] == "failed"
            assert apps["2000003"]["last_status"] == "never"

    async def test_update_without_login(self, tmp_path):
        async with make_api(tmp_path) as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            data = (await env.client.post("/api/ip/update")).json()
            assert data["ok"] is False
            assert "登录" in data["message"]
            assert env.automation.update_calls == []

    async def test_unexpected_exception_becomes_failed_result(self, tmp_path):
        async with make_api(tmp_path, session_cookie="sid123") as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            env.automation.results["1000002"] = RuntimeError("浏览器崩溃了")

            data = (await env.client.post("/api/ip/update")).json()
            assert data["ok"] is False
            assert data["results"][0]["ok"] is False
            assert "浏览器崩溃了" in data["results"][0]["message"]

    async def test_busy_returns_409(self, tmp_path):
        async with make_api(tmp_path) as env:
            scheduler = env.app.state.scheduler
            await scheduler._run_lock.acquire()  # noqa: SLF001 - 模拟任务进行中
            try:
                res = await env.client.post("/api/ip/check")
                assert res.status_code == 409
                assert "任务" in res.json()["detail"]
                res2 = await env.client.post("/api/ip/update")
                assert res2.status_code == 409
            finally:
                scheduler._run_lock.release()  # noqa: SLF001

    async def test_events_endpoint_filters_and_limits(self, tmp_path):
        async with make_api(tmp_path) as env:
            base = time.time() + 10  # 晚于登录事件，保证排序只受这三条影响
            env.db.add_event("info", "ip", "info-1", ts=base)
            env.db.add_event("error", "update", "error-1", ts=base + 1)
            env.db.add_event("warning", "ip", "warn-1", ts=base + 2)

            all_events = (await env.client.get("/api/events?limit=2")).json()
            assert [e["message"] for e in all_events] == ["warn-1", "error-1"]

            errors = (await env.client.get("/api/events?level=error")).json()
            assert [e["message"] for e in errors] == ["error-1"]

            bad_level = (await env.client.get("/api/events?level=hacker")).json()
            messages = {e["message"] for e in bad_level}
            assert {"info-1", "error-1", "warn-1"} <= messages  # 忽略未知 level，返回全部


class TestLoginApi:
    async def test_login_proxy_flow(self, tmp_path):
        async with make_api(tmp_path) as env:
            started = (await env.client.post("/api/login/start")).json()
            assert started["state"] == "qr_pending"
            assert started["qr_image"].startswith("data:image/png;base64,")

            refreshed = (await env.client.post("/api/login/refresh")).json()
            assert refreshed["state"] == "qr_pending"
            assert env.login.calls.count("start") == 2

            cancelled = (await env.client.post("/api/login/cancel")).json()
            assert cancelled["state"] == "idle"

            # 未处于等待验证码状态时提交验证码 → 400
            bad = await env.client.post("/api/login/captcha", json={"code": "123456"})
            assert bad.status_code == 400
            assert "验证码" in bad.json()["detail"]

            env.login.set_need_captcha()
            invalid = await env.client.post("/api/login/captcha", json={"code": "12ab"})
            assert invalid.status_code == 400

            wrong = (await env.client.post("/api/login/captcha", json={"code": "000000"})).json()
            assert wrong["state"] == "need_captcha"
            assert "未通过" in wrong["message"]

            ok = (await env.client.post("/api/login/captcha", json={"code": "123456"})).json()
            assert ok["state"] == "success"

            status = (await env.client.get("/api/status")).json()
            assert status["login"]["state"] == "success"

    async def test_logout_clears_session_and_records_event(self, tmp_path):
        async with make_api(tmp_path, session_cookie="sid123") as env:
            await env.client.post("/api/login/start")
            res = await env.client.post("/api/logout")
            assert res.status_code == 200
            assert res.json()["ok"] is True
            assert env.session.load() is None
            assert env.automation.clear_session_calls == 1
            status = (await env.client.get("/api/status")).json()
            assert status["session"]["status"] == "none"
            assert status["login"]["state"] == "idle"
            assert any("已退出登录" in e["message"] for e in env.db.list_events(limit=20))


class TestSettingsApi:
    async def test_get_and_patch_settings(self, tmp_path):
        async with make_api(tmp_path) as env:
            current = (await env.client.get("/api/settings")).json()
            assert current["ip_check_interval"] == 180
            assert current["trusted_ip_limit"] == 3

            res = await env.client.patch(
                "/api/settings",
                json={"ip_check_interval": 600, "keepalive_interval": 120, "auto_update": False},
            )
            assert res.status_code == 200
            updated = res.json()
            assert updated["ip_check_interval"] == 600
            assert updated["keepalive_interval"] == 120
            assert updated["auto_update"] is False
            assert updated["trusted_ip_limit"] == 3

            status = (await env.client.get("/api/status")).json()
            assert status["settings"]["ip_check_interval"] == 600
            assert status["settings"]["auto_update"] is False
            assert env.db.get_kv("settings") == {
                "ip_check_interval": 600,
                "keepalive_interval": 120,
                "auto_update": False,
            }
            assert any("设置" in e["message"] for e in env.db.list_events(limit=10))

    @pytest.mark.parametrize(
        "payload",
        [
            {"ip_check_interval": 5},
            {"ip_check_interval": 99999},
            {"keepalive_interval": 5},
            {"keepalive_interval": 99999},
        ],
    )
    async def test_patch_settings_out_of_range_is_400(self, tmp_path, payload):
        async with make_api(tmp_path) as env:
            res = await env.client.patch("/api/settings", json=payload)
            assert res.status_code == 400
            assert isinstance(res.json()["detail"], str)
            assert env.db.get_kv("settings") is None

    async def test_trusted_limit_from_env(self, tmp_path):
        async with make_api(tmp_path, trusted_ip_limit=10) as env:
            current = (await env.client.get("/api/settings")).json()
            assert current["trusted_ip_limit"] == 10

    async def test_patch_empty_object_keeps_values(self, tmp_path):
        async with make_api(tmp_path) as env:
            res = await env.client.patch("/api/settings", json={})
            assert res.status_code == 200
            assert res.json()["ip_check_interval"] == 180
