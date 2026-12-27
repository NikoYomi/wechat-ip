"""事件日志清理：存储、自动清理设置、API、鉴权与定时任务。"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest

from fakes import FakeAutomation, FakeDetector
from test_api import make_api
from wechatip.config import Settings
from wechatip.db import Database
from wechatip.event_cleanup import (
    EventCleanupSettings,
    load_event_cleanup_settings,
    validate_cleanup_scope,
    validate_event_cleanup_patch,
)
from wechatip.scheduler import Scheduler
from wechatip.session import SessionStore

pytestmark = pytest.mark.asyncio

DEFAULTS = {"enabled": False, "interval_days": 7, "scope": "done"}


def seed_events(db: Database) -> None:
    db.add_event("info", "system", "信息事件", ts=100)
    db.add_event("success", "login", "成功事件", ts=101)
    db.add_event("warning", "ip", "警告事件", ts=102)
    db.add_event("error", "update", "错误事件", ts=103)


def make_cleanup_scheduler(tmp_path, **kwargs) -> SimpleNamespace:
    settings = Settings(data_dir=tmp_path / "data", scheduler_enabled=False)
    db = Database(settings.db_path)
    session = SessionStore(settings.session_path)
    session.save({"cookies": [{"name": "sid", "value": "fake"}], "origins": []})
    automation = FakeAutomation(session, db)
    scheduler = Scheduler(db, FakeDetector(None), automation, settings, **kwargs)
    return SimpleNamespace(db=db, session=session, scheduler=scheduler, settings=settings)


class TestEventCleanupStorage:
    async def test_count_and_delete_done_keeps_warnings(self, tmp_path):
        db = Database(tmp_path / "t.db")
        try:
            seed_events(db)
            assert db.count_events("all") == 4
            assert db.count_events("done") == 2
            assert db.delete_events("done") == 2
            remaining = db.list_events(limit=10)
            assert [e["level"] for e in remaining] == ["error", "warning"]
            assert db.count_events("all") == 2
            assert db.count_events("done") == 0
            assert db.delete_events("all") == 2
            assert db.count_events("all") == 0
        finally:
            db.close()

    @pytest.mark.parametrize("bad", ["", "info", "success", "ALL", "warning", None])
    async def test_invalid_scope_rejected(self, tmp_path, bad):
        db = Database(tmp_path / "t.db")
        try:
            with pytest.raises(ValueError):
                db.count_events(bad)
            with pytest.raises(ValueError):
                db.delete_events(bad)
        finally:
            db.close()


class TestEventCleanupSettings:
    async def test_defaults(self):
        assert EventCleanupSettings().to_dict() == DEFAULTS
        assert validate_cleanup_scope("all") == "all"
        assert validate_cleanup_scope("done") == "done"
        for bad in ("", "info", None, "ALL"):
            with pytest.raises(ValueError):
                validate_cleanup_scope(bad)

    async def test_load_corrupted_falls_back_to_defaults(self, tmp_path):
        db = Database(tmp_path / "t.db")
        try:
            assert load_event_cleanup_settings(db).to_dict() == DEFAULTS
            db.set_kv("event_cleanup", {"enabled": "yes", "interval_days": 0, "scope": "bogus"})
            assert load_event_cleanup_settings(db).to_dict() == DEFAULTS
            db.set_kv("event_cleanup", ["not", "a", "dict"])
            assert load_event_cleanup_settings(db).to_dict() == DEFAULTS
            db.set_kv("event_cleanup", {"enabled": True, "interval_days": 30, "scope": "all"})
            assert load_event_cleanup_settings(db).to_dict() == {
                "enabled": True,
                "interval_days": 30,
                "scope": "all",
            }
        finally:
            db.close()

    @pytest.mark.parametrize(
        "patch",
        [
            {"enabled": "yes"},
            {"enabled": 1},
            {"interval_days": 0},
            {"interval_days": 366},
            {"interval_days": True},
            {"interval_days": 1.5},
            {"interval_days": "7"},
            {"scope": "warning"},
            {"scope": ""},
            {"bogus": 1},
        ],
    )
    async def test_validate_rejects_invalid(self, patch):
        with pytest.raises(ValueError):
            validate_event_cleanup_patch(EventCleanupSettings(), patch)

    async def test_validate_accepts_valid(self):
        updated = validate_event_cleanup_patch(
            EventCleanupSettings(), {"enabled": True, "interval_days": 1, "scope": "all"}
        )
        assert updated.to_dict() == {"enabled": True, "interval_days": 1, "scope": "all"}
        # 只传部分字段时其余保持不变
        updated2 = validate_event_cleanup_patch(updated, {"scope": "done"})
        assert updated2.to_dict() == {"enabled": True, "interval_days": 1, "scope": "done"}


class TestEventCleanupApi:
    async def test_defaults_and_patch_persist_across_restart(self, tmp_path):
        async with make_api(tmp_path) as env:
            env.db.delete_events("all")  # 忽略测试环境自动登录写入的事件
            res = await env.client.get("/api/events/cleanup")
            assert res.status_code == 200
            data = res.json()
            assert data["settings"] == DEFAULTS
            assert data["counts"] == {"all": 0, "done": 0}
            assert data["next_cleanup_at"] is None

            patched = await env.client.patch(
                "/api/events/cleanup",
                json={"enabled": True, "interval_days": 3, "scope": "all"},
            )
            assert patched.status_code == 200
            assert patched.json()["settings"] == {
                "enabled": True,
                "interval_days": 3,
                "scope": "all",
            }
            assert env.db.get_kv("event_cleanup") == {
                "enabled": True,
                "interval_days": 3,
                "scope": "all",
            }
            messages = [e["message"] for e in env.db.list_events(limit=10)]
            assert any("自动清理日志设置已更新" in m for m in messages)

        # 重启（同一数据目录重新创建应用）后设置仍保持
        async with make_api(tmp_path) as env2:
            data = (await env2.client.get("/api/events/cleanup")).json()
            assert data["settings"] == {"enabled": True, "interval_days": 3, "scope": "all"}

    @pytest.mark.parametrize(
        "body",
        [
            {"interval_days": 0},
            {"interval_days": 366},
            {"interval_days": -1},
            {"scope": "warning"},
            {"scope": "ALL"},
            {"enabled": "yes"},
            {},
            {"unknown": 1},
        ],
    )
    async def test_patch_validation(self, tmp_path, body):
        async with make_api(tmp_path) as env:
            res = await env.client.patch("/api/events/cleanup", json=body)
            assert res.status_code in (400, 422), body
            if res.status_code == 400:
                assert isinstance(res.json()["detail"], str)
            current = (await env.client.get("/api/events/cleanup")).json()
            assert current["settings"] == DEFAULTS

    async def test_manual_cleanup_done_and_all(self, tmp_path):
        async with make_api(tmp_path) as env:
            env.db.delete_events("all")
            seed_events(env.db)
            info = (await env.client.get("/api/events/cleanup")).json()
            assert info["counts"] == {"all": 4, "done": 2}

            res = await env.client.post("/api/events/cleanup", json={"scope": "done"})
            assert res.status_code == 200
            data = res.json()
            assert data["ok"] is True
            assert data["deleted"] == 2
            assert data["scope"] == "done"
            assert "已清理 2 条日志" in data["message"]
            assert "已完成" in data["message"]
            remaining = env.db.list_events(limit=10)
            assert [e["level"] for e in remaining] == ["info", "error", "warning"]
            assert any("已清理 2 条日志（范围：已完成）" in e["message"] for e in remaining)
            assert data["counts"] == {"all": 3, "done": 1}

            # 再清理全部：把剩余（含刚才那条清理事件）全部清掉，并记一条新的清理事件
            res2 = await env.client.post("/api/events/cleanup", json={"scope": "all"})
            assert res2.status_code == 200
            data2 = res2.json()
            assert data2["deleted"] == 3
            remaining2 = env.db.list_events(limit=10)
            assert len(remaining2) == 1
            assert "已清理 3 条日志（范围：全部）" in remaining2[0]["message"]
            assert data2["counts"] == {"all": 1, "done": 1}

    @pytest.mark.parametrize("body", [{"scope": "info"}, {"scope": "ALL"}, {"scope": ""}, {}])
    async def test_manual_cleanup_rejects_invalid_scope(self, tmp_path, body):
        async with make_api(tmp_path) as env:
            env.db.delete_events("all")
            seed_events(env.db)
            res = await env.client.post("/api/events/cleanup", json=body)
            assert res.status_code in (400, 422), body
            assert env.db.count_events("all") == 4

    async def test_cleanup_endpoints_require_login(self, tmp_path):
        async with make_api(tmp_path) as env:
            env.db.delete_events("all")
            seed_events(env.db)
            transport = httpx.ASGITransport(app=env.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as anon:
                for method, path, body in (
                    ("GET", "/api/events/cleanup", None),
                    ("POST", "/api/events/cleanup", {"scope": "all"}),
                    ("PATCH", "/api/events/cleanup", {"enabled": True}),
                ):
                    res = await anon.request(method, path, json=body)
                    assert res.status_code == 401, (method, path)
                    assert res.headers.get("www-authenticate") == "Cookie"
            assert env.db.count_events("all") == 4


class TestEventCleanupScheduler:
    async def test_apply_settings_and_run_auto_cleanup(self, tmp_path):
        env = make_cleanup_scheduler(tmp_path)
        try:
            applied = env.scheduler.apply_event_cleanup_settings(
                {"enabled": True, "interval_days": 5, "scope": "done"}
            )
            assert applied == {"enabled": True, "interval_days": 5, "scope": "done"}
            env.db.delete_events("all")
            seed_events(env.db)
            result = env.scheduler.run_event_cleanup(auto=True)
            assert result["deleted"] == 2
            assert result["message"] == "已自动清理 2 条日志（范围：已完成）"
            messages = [e["message"] for e in env.db.list_events(limit=20)]
            assert "已自动清理 2 条日志（范围：已完成）" in messages
            assert {e["level"] for e in env.db.list_events(limit=20)} == {
                "info",
                "warning",
                "error",
            }
        finally:
            env.db.close()

    async def test_invalid_patch_does_not_persist(self, tmp_path):
        env = make_cleanup_scheduler(tmp_path)
        try:
            with pytest.raises(ValueError):
                env.scheduler.apply_event_cleanup_settings({"interval_days": 0})
            with pytest.raises(ValueError):
                env.scheduler.apply_event_cleanup_settings({"scope": "bogus"})
            assert env.db.get_kv("event_cleanup") is None
            assert env.scheduler.event_cleanup.to_dict() == DEFAULTS
        finally:
            env.db.close()

    async def test_settings_survive_restart(self, tmp_path):
        env = make_cleanup_scheduler(tmp_path)
        try:
            env.scheduler.apply_event_cleanup_settings(
                {"enabled": True, "interval_days": 14, "scope": "all"}
            )
        finally:
            env.db.close()
        env2 = make_cleanup_scheduler(tmp_path)
        try:
            assert env2.scheduler.event_cleanup.to_dict() == {
                "enabled": True,
                "interval_days": 14,
                "scope": "all",
            }
        finally:
            env2.db.close()

    async def test_loop_runs_auto_cleanup_and_stops_when_disabled(self, tmp_path):
        env = make_cleanup_scheduler(tmp_path, cleanup_interval_seconds=0.1)
        seed_events(env.db)
        env.scheduler.apply_event_cleanup_settings(
            {"enabled": True, "interval_days": 1, "scope": "done"}
        )
        env.scheduler.start()
        try:
            deadline = time.monotonic() + 5
            while env.scheduler.next_event_cleanup_at is None and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            assert env.scheduler.next_event_cleanup_at is not None
            while time.monotonic() < deadline:
                messages = [e["message"] for e in env.db.list_events(limit=50)]
                if any(m.startswith("已自动清理") for m in messages):
                    break
                await asyncio.sleep(0.05)
            messages = [e["message"] for e in env.db.list_events(limit=50)]
            assert any(m.startswith("已自动清理") for m in messages), messages
            # 「已完成」清理保留警告/错误
            levels = {e["level"] for e in env.db.list_events(limit=50)}
            assert "warning" in levels and "error" in levels
            assert env.scheduler.next_event_cleanup_at is not None

            env.scheduler.apply_event_cleanup_settings({"enabled": False})
            deadline = time.monotonic() + 3
            while env.scheduler.next_event_cleanup_at is not None and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            assert env.scheduler.next_event_cleanup_at is None
        finally:
            await env.scheduler.stop()
        assert env.scheduler.next_event_cleanup_at is None

    async def test_loop_disabled_does_not_clean(self, tmp_path):
        env = make_cleanup_scheduler(tmp_path, cleanup_interval_seconds=0.05)
        seed_events(env.db)
        env.scheduler.start()
        try:
            await asyncio.sleep(0.25)
            assert env.scheduler.next_event_cleanup_at is None
            messages = [e["message"] for e in env.db.list_events(limit=50)]
            assert not any("已自动清理" in m for m in messages), messages
            # 警告/错误与初始的 info/success 事件都还在（IP 检测循环可能额外追加事件）
            assert env.db.count_events("all") >= 4
        finally:
            await env.scheduler.stop()
