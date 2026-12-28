"""配置、SQLite 存储、会话文件存储测试。"""

import json
import os
import stat
import time

import pytest

from wechatip.config import Settings
from wechatip.db import Database, DuplicateAppError
from wechatip.session import SessionStore


class TestSettings:
    def test_defaults(self, tmp_path):
        settings = Settings.from_env({})
        assert settings.port == 8723
        assert settings.ip_check_interval == 180
        assert settings.keepalive_interval == 300
        assert settings.trusted_ip_limit == 3
        assert settings.auto_update is True
        assert settings.headless is True
        assert settings.trusted_ip_separator == ";"
        assert settings.login_qr_ttl == 115
        assert settings.wecom_origin == "https://work.weixin.qq.com"
        assert len(settings.ip_sources) >= 4
        assert settings.db_path.name == "wechatip.db"
        assert settings.session_path.name == "session.json"
        assert settings.session_path.parent == settings.data_dir

    def test_env_overrides(self, tmp_path):
        settings = Settings.from_env(
            {
                "WECHATIP_DATA_DIR": str(tmp_path / "d"),
                "WECHATIP_PORT": "9999",
                "WECHATIP_IP_CHECK_INTERVAL": "600",
                "WECHATIP_KEEPALIVE_INTERVAL": "120",
                "WECHATIP_TRUSTED_IP_LIMIT": "10",
                "WECHATIP_AUTO_UPDATE": "0",
                "WECHATIP_HEADLESS": "false",
                "WECHATIP_TRUSTED_IP_SEPARATOR": "\\n",
                "WECHATIP_IP_SOURCES": "https://a.example/ip, https://b.example/ip ,",
                "WECHATIP_WECOM_ORIGIN": "http://127.0.0.1:9000",
                "WECHATIP_LOGIN_QR_TTL": "90",
            }
        )
        assert settings.data_dir == tmp_path / "d"
        assert settings.port == 9999
        assert settings.ip_check_interval == 600
        assert settings.keepalive_interval == 120
        assert settings.trusted_ip_limit == 10
        assert settings.auto_update is False
        assert settings.headless is False
        assert settings.trusted_ip_separator == "\n"
        assert settings.ip_sources == ["https://a.example/ip", "https://b.example/ip"]
        assert settings.wecom_origin == "http://127.0.0.1:9000"
        assert settings.login_qr_ttl == 90

    def test_invalid_numbers_raise(self):
        with pytest.raises(ValueError):
            Settings.from_env({"WECHATIP_IP_CHECK_INTERVAL": "abc"})
        with pytest.raises(ValueError):
            Settings.from_env({"WECHATIP_TRUSTED_IP_LIMIT": "0"})

    def test_boolean_spellings(self):
        for raw, expected in [("1", True), ("true", True), ("yes", True), ("0", False), ("false", False), ("no", False)]:
            assert Settings.from_env({"WECHATIP_AUTO_UPDATE": raw}).auto_update is expected

    def test_notify_env_defaults(self):
        settings = Settings.from_env({})
        assert settings.wecom_api_origin == "https://qyapi.weixin.qq.com"
        assert settings.notify_enabled is False
        assert settings.notify_corpid == ""
        assert settings.notify_agent_id == 0
        assert settings.notify_secret == ""
        assert settings.notify_touser == "@all"
        assert settings.notify_base_url == ""
        assert settings.notify_max_qr_pushes == 5
        assert settings.notify_min_interval == 30

    def test_notify_env_overrides(self):
        settings = Settings.from_env(
            {
                "WECHATIP_WECOM_API_ORIGIN": "http://127.0.0.1:8898/",
                "WECHATIP_NOTIFY_ENABLED": "1",
                "WECHATIP_NOTIFY_CORPID": "ww1234567890",
                "WECHATIP_NOTIFY_AGENT_ID": "1000002",
                "WECHATIP_NOTIFY_SECRET": "fake-secret-value",
                "WECHATIP_NOTIFY_TOUSER": "zhangsan|lisi",
                "WECHATIP_NOTIFY_BASE_URL": "http://192.0.2.10:8723/",
                "WECHATIP_NOTIFY_MAX_PUSHES": "3",
                "WECHATIP_NOTIFY_MIN_INTERVAL": "15",
            }
        )
        assert settings.wecom_api_origin == "http://127.0.0.1:8898"
        assert settings.notify_enabled is True
        assert settings.notify_corpid == "ww1234567890"
        assert settings.notify_agent_id == 1000002
        assert settings.notify_secret == "fake-secret-value"
        assert settings.notify_touser == "zhangsan|lisi"
        assert settings.notify_base_url == "http://192.0.2.10:8723"
        assert settings.notify_max_qr_pushes == 3
        assert settings.notify_min_interval == 15

    def test_notify_env_invalid_values_raise(self):
        with pytest.raises(ValueError):
            Settings.from_env({"WECHATIP_NOTIFY_MAX_PUSHES": "0"})
        with pytest.raises(ValueError):
            Settings.from_env({"WECHATIP_NOTIFY_MAX_PUSHES": "100"})
        with pytest.raises(ValueError):
            Settings.from_env({"WECHATIP_NOTIFY_MIN_INTERVAL": "-1"})
        with pytest.raises(ValueError):
            Settings.from_env({"WECHATIP_NOTIFY_AGENT_ID": "-5"})

    def test_page_and_action_timeout_defaults(self):
        settings = Settings.from_env({})
        assert settings.page_timeout == 45.0
        assert settings.action_timeout == 15.0
        assert settings.confirm_timeout == 20.0

    def test_auth_env_defaults(self):
        settings = Settings.from_env({})
        assert settings.username == "admin"
        assert settings.initial_password == "admin123456"
        assert settings.session_ttl == 7 * 24 * 3600
        assert settings.auth_max_fails == 5
        assert settings.auth_lock_seconds == 300
        assert settings.pbkdf2_iterations == 300_000

    def test_auth_env_overrides(self):
        settings = Settings.from_env(
            {
                "WECHATIP_USERNAME": "  boss  ",
                "WECHATIP_PASSWORD": "InitPass#2024",
                "WECHATIP_SESSION_TTL": "3600",
                "WECHATIP_AUTH_MAX_FAILS": "8",
                "WECHATIP_AUTH_LOCK_SECONDS": "120",
                "WECHATIP_PBKDF2_ITERATIONS": "150000",
            }
        )
        assert settings.username == "boss"
        assert settings.initial_password == "InitPass#2024"
        assert settings.session_ttl == 3600
        assert settings.auth_max_fails == 8
        assert settings.auth_lock_seconds == 120
        assert settings.pbkdf2_iterations == 150000
        # 空 WECHATIP_PASSWORD 回退默认初始密码
        assert Settings.from_env({"WECHATIP_PASSWORD": ""}).initial_password == "admin123456"

    def test_auth_env_invalid_values_raise(self):
        # 空 WECHATIP_USERNAME 回退默认 admin（不报错）
        assert Settings.from_env({"WECHATIP_USERNAME": ""}).username == "admin"
        for env in (
            {"WECHATIP_USERNAME": "bad user"},
            {"WECHATIP_USERNAME": "a" * 65},
            {"WECHATIP_PASSWORD": "short7!"},
            {"WECHATIP_PASSWORD": "x" * 129},
            {"WECHATIP_SESSION_TTL": "60"},
            {"WECHATIP_SESSION_TTL": "99999999"},
            {"WECHATIP_AUTH_MAX_FAILS": "1"},
            {"WECHATIP_AUTH_MAX_FAILS": "99"},
            {"WECHATIP_AUTH_LOCK_SECONDS": "5"},
            {"WECHATIP_PBKDF2_ITERATIONS": "500"},
        ):
            with pytest.raises(ValueError):
                Settings.from_env(env)

    def test_page_and_action_timeout_overrides_and_validation(self):
        settings = Settings.from_env(
            {
                "WECHATIP_PAGE_TIMEOUT": "60",
                "WECHATIP_ACTION_TIMEOUT": "20",
                "WECHATIP_CONFIRM_TIMEOUT": "30",
                "WECHATIP_APP_NAME_DELAY": "2.5",
            }
        )
        assert settings.page_timeout == 60.0
        assert settings.action_timeout == 20.0
        assert settings.confirm_timeout == 30.0
        assert settings.app_name_delay == 2.5
        assert Settings.from_env({}).app_name_delay == 1.0
        for env in (
            {"WECHATIP_PAGE_TIMEOUT": "1"},
            {"WECHATIP_PAGE_TIMEOUT": "9999"},
            {"WECHATIP_PAGE_TIMEOUT": "abc"},
            {"WECHATIP_ACTION_TIMEOUT": "0.5"},
            {"WECHATIP_ACTION_TIMEOUT": "9999"},
            {"WECHATIP_CONFIRM_TIMEOUT": "1"},
            {"WECHATIP_CONFIRM_TIMEOUT": "9999"},
            {"WECHATIP_CONFIRM_TIMEOUT": "abc"},
            {"WECHATIP_APP_NAME_DELAY": "-1"},
            {"WECHATIP_APP_NAME_DELAY": "31"},
            {"WECHATIP_APP_NAME_DELAY": "abc"},
        ):
            with pytest.raises(ValueError):
                Settings.from_env(env)


