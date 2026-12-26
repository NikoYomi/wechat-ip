"""版本号与「检查更新」测试（GitHub Releases 用本地 mock 服务器）。"""

from __future__ import annotations

import time

import httpx
import pytest

from mock_github_server import MockGitHubServer, MockGitHubState
from wechatip.config import Settings
from wechatip.version import (
    DEFAULT_UPDATE_URL,
    RELEASES_PAGE_URL,
    VERSION_ERROR_TTL,
    VERSION_SUCCESS_TTL,
    VersionChecker,
    compare_versions,
    get_version,
    normalize_version,
    resolve_update_url,
    truncate_release_notes,
    version_parts,
)


@pytest.fixture
def github():
    server = MockGitHubServer(MockGitHubState()).start()
    try:
        yield server.state, server
    finally:
        server.close()


class TestVersionHelpers:
    @pytest.mark.parametrize(
        "a, b, expected",
        [
            ("0.2.0", "0.1.0", 1),
            ("0.1.0", "0.2.0", -1),
            ("0.1.0", "0.1.0", 0),
            ("v0.2.0", "0.1.9", 1),
            ("V0.1.0", "v0.1.0", 0),
            ("0.1.10", "0.1.9", 1),
            ("1.0", "0.9.9", 1),
            ("1.0.0", "1", 0),
            ("0.2.0-rc1", "0.2.0", 0),
            ("0.2.0+build.5", "0.2.0", 0),
            ("1.2.3", "1.2.3.1", -1),
            ("", "0.0.1", -1),
        ],
    )
    def test_compare_versions(self, a, b, expected):
        assert compare_versions(a, b) == expected
        assert compare_versions(b, a) == -expected

    def test_normalize_version(self):
        assert normalize_version("v0.2.0") == "0.2.0"
        assert normalize_version(" V1.0 ") == "1.0"
        assert normalize_version(None) == ""
        assert normalize_version("") == ""

    def test_version_parts(self):
        assert version_parts("v0.1.2") == [0, 1, 2]
        assert version_parts("1.2.3-beta.1") == [1, 2, 3]
        assert version_parts("abc") == []
        assert version_parts("1.x.3") == [1]

    def test_resolve_update_url(self):
        assert resolve_update_url("") == DEFAULT_UPDATE_URL
        assert resolve_update_url(None) == DEFAULT_UPDATE_URL
        assert resolve_update_url("https://example.com/rel") == "https://example.com/rel"
        assert resolve_update_url("http://127.0.0.1:9000/releases/latest") == "http://127.0.0.1:9000/releases/latest"
        assert resolve_update_url("NikoYomi/wechat-ip") == "https://api.github.com/repos/NikoYomi/wechat-ip/releases/latest"
        assert resolve_update_url("some/local/path") == "some/local/path"

    def test_truncate_release_notes(self):
        assert truncate_release_notes("  hello  ") == "hello"
        exact = "a" * 6000
        assert truncate_release_notes(exact) == exact
        longer = truncate_release_notes("b" * 6001)
        assert longer == "b" * 6000 + "…"
        assert len(longer) == 6001

    def test_get_version_env_override(self, monkeypatch):
        monkeypatch.setenv("WECHATIP_VERSION", "v0.9.9")
        assert get_version() == "0.9.9"
        monkeypatch.setenv("WECHATIP_VERSION", "")
        # 未覆盖时取安装包元数据（与 pyproject 对齐的 0.1.0）
        assert get_version() == "0.1.0"

    def test_tail_exported_urls(self):
        assert DEFAULT_UPDATE_URL.endswith("/repos/NikoYomi/wechat-ip/releases/latest")
        assert RELEASES_PAGE_URL == "https://github.com/NikoYomi/wechat-ip/releases"


