"""批量添加应用：输入解析与 POST /api/apps/batch 接口测试。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from fakes import FakeAutomation, FakeDetector, FakeLogin
from wechatip.app_ids import (
    MAX_BATCH_APPS,
    parse_app_inputs,
    scrub_token,
    split_app_input,
)
from wechatip.config import Settings
from wechatip.db import Database
from wechatip.main import create_app
from wechatip.session import SessionStore

URL_PREFIX = "https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/"


class TestParseAppInputs:
    def test_mixed_separators_plain_ids(self):
        raw = "1000002, 2000003，3000004; 4000005；5000006、6000007 7000008\t8000009\n9000010\r\n9000011"
        parsed = parse_app_inputs(raw)
        assert parsed.app_ids == [
            "1000002",
            "2000003",
            "3000004",
            "4000005",
            "5000006",
            "6000007",
            "7000008",
            "8000009",
            "9000010",
            "9000011",
        ]
        assert parsed.duplicates == []
        assert parsed.invalid == []

    def test_mixed_ids_and_full_urls(self):
        raw = (
            "1000002, "
            f"{URL_PREFIX}1000003，"
            "modApiApp/1000004、"
            "https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000005?from=nav "
            "#apps/2000003"
        )
        parsed = parse_app_inputs(raw)
        assert parsed.app_ids == [
            "1000002",
            "1000003",
            "1000004",
            "1000005",
            "2000003",
        ]
        assert parsed.invalid == [] and parsed.duplicates == []

    def test_in_input_duplicates_are_deduped_and_reported(self):
        raw = f"1000002,1000002，{URL_PREFIX}1000002; modApiApp/1000002 2000003"
        parsed = parse_app_inputs(raw)
        assert parsed.app_ids == ["1000002", "2000003"]
        assert parsed.duplicates == ["1000002"]

    def test_invalid_tokens_reported_without_failing_valid_ones(self):
        raw = "1000002, abc, 123, https://example.com/x, 2000003, modApiApp/12ab"
        parsed = parse_app_inputs(raw)
        assert parsed.app_ids == ["1000002", "2000003"]
        invalid_tokens = [token for token, _ in parsed.invalid]
        assert invalid_tokens == ["abc", "123", "https://example.com/x", "modApiApp/12ab"]
        assert all(reason for _, reason in parsed.invalid)
        assert any("无法识别" in reason for _, reason in parsed.invalid)
        assert any("4–20" in reason for _, reason in parsed.invalid)

    def test_empty_and_separator_only_inputs(self):
        for raw in (None, "", "   ", ",，;；、\n\t ,"):
            parsed = parse_app_inputs(raw)
            assert parsed.app_ids == [] and parsed.duplicates == [] and parsed.invalid == []
            assert split_app_input(raw) == []

    def test_split_keeps_order_and_strips(self):
        assert split_app_input("  a , b，c;d；e、f\tg\nh ") == [
            "a", "b", "c", "d", "e", "f", "g", "h",
        ]

    def test_scrub_token_truncates_long_tokens(self):
        long_token = "https://example.com/" + "x" * 200
        scrubbed = scrub_token(long_token, 80)
        assert len(scrubbed) == 80 and scrubbed.endswith("…")
        assert scrub_token("  abc  ") == "abc"

    def test_max_batch_constant(self):
        assert MAX_BATCH_APPS == 50


@asynccontextmanager
async def make_batch_api(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data", scheduler_enabled=False, pbkdf2_iterations=1000
    )
    db = Database(settings.db_path)
    session = SessionStore(settings.session_path)
    detector = FakeDetector()
    automation = FakeAutomation(session, db)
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
            login_res = await client.post(
                "/api/auth/login", json={"username": "admin", "password": "admin123456"}
            )
            assert login_res.status_code == 200, login_res.text
            yield SimpleNamespace(app=app, client=client, db=db)
    db.close()


class TestBatchAppsApi:
    async def test_batch_adds_mixed_ids_and_urls(self, tmp_path):
        async with make_batch_api(tmp_path) as env:
            raw = (
                "1000002, 1000003、1000004\n"
                f"{URL_PREFIX}1000005"
            )
            res = await env.client.post("/api/apps/batch", json={"input": raw})
            assert res.status_code == 200
            data = res.json()
            assert [a["app_id"] for a in data["added"]] == [
                "1000002",
                "1000003",
                "1000004",
                "1000005",
            ]
            assert data["skipped"] == [] and data["invalid"] == []
            assert data["summary"] == "成功添加 4 个应用"
            assert data["counts"] == {"added": 4, "skipped": 0, "invalid": 0}
            listed = (await env.client.get("/api/apps")).json()
            assert [a["app_id"] for a in listed] == [
                "1000002",
                "1000003",
                "1000004",
                "1000005",
            ]
            events = env.db.list_events(limit=10)
            assert any("批量添加应用：成功添加 4 个应用" in e["message"] for e in events)

    async def test_partial_success_with_duplicates_and_invalid(self, tmp_path):
        async with make_batch_api(tmp_path) as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            raw = (
                "1000002, 1000005，1000005; bad-id、"
                "https://example.com/foo 2000003"
            )
            res = await env.client.post("/api/apps/batch", json={"input": raw})
            assert res.status_code == 200
            data = res.json()
            assert [a["app_id"] for a in data["added"]] == ["1000005", "2000003"]
            # 已存在的 1000002 + 输入内重复的第二个 1000005
            assert len(data["skipped"]) == 2
            reasons = {s["app_id"]: s["reason"] for s in data["skipped"]}
            assert reasons == {
                "1000002": "已在列表中",
                "1000005": "输入中重复，已合并",
            }
            assert [i["input"] for i in data["invalid"]] == ["bad-id", "https://example.com/foo"]
            assert all(i["message"] for i in data["invalid"])
            assert data["summary"] == "成功添加 2 个应用，跳过 2 个重复，2 个无效"
            assert data["counts"] == {"added": 2, "skipped": 2, "invalid": 2}
            listed = [a["app_id"] for a in (await env.client.get("/api/apps")).json()]
            assert listed == ["1000002", "1000005", "2000003"]
            # 后台名称获取任务也可能同时记录事件，这里只确认批量添加事件已写入
            events = env.db.list_events(limit=20)
            batch_event = next(
                e for e in events if "批量添加应用：成功添加 2 个应用，跳过 2 个重复，2 个无效" in e["message"]
            )
            assert batch_event["level"] == "info"

    async def test_all_invalid_returns_200_with_details(self, tmp_path):
        async with make_batch_api(tmp_path) as env:
            res = await env.client.post("/api/apps/batch", json={"input": "abc，123、https://x.test/"})
            assert res.status_code == 200
            data = res.json()
            assert data["added"] == [] and data["skipped"] == []
            assert len(data["invalid"]) == 3
            assert data["summary"] == "没有新增应用，3 个无效"
            event = env.db.list_events(limit=5)[0]
            assert event["level"] == "warning"
            assert "批量添加应用：没有新增应用，3 个无效" in event["message"]
            assert (await env.client.get("/api/apps")).json() == []

    async def test_all_existing_or_duplicate(self, tmp_path):
        async with make_batch_api(tmp_path) as env:
            await env.client.post("/api/apps", json={"input": "1000002"})
            res = await env.client.post("/api/apps/batch", json={"input": "1000002, 1000002"})
            assert res.status_code == 200
            data = res.json()
            assert data["added"] == []
            assert data["counts"] == {"added": 0, "skipped": 2, "invalid": 0}
            assert data["summary"] == "没有新增应用，跳过 2 个重复"
            assert env.db.list_events(limit=5)[0]["level"] == "warning"

    async def test_empty_input_is_400(self, tmp_path):
        async with make_batch_api(tmp_path) as env:
            for raw in ("", "   ", ",，;；、\n"):
                res = await env.client.post("/api/apps/batch", json={"input": raw})
                assert res.status_code == 400
                assert "至少一个应用" in res.json()["detail"]

    async def test_too_many_tokens_is_400(self, tmp_path):
        async with make_batch_api(tmp_path) as env:
            over = ",".join(str(5000000 + i) for i in range(MAX_BATCH_APPS + 1))
            res = await env.client.post("/api/apps/batch", json={"input": over})
            assert res.status_code == 400
            detail = res.json()["detail"]
            assert str(MAX_BATCH_APPS) in detail and "最多" in detail
            assert (await env.client.get("/api/apps")).json() == []

    async def test_exactly_max_batch_is_accepted(self, tmp_path):
        async with make_batch_api(tmp_path) as env:
            ids = [str(5000000 + i) for i in range(MAX_BATCH_APPS)]
            res = await env.client.post("/api/apps/batch", json={"input": ", ".join(ids)})
            assert res.status_code == 200
            data = res.json()
            assert data["counts"] == {"added": MAX_BATCH_APPS, "skipped": 0, "invalid": 0}
            assert len((await env.client.get("/api/apps")).json()) == MAX_BATCH_APPS

    async def test_old_single_endpoint_unchanged(self, tmp_path):
        async with make_batch_api(tmp_path) as env:
            res = await env.client.post("/api/apps", json={"input": "1000002"})
            assert res.status_code == 201
            assert res.json()["app_id"] == "1000002"
            dup = await env.client.post("/api/apps", json={"input": "1000002"})
            assert dup.status_code == 409
            bad = await env.client.post("/api/apps", json={"input": "1000002,2000003"})
            assert bad.status_code == 400