def make_db(tmp_path) -> Database:
    return Database(tmp_path / "test.db")


class TestDatabase:
    def test_kv_roundtrip_json_values(self, tmp_path):
        db = make_db(tmp_path)
        db.set_kv("last_ip", "192.0.2.1")
        db.set_kv("meta", {"a": [1, 2], "b": True})
        db.set_kv("flag", False)
        assert db.get_kv("last_ip") == "192.0.2.1"
        assert db.get_kv("meta") == {"a": [1, 2], "b": True}
        assert db.get_kv("flag") is False
        assert db.get_kv("missing") is None
        assert db.get_kv("missing", "fallback") == "fallback"

    def test_kv_persists_across_connections(self, tmp_path):
        path = tmp_path / "test.db"
        db = Database(path)
        db.set_kv("k", "v")
        db.close()
        db2 = Database(path)
        assert db2.get_kv("k") == "v"
        db2.close()

    def test_apps_crud(self, tmp_path):
        db = make_db(tmp_path)
        app = db.add_app("1000002")
        assert app.app_id == "1000002"
        assert app.enabled is True
        assert app.last_status == "never"
        assert app.last_run_at is None

        listed = db.list_apps()
        assert [a.app_id for a in listed] == ["1000002"]

        updated = db.set_app_enabled("1000002", False)
        assert updated is not None and updated.enabled is False
        assert db.get_app("1000002").enabled is False
        assert db.set_app_enabled("9999999", False) is None

        assert db.delete_app("1000002") is True
        assert db.delete_app("1000002") is False
        assert db.list_apps() == []

    def test_duplicate_app_raises(self, tmp_path):
        db = make_db(tmp_path)
        db.add_app("1000002")
        with pytest.raises(DuplicateAppError):
            db.add_app("1000002")

    def test_record_app_result(self, tmp_path):
        db = make_db(tmp_path)
        db.add_app("1000002")
        db.record_app_result("1000002", True, "更新成功：192.0.2.1", 1000.0)
        app = db.get_app("1000002")
        assert app.last_status == "success"
        assert app.last_message == "更新成功：192.0.2.1"
        assert app.last_run_at == 1000.0
        assert app.last_success_at == 1000.0

        db.record_app_result("1000002", False, "失败原因", 2000.0)
        app = db.get_app("1000002")
        assert app.last_status == "failed"
        assert app.last_run_at == 2000.0
        assert app.last_success_at == 1000.0  # 保留上次成功时间

        assert db.record_app_result("nope", True, "x") is False

    def test_events_newest_first_and_limit(self, tmp_path):
        db = make_db(tmp_path)
        for i in range(5):
            db.add_event("info", "ip", f"事件{i}", ts=1000.0 + i)
        events = db.list_events(limit=3)
        assert [e["message"] for e in events] == ["事件4", "事件3", "事件2"]
        assert set(events[0]) >= {"id", "ts", "level", "category", "message"}

    def test_events_pruned_to_500(self, tmp_path):
        db = make_db(tmp_path)
        for i in range(520):
            db.add_event("info", "system", f"e{i}", ts=float(i))
        events = db.list_events(limit=1000)
        assert len(events) == 500
        assert events[0]["message"] == "e519"
        assert events[-1]["message"] == "e20"

    def test_events_returned_in_order_for_same_timestamp(self, tmp_path):
        db = make_db(tmp_path)
        db.add_event("info", "system", "first", ts=1.0)
        db.add_event("info", "system", "second", ts=1.0)
        assert [e["message"] for e in db.list_events(limit=10)] == ["second", "first"]