class TestVersionChecker:
    async def test_has_update_success(self, github):
        state, server = github
        checker = VersionChecker(current_version="0.1.0", update_url=server.release_url)
        info = await checker.check()
        assert info.current == "0.1.0"
        assert info.latest == "0.2.0"
        assert info.has_update is True
        assert info.release_url == "https://github.com/NikoYomi/wechat-ip/releases/tag/v0.2.0"
        assert info.published_at == "2026-12-26T10:00:00Z"
        assert "企业微信通知" in info.release_notes
        assert info.error == ""
        assert info.checked_at > 0

        request = state.requests[0]
        assert request["path"] == "/repos/NikoYomi/wechat-ip/releases/latest"
        assert request["accept"] == "application/vnd.github+json"
        assert request["user_agent"] == "wechatip/0.1.0"

    @pytest.mark.parametrize("tag", ["v0.1.0", "0.1.0", "v0.0.9", "v0.1"])
    async def test_no_update_cases(self, github, tag):
        state, server = github
        state.set_release(tag_name=tag)
        checker = VersionChecker(current_version="0.1.0", update_url=server.release_url)
        info = await checker.check()
        assert info.has_update is False
        assert info.error == ""

    async def test_current_newer_than_latest(self, github):
        state, server = github
        state.set_release(tag_name="v0.1.0")
        checker = VersionChecker(current_version="0.3.0", update_url=server.release_url)
        info = await checker.check()
        assert info.has_update is False

    async def test_success_cache_and_force(self, github):
        state, server = github
        clock = [1000.0]
        checker = VersionChecker(
            current_version="0.1.0", update_url=server.release_url, now=lambda: clock[0]
        )
        await checker.check()
        await checker.check()
        await checker.check()
        assert len(state.requests) == 1  # 5 分钟内命中缓存
        assert VERSION_SUCCESS_TTL == 300

        clock[0] = 1000.0 + 299
        await checker.check()
        assert len(state.requests) == 1

        await checker.check(force=True)
        assert len(state.requests) == 2  # force 绕过缓存，并刷新缓存时间

        clock[0] = 1000.0 + 299 + 301  # 距离上次（force）检查已超过 5 分钟
        state.set_release(tag_name="v0.3.0")
        info = await checker.check()
        assert len(state.requests) == 3
        assert info.latest == "0.3.0"
        assert info.has_update is True

    async def test_failure_cache_minute_and_recovery(self, github):
        state, server = github
        clock = [2000.0]
        checker = VersionChecker(
            current_version="0.1.0", update_url=server.release_url, now=lambda: clock[0]
        )
        state.status = 500
        info = await checker.check()
        assert info.error == "GitHub API 返回 HTTP 500"
        assert info.latest == "" and info.has_update is False
        assert info.current == "0.1.0"
        assert len(state.requests) == 1

        await checker.check()  # 1 分钟内失败结果也缓存
        assert len(state.requests) == 1
        assert VERSION_ERROR_TTL == 60

        clock[0] += 59
        await checker.check()
        assert len(state.requests) == 1

        clock[0] += 2
        state.status = 200
        info = await checker.check()
        assert len(state.requests) == 2
        assert info.error == "" and info.latest == "0.2.0" and info.has_update is True

    async def test_404_returns_chinese_error(self, github):
        state, server = github
        state.status = 404
        state.error_message = "Not Found"
        checker = VersionChecker(current_version="0.1.0", update_url=server.release_url)
        info = await checker.check()
        assert "404" in info.error and "Release" in info.error
        assert "Not Found" not in info.error  # 不直接暴露英文原文也可以接受，但保持中文
        assert info.latest == ""

    async def test_403_rate_limit_error(self, github):
        state, server = github
        state.status = 403
        state.error_message = "API rate limit exceeded for 1.2.3.4"
        checker = VersionChecker(current_version="0.1.0", update_url=server.release_url)
        info = await checker.check()
        assert "频率" in info.error and "403" in info.error

    async def test_invalid_json_and_missing_tag(self, github):
        state, server = github
        checker = VersionChecker(current_version="0.1.0", update_url=server.release_url)
        state.body_raw = "{not json"
        info = await checker.check(force=True)
        assert "无法解析" in info.error

        state.body_raw = None
        state.set_release(tag_name="")
        info = await checker.check(force=True)
        assert "未找到最新版本标签" in info.error

    async def test_timeout_returns_error(self, github):
        state, server = github
        state.delay = 0.6
        checker = VersionChecker(
            current_version="0.1.0", update_url=server.release_url, timeout=0.15
        )
        info = await checker.check()
        assert "超时" in info.error

    async def test_network_error_returns_error(self):
        checker = VersionChecker(
            current_version="0.1.0", update_url="http://127.0.0.1:9/none", timeout=0.5
        )
        info = await checker.check()
        assert info.error
        assert any(word in info.error for word in ("无法连接", "检查更新失败", "超时"))

    async def test_release_notes_truncated(self, github):
        state, server = github
        state.set_release(body="x" * 7000)
        checker = VersionChecker(current_version="0.1.0", update_url=server.release_url)
        info = await checker.check()
        assert len(info.release_notes) == 6001
        assert info.release_notes.endswith("…")

    async def test_to_dict_keys(self, github):
        state, server = github
        checker = VersionChecker(current_version="0.1.0", update_url=server.release_url)
        info = await checker.check()
        payload = info.to_dict()
        assert set(payload) == {
            "current",
            "latest",
            "has_update",
            "release_url",
            "published_at",
            "release_notes",
            "checked_at",
            "error",
        }


