"""版本号与「检查更新」测试（GitHub Releases 用本地 mock 服务器）。"""

from __future__ import annotations

import time

import httpx
import pytest

from mock_ghcr_server import MockGhcrServer, MockGhcrState
from mock_github_server import MockGitHubServer, MockGitHubState
from wechatip.config import Settings
from wechatip.version import (
    DEFAULT_GHCR_API_ORIGIN,
    DEFAULT_GHCR_REPOSITORY,
    DEFAULT_UPDATE_URL,
    GHCR_RELEASES_URL,
    RELEASES_PAGE_URL,
    VERSION_ERROR_TTL,
    VERSION_SUCCESS_TTL,
    VersionChecker,
    compare_versions,
    get_version,
    normalize_version,
    parse_ghcr_version_tags,
    pick_latest_ghcr_version,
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


@pytest.fixture
def ghcr():
    server = MockGhcrServer(MockGhcrState()).start()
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
        # 未覆盖时取安装包元数据（与 pyproject 对齐的当前版本）
        assert get_version() == "0.1.12"

    def test_tail_exported_urls(self):
        assert DEFAULT_UPDATE_URL.endswith("/repos/NikoYomi/wechat-ip/releases/latest")
        assert RELEASES_PAGE_URL == "https://github.com/NikoYomi/wechat-ip/releases"
        assert GHCR_RELEASES_URL == "https://github.com/NikoYomi/wechat-ip/releases"
        assert DEFAULT_GHCR_API_ORIGIN == "https://ghcr.io"
        assert DEFAULT_GHCR_REPOSITORY == "nikoyomi/wechat-ip"

    def test_parse_ghcr_version_tags(self):
        tags = [
            "latest",
            "sha-abc1234",
            "0.1.0",
            "v0.2.0",
            "0.2",
            "v1.2.3",
            "1.2.3-rc1",
            "nightly",
            "02.01.003",
            "0.1.0",
            "v0.10.0",
        ]
        versions = parse_ghcr_version_tags(tags)
        assert versions == ["0.1.0", "0.2.0", "1.2.3", "2.1.3", "0.10.0"]
        assert parse_ghcr_version_tags(["latest", "sha-abc", "1.2", "v1", "1.2.3.4"]) == []
        assert parse_ghcr_version_tags([]) == []

    def test_pick_latest_ghcr_version(self):
        assert pick_latest_ghcr_version(["0.1.0", "v0.2.0", "0.10.0", "0.9.9"]) == "0.10.0"
        assert pick_latest_ghcr_version(["latest", "sha-abc"]) == ""
        assert pick_latest_ghcr_version([]) == ""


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

    async def test_404_returns_chinese_error(self, github, ghcr):
        state, server = github
        ghcr_state, ghcr_server = ghcr
        ghcr_state.tags = ["latest", "sha-abc1234"]
        state.status = 404
        state.error_message = "Not Found"
        # 配置了 token 时不回退 GHCR；仍给中文 404 错误
        checker = VersionChecker(
            current_version="0.1.0",
            update_url=server.release_url,
            github_token="gh-token-for-test",
            ghcr_api_origin=ghcr_server.origin,
        )
        info = await checker.check()
        assert "404" in info.error and "Release" in info.error
        assert "Not Found" not in info.error  # 不直接暴露英文原文也可以接受，但保持中文
        assert info.latest == ""
        assert ghcr_state.token_requests == [] and ghcr_state.tags_requests == []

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
    async def _client(self, tmp_path, update_url, **overrides):
        from wechatip.main import create_app

        overrides.setdefault("pbkdf2_iterations", 1000)
        settings = Settings(
            data_dir=tmp_path / "data",
            scheduler_enabled=False,
            update_url=update_url,
            **overrides,
        )
        app = create_app(settings, start_scheduler=False)
        return app

    async def test_get_version_endpoint(self, tmp_path, github):
        state, server = github
        app = await self._client(tmp_path, server.release_url)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                login_res = await client.post(
                    "/api/auth/login", json={"username": "admin", "password": "admin123456"}
                )
                assert login_res.status_code == 200
                res = await client.get("/api/version")
                assert res.status_code == 200
                data = res.json()
                assert data["current"] == "0.1.12"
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
                login_res = await client.post(
                    "/api/auth/login", json={"username": "admin", "password": "admin123456"}
                )
                assert login_res.status_code == 200
                res = await client.get("/api/version")
                assert res.status_code == 200
                data = res.json()
                assert data["current"] == "0.1.12"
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
                login_res = await client.post(
                    "/api/auth/login", json={"username": "admin", "password": "admin123456"}
                )
                assert login_res.status_code == 200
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


class TestGhcrFallback:
    async def test_github_404_without_token_falls_back_to_ghcr(self, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        gh_state.status = 404
        ghcr_state.tags = [
            "latest",
            "sha-abc1234",
            "0.1.0",
            "0.2.0",
            "v0.3.0",
            "0.2",
            "nightly",
            "9.9.9-beta",
            "v1.0.0-rc1",
        ]
        checker = VersionChecker(
            current_version="0.1.1",
            update_url=gh_server.release_url,
            ghcr_api_origin=ghcr_server.origin,
        )
        info = await checker.check()
        assert info.error == ""
        assert info.latest == "0.3.0"
        assert info.has_update is True
        assert info.release_url == GHCR_RELEASES_URL
        assert info.published_at == "" and info.release_notes == ""
        assert info.current == "0.1.1"
        # GitHub 只匿名请求了一次（没有 Authorization 头）
        assert len(gh_state.requests) == 1
        assert gh_state.requests[0]["user_agent"] == "wechatip/0.1.1"
        # GHCR：先匿名 token，再带 Bearer 取标签
        assert ghcr_state.token_requests == [
            {"service": "ghcr.io", "scope": "repository:nikoyomi/wechat-ip:pull"}
        ]
        assert ghcr_state.tags_requests[0]["path"] == "/v2/nikoyomi/wechat-ip/tags/list"
        assert ghcr_state.tags_requests[0]["authorization"].startswith("Bearer ghcr-anon-token-")

    async def test_ghcr_fallback_no_newer_version(self, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        gh_state.status = 404
        ghcr_state.tags = ["latest", "sha-abc1234", "0.1.1", "v0.1.0", "v0.0.9"]
        checker = VersionChecker(
            current_version="0.1.1",
            update_url=gh_server.release_url,
            ghcr_api_origin=ghcr_server.origin,
        )
        info = await checker.check()
        assert info.error == ""
        assert info.latest == "0.1.1"
        assert info.has_update is False
        assert info.release_url == GHCR_RELEASES_URL

    async def test_fallback_cache_and_force(self, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        gh_state.status = 404
        ghcr_state.tags = ["0.2.0"]
        checker = VersionChecker(
            current_version="0.1.1",
            update_url=gh_server.release_url,
            ghcr_api_origin=ghcr_server.origin,
        )
        info = await checker.check()
        assert info.latest == "0.2.0" and info.error == ""
        assert len(gh_state.requests) == 1
        assert len(ghcr_state.token_requests) == 1 and len(ghcr_state.tags_requests) == 1

        info = await checker.check()  # 命中 5 分钟成功缓存
        assert info.latest == "0.2.0"
        assert len(gh_state.requests) == 1 and len(ghcr_state.tags_requests) == 1

        ghcr_state.tags = ["0.4.0"]
        info = await checker.check(force=True)
        assert info.latest == "0.4.0" and info.has_update is True
        assert len(gh_state.requests) == 2 and len(ghcr_state.tags_requests) == 2

    async def test_github_token_sent_and_never_leaks(self, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        token = "ghp_SuperSecretTokenValue1234567890"
        checker = VersionChecker(
            current_version="0.1.1",
            update_url=gh_server.release_url,
            github_token=token,
            ghcr_api_origin=ghcr_server.origin,
        )
        info = await checker.check()
        assert info.error == "" and info.latest == "0.2.0" and info.has_update is True
        assert gh_state.requests[0]["authorization"] == f"Bearer {token}"
        assert ghcr_state.token_requests == [] and ghcr_state.tags_requests == []
        assert token not in str(info.to_dict())

        # 私有仓库 + token + 404：不回退 GHCR，错误与响应都不包含 token
        gh_state.status = 404
        info2 = await checker.check(force=True)
        assert "404" in info2.error and info2.latest == ""
        assert ghcr_state.token_requests == [] and ghcr_state.tags_requests == []
        assert token not in str(info2.to_dict())

    async def test_github_401_with_token_reports_error(self, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        gh_state.status = 401
        token = "ghp_invalid_token_value"
        checker = VersionChecker(
            current_version="0.1.1",
            update_url=gh_server.release_url,
            github_token=token,
            ghcr_api_origin=ghcr_server.origin,
        )
        info = await checker.check()
        assert "401" in info.error and "Token" in info.error
        assert token not in info.error and token not in str(info.to_dict())
        assert ghcr_state.token_requests == []

    async def test_ghcr_token_cached_expiry_and_401_refresh(self, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        gh_state.status = 404
        clock = [5000.0]
        ghcr_state.tags = ["0.2.0"]
        checker = VersionChecker(
            current_version="0.1.1",
            update_url=gh_server.release_url,
            now=lambda: clock[0],
            ghcr_api_origin=ghcr_server.origin,
        )
        info = await checker.check()
        assert info.latest == "0.2.0" and info.error == ""
        assert len(ghcr_state.token_requests) == 1 and len(ghcr_state.tags_requests) == 1

        # 200 秒后强制重查：版本缓存被绕过，但 GHCR token（TTL 300s，提前 30s 刷新）仍复用
        clock[0] += 200
        ghcr_state.tags = ["0.3.0"]
        info = await checker.check(force=True)
        assert info.latest == "0.3.0" and info.error == ""
        assert len(ghcr_state.token_requests) == 1
        assert len(ghcr_state.tags_requests) == 2

        # 超过 token 有效期 → 重新取 token
        clock[0] += 120
        info = await checker.check(force=True)
        assert info.latest == "0.3.0"
        assert len(ghcr_state.token_requests) == 2
        assert len(ghcr_state.tags_requests) == 3

        # 服务端提前判 401（token 失效）→ 自动刷新 token 并重试一次
        ghcr_state.revoke_next_tags = True
        info = await checker.check(force=True)
        assert info.error == "" and info.latest == "0.3.0"
        assert len(ghcr_state.token_requests) == 3
        assert len(ghcr_state.tags_requests) == 5

    async def test_ghcr_custom_repository_in_paths(self, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        ghcr_state.repository = "custom/mirror"
        ghcr_state.tags = ["v0.5.0"]
        gh_state.status = 404
        checker = VersionChecker(
            current_version="0.1.1",
            update_url=gh_server.release_url,
            ghcr_api_origin=ghcr_server.origin,
            ghcr_repository="custom/mirror",
        )
        info = await checker.check()
        assert info.error == "" and info.latest == "0.5.0" and info.has_update is True
        assert ghcr_state.token_requests[0]["scope"] == "repository:custom/mirror:pull"
        assert ghcr_state.tags_requests[0]["path"] == "/v2/custom/mirror/tags/list"

    @pytest.mark.parametrize("tags", [["latest", "sha-abc", "0.2", "nightly"], []])
    async def test_ghcr_no_version_tag_is_error(self, github, ghcr, tags):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        gh_state.status = 404
        ghcr_state.tags = tags
        checker = VersionChecker(
            current_version="0.1.1",
            update_url=gh_server.release_url,
            ghcr_api_origin=ghcr_server.origin,
        )
        info = await checker.check()
        assert info.error
        assert "没有形如" in info.error and "404" in info.error
        assert info.latest == "" and info.has_update is False
        assert info.release_url == ""

    async def test_ghcr_failures_are_chinese_errors(self, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        gh_state.status = 404

        async def run():
            checker = VersionChecker(
                current_version="0.1.1",
                update_url=gh_server.release_url,
                ghcr_api_origin=ghcr_server.origin,
            )
            return await checker.check(force=True)

        ghcr_state.token_status = 500
        info = await run()
        assert "GHCR" in info.error and "500" in info.error
        assert info.latest == "" and info.has_update is False

        ghcr_state.token_status = 200
        ghcr_state.tags_status = 404
        info = await run()
        assert "GHCR" in info.error and "404" in info.error

        ghcr_state.tags_status = 502
        info = await run()
        assert "GHCR" in info.error and "502" in info.error

        ghcr_state.tags_status = 200
        ghcr_state.tags_raw = "{broken"
        info = await run()
        assert "无法解析" in info.error and "GHCR" in info.error

        ghcr_state.tags_raw = None
        ghcr_state.token_omit = True
        info = await run()
        assert "未返回 token" in info.error

    async def test_ghcr_network_failure_is_error(self, github):
        gh_state, gh_server = github
        gh_state.status = 404
        checker = VersionChecker(
            current_version="0.1.1",
            update_url=gh_server.release_url,
            ghcr_api_origin="http://127.0.0.1:9",
            timeout=0.5,
        )
        info = await checker.check()
        assert info.error
        assert any(word in info.error for word in ("GHCR", "检查更新失败", "超时"))
        assert info.latest == "" and info.has_update is False


class TestVersionApiGhcr:
    async def _app(self, tmp_path, github_server, ghcr_server, **overrides):
        from wechatip.main import create_app

        overrides.setdefault("pbkdf2_iterations", 1000)
        settings = Settings(
            data_dir=tmp_path / "data",
            scheduler_enabled=False,
            update_url=github_server.release_url,
            ghcr_api_origin=ghcr_server.origin,
            **overrides,
        )
        return create_app(settings, start_scheduler=False)

    async def test_api_falls_back_to_ghcr_without_notes(self, tmp_path, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        gh_state.status = 404
        ghcr_state.tags = ["latest", "sha-abc1234", "0.1.1", "v0.2.0"]
        app = await self._app(tmp_path, gh_server, ghcr_server)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                login_res = await client.post(
                    "/api/auth/login", json={"username": "admin", "password": "admin123456"}
                )
                assert login_res.status_code == 200
                res = await client.get("/api/version")
                assert res.status_code == 200
                data = res.json()
                assert data["current"] == "0.1.12"
                assert data["latest"] == "0.2.0"
                assert data["has_update"] is True
                assert data["release_url"] == "https://github.com/NikoYomi/wechat-ip/releases"
                assert data["release_notes"] == "" and data["published_at"] == ""
                assert data["error"] == ""

    async def test_api_with_token_does_not_fallback_and_hides_token(self, tmp_path, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        gh_state.status = 404
        token = "ghp_ApiHiddenTokenValue987654321"
        app = await self._app(tmp_path, gh_server, ghcr_server, github_token=token)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                login_res = await client.post(
                    "/api/auth/login", json={"username": "admin", "password": "admin123456"}
                )
                assert login_res.status_code == 200
                res = await client.get("/api/version")
                assert res.status_code == 200
                assert token not in res.text
                data = res.json()
                assert "404" in data["error"] and data["latest"] == ""
                assert ghcr_state.token_requests == []
                assert gh_state.requests[-1]["authorization"] == f"Bearer {token}"
                for path in ("/api/settings", "/api/status", "/api/events"):
                    body = (await client.get(path)).text
                    assert token not in body, f"{path} 泄漏了 GitHub Token"

    async def test_api_token_success(self, tmp_path, github, ghcr):
        gh_state, gh_server = github
        ghcr_state, ghcr_server = ghcr
        token = "ghp_ApiGoodTokenValue123456789"
        app = await self._app(tmp_path, gh_server, ghcr_server, github_token=token)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                login_res = await client.post(
                    "/api/auth/login", json={"username": "admin", "password": "admin123456"}
                )
                assert login_res.status_code == 200
                res = await client.get("/api/version")
                data = res.json()
                assert token not in res.text
                assert data["error"] == "" and data["latest"] == "0.2.0"
                assert data["has_update"] is True
                assert gh_state.requests[-1]["authorization"] == f"Bearer {token}"
                assert ghcr_state.token_requests == []


def test_version_env_settings():
    settings = Settings.from_env(
        {
            "WECHATIP_GITHUB_TOKEN": "  ghp_envtoken123  ",
            "WECHATIP_GHCR_API_ORIGIN": "https://ghcr.example.com/",
            "WECHATIP_GHCR_REPOSITORY": "/custom/mirror/",
        }
    )
    assert settings.github_token == "ghp_envtoken123"
    assert settings.ghcr_api_origin == "https://ghcr.example.com"
    assert settings.ghcr_repository == "custom/mirror"
    defaults = Settings.from_env({})
    assert defaults.github_token == ""
    assert defaults.ghcr_api_origin == "https://ghcr.io"
    assert defaults.ghcr_repository == "nikoyomi/wechat-ip"

    with pytest.raises(ValueError):
        Settings.from_env({"WECHATIP_GHCR_REPOSITORY": "not-a-repo"})