class TestSessionStore:
    def test_save_load_roundtrip_and_permissions(self, tmp_path):
        store = SessionStore(tmp_path / "nested" / "session.json")
        assert store.exists() is False
        assert store.load() is None

        state = {"cookies": [{"name": "sid", "value": "fake-value", "domain": ".work.weixin.qq.com"}], "origins": []}
        store.save(state)
        assert store.load() == state
        mode = stat.S_IMODE(os.stat(store.path).st_mode)
        assert mode == 0o600

    def test_overwrite_atomic_leaves_no_temp_files(self, tmp_path):
        store = SessionStore(tmp_path / "session.json")
        store.save({"cookies": [{"name": "a", "value": "1"}]})
        store.save({"cookies": [{"name": "b", "value": "2"}]})
        assert store.load() == {"cookies": [{"name": "b", "value": "2"}]}
        assert [p.name for p in tmp_path.iterdir()] == ["session.json"]

    def test_corrupt_file_loads_as_none(self, tmp_path):
        store = SessionStore(tmp_path / "session.json")
        store.path.write_text("{not json", encoding="utf-8")
        assert store.load() is None
        assert store.exists() is False

    def test_wrong_shape_loads_as_none(self, tmp_path):
        store = SessionStore(tmp_path / "session.json")
        store.path.write_text(json.dumps({"foo": "bar"}), encoding="utf-8")
        assert store.load() is None

    def test_delete(self, tmp_path):
        store = SessionStore(tmp_path / "session.json")
        store.save({"cookies": []})
        assert store.delete() is True
        assert store.delete() is False
        assert store.load() is None