class TestVersionApi:
    async def _client(self, tmp_path, update_url):
        from wechatip.main import create_app

        settings = Settings(
            data_dir=tmp_path / "data",
            scheduler_enabled=False,
            update_url=update_url,
        )
        app = create_app(settings, start_scheduler=False)
        return app

    async def test_get_version_endpoint(self, tmp_path, github):
        state, server = github
        app = await self._client(tmp_path, server.release_url)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                res = await client.get("/api/version")
                assert res.status_code == 200
                data = res.json()
                assert data["current"] == "0.1.0"
                assert data["latest"] == "0.2.0"
                assert data["has_update"] is True
                assert data["error"] == ""
                assert data["release_url"].startswith("https://github.com/NikoYomi/wechat-ip")
                assert "企业微信通知" in data["release_notes"]
                assert isinstance(data["checked_at"], int)
                assert len(state.requests) == 1

                # 默认走缓存；?force=1 强制重新检查
                state.set_release(tag_name="v0.3.0")
                cached = (await client.get("/api/version")).json()
                assert cached["latest"] == "0.2.0"
                forced = (await client.get("/api/version?force=1")).json()
                assert forced["latest"] == "0.3.0"
                assert len(state.requests) == 2

    async def test_version_endpoint_never_500(self, tmp_path, github):
        state, server = github
        state.status = 500
        app = await self._client(tmp_path, server.release_url)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                res = await client.get("/api/version")
                assert res.status_code == 200
                data = res.json()
                assert data["current"] == "0.1.0"
                assert data["latest"] == ""
                assert data["has_update"] is False
                assert "500" in data["error"]

    async def test_version_env_override_in_endpoint(self, tmp_path, github, monkeypatch):
        state, server = github
        state.set_release(tag_name="v0.2.0")
        monkeypatch.setenv("WECHATIP_VERSION", "0.9.0")
        app = await self._client(tmp_path, server.release_url)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                data = (await client.get("/api/version")).json()
                assert data["current"] == "0.9.0"
                assert data["has_update"] is False
                req = state.requests[-1]
                assert req["user_agent"] == "wechatip/0.9.0"

    async def test_update_url_env_in_settings(self):
        settings = Settings.from_env({"WECHATIP_UPDATE_URL": "NikoYomi/wechat-ip"})
        assert settings.update_url == "NikoYomi/wechat-ip"
        checker = VersionChecker(current_version="0.1.0", update_url="NikoYomi/wechat-ip")
        assert checker.update_url == "https://api.github.com/repos/NikoYomi/wechat-ip/releases/latest"