class TestAppNameStorageAndMigration:
    def test_default_notify_on_ip_update_enabled(self, tmp_path):
        assert Settings.from_env({"WECHATIP_DATA_DIR": str(tmp_path / "d")}).notify_on_ip_update is True

    def test_old_apps_table_gets_name_column(self, tmp_path):
        import sqlite3

        path = tmp_path / "old.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE apps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                app_id TEXT NOT NULL UNIQUE,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_status TEXT NOT NULL DEFAULT 'never',
                last_message TEXT NOT NULL DEFAULT '',
                last_run_at REAL,
                last_success_at REAL,
                created_at REAL NOT NULL
            );
            INSERT INTO apps (app_id, enabled, created_at) VALUES ('1000002', 1, 1.0);
            """
        )
        conn.commit()
        conn.close()

        db = Database(path)
        try:
            apps = db.list_apps()
            assert [a.app_id for a in apps] == ["1000002"]
            assert apps[0].name == ""
            assert db.set_app_name("1000002", "影视插件").name == "影视插件"
            assert db.set_app_name_if_empty("1000002", "别的名字") is None
            assert db.get_app("1000002").name == "影视插件"
            assert db.set_app_name("1000002", "").name == ""
            assert db.set_app_name_if_empty("1000002", "自动名").name == "自动名"
            assert db.set_app_name("9999999", "x") is None
            assert db.set_app_name_if_empty("9999999", "x") is None
        finally:
            db.close()

    def test_old_0_1_5_apps_table_gets_name_status_columns(self, tmp_path):
        """0.1.5 的旧库只有 name 列：升级后补充名称状态列，已命名应用标记为 manual。"""
        import sqlite3

        path = tmp_path / "old015.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE apps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                app_id TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                last_status TEXT NOT NULL DEFAULT 'never',
                last_message TEXT NOT NULL DEFAULT '',
                last_run_at REAL,
                last_success_at REAL,
                created_at REAL NOT NULL
            );
            INSERT INTO apps (app_id, name, enabled, created_at) VALUES ('1000002', '', 1, 1.0);
            INSERT INTO apps (app_id, name, enabled, created_at) VALUES ('2000003', '已有名称', 1, 1.0);
            """
        )
        conn.commit()
        conn.close()

        db = Database(path)
        try:
            apps = {a.app_id: a for a in db.list_apps()}
            assert apps["1000002"].name == "" and apps["1000002"].name_status == ""
            assert apps["2000003"].name_status == "manual"
            # 旧库中名称为空的应用可被自动获取写入
            pending = db.mark_app_name_pending("1000002")
            assert pending is not None and pending.name_status == "pending"
            failed = db.record_app_name_failure("1000002", "页面已改版，未找到应用名称", ts=123.0)
            assert failed is not None
            assert failed.name_status == "failed"
            assert failed.name_message == "页面已改版，未找到应用名称"
            assert failed.name_checked_at == 123.0
            ok = db.set_app_name_auto("1000002", "影视插件", ts=456.0)
            assert ok is not None
            assert ok.name == "影视插件" and ok.name_status == "ok"
            assert ok.name_message == "" and ok.name_checked_at == 456.0
            # 手动命名后自动获取/失败/排队都不会覆盖或改动
            manual = db.set_app_name("2000003", "手动名")
            assert manual is not None and manual.name_status == "manual"
            assert db.set_app_name_auto("2000003", "自动名") is None
            assert db.record_app_name_failure("2000003", "x") is None
            assert db.mark_app_name_pending("2000003") is None
            assert db.get_app("2000003").name == "手动名"
            # 清空手动名称后可重新自动获取
            cleared = db.set_app_name("2000003", "")
            assert cleared is not None and cleared.name_status == "" and cleared.name_message == ""
            auto = db.set_app_name_auto("2000003", "自动名")
            assert auto is not None and auto.name == "自动名" and auto.name_status == "ok"
            assert db.set_app_name_if_empty("2000003", "再一个") is None
        finally:
            db.close()

    def test_rename_sessions_username_updates_active_sessions(self, tmp_path):
        db = Database(tmp_path / "db.sqlite")
        try:
            db.add_session("hash-a", "boss", 1.0, 9999999999.0)
            db.add_session("hash-b", "boss", 2.0, 9999999999.0)
            assert db.rename_sessions_username("alice") == 2
            assert db.get_session("hash-a")["username"] == "alice"
            assert db.get_session("hash-b")["username"] == "alice"
            assert db.rename_sessions_username("alice") == 0
        finally:
            db.close()
