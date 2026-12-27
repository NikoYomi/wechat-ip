"""容器路径与部署文件回归测试。

覆盖两类问题：
1. 包用 pip 安装进 site-packages 后 `PROJECT_ROOT` 不再指向 /app，默认静态/数据目录
   必须仍能解析到容器里的 /app/web/dist 与 /app/data（Dockerfile 也显式设置环境变量）。
2. 默认 docker-compose.yml 只用 GHCR 镜像（不含 build:），本地构建放在 docker-compose.build.yml。
"""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest

from wechatip.config import (
    PROJECT_ROOT,
    Settings,
    default_data_dir,
    default_static_dir,
)
from wechatip.main import create_app


def write_index(dist_dir: Path, marker: str) -> None:
    dist_dir.mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text(
        f"<!doctype html><html><body>{marker}</body></html>", encoding="utf-8"
    )


class TestDefaultPaths:
    def test_static_dir_prefers_source_checkout(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        write_index(repo / "web" / "dist", "checkout")
        app = tmp_path / "app"
        write_index(app / "web" / "dist", "container")
        cwd = tmp_path / "cwd"
        assert default_static_dir(repo, app_dir=app, cwd=cwd) == repo / "web" / "dist"

    def test_static_dir_falls_back_to_app_dir_when_installed(self, tmp_path):
        # 模拟 pip 安装进 site-packages：PROJECT_ROOT 指向 lib 目录，没有 web/ 也没有 pyproject
        site_parent = tmp_path / "usr-local-lib-python3.12"
        site_parent.mkdir()
        app = tmp_path / "app"
        write_index(app / "web" / "dist", "container")
        cwd = tmp_path / "elsewhere"
        resolved = default_static_dir(site_parent, app_dir=app, cwd=cwd)
        assert resolved == app / "web" / "dist"
        assert (resolved / "index.html").read_text(encoding="utf-8").find("container") != -1

    def test_static_dir_prefers_existing_index_over_existing_dir(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / "web" / "dist").mkdir(parents=True)  # 目录存在但还没有 index.html
        app = tmp_path / "app"
        write_index(app / "web" / "dist", "container")
        assert default_static_dir(repo, app_dir=app, cwd=tmp_path) == app / "web" / "dist"

    def test_static_dir_uses_cwd_when_only_cwd_has_build(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        app = tmp_path / "app"
        app.mkdir()
        cwd = tmp_path / "workdir"
        write_index(cwd / "web" / "dist", "cwd")
        assert default_static_dir(repo, app_dir=app, cwd=cwd) == cwd / "web" / "dist"

    def test_static_dir_existing_dir_without_index(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / "web" / "dist").mkdir(parents=True)
        app = tmp_path / "app"
        app.mkdir()
        assert default_static_dir(repo, app_dir=app, cwd=tmp_path) == repo / "web" / "dist"

    def test_static_dir_none_exist_returns_first_candidate(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        app = tmp_path / "app"
        app.mkdir()
        assert default_static_dir(repo, app_dir=app, cwd=tmp_path) == repo / "web" / "dist"

    def test_data_dir_checkout_uses_repo_data(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        app = tmp_path / "app"
        app.mkdir()
        assert default_data_dir(repo, app_dir=app) == repo / "data"

    def test_data_dir_installed_uses_app_data(self, tmp_path):
        site_parent = tmp_path / "lib"
        site_parent.mkdir()
        app = tmp_path / "app"
        app.mkdir()
        assert default_data_dir(site_parent, app_dir=app) == app / "data"

    def test_data_dir_installed_without_app_falls_back(self, tmp_path):
        site_parent = tmp_path / "lib"
        site_parent.mkdir()
        assert default_data_dir(site_parent, app_dir=tmp_path / "no-app") == site_parent / "data"

    def test_settings_env_overrides_paths(self, tmp_path):
        settings = Settings.from_env(
            {
                "WECHATIP_STATIC_DIR": str(tmp_path / "static"),
                "WECHATIP_DATA_DIR": str(tmp_path / "data-dir"),
            }
        )
        assert settings.static_dir == tmp_path / "static"
        assert settings.data_dir == tmp_path / "data-dir"

    def test_default_project_root_is_checkout(self):
        # 源码/editable 运行时 PROJECT_ROOT 指向仓库根目录
        assert (PROJECT_ROOT / "pyproject.toml").is_file()
        assert default_static_dir() == PROJECT_ROOT / "web" / "dist"


class TestDockerfileContract:
    def _dockerfile(self) -> str:
        return (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")

    def test_dockerfile_sets_static_and_data_dir_env(self):
        text = self._dockerfile()
        # 包安装进 site-packages 后 __file__ 不在 /app，必须显式指定静态目录
        assert "WECHATIP_STATIC_DIR=/app/web/dist" in text
        assert "WECHATIP_DATA_DIR=/app/data" in text
        assert "WORKDIR /app" in text
        assert "COPY --from=web-build /web/dist ./web/dist" in text

    def test_dockerfile_env_values_resolve_to_container_paths(self):
        text = self._dockerfile()
        static_match = re.search(r"WECHATIP_STATIC_DIR=(\S+)", text)
        data_match = re.search(r"WECHATIP_DATA_DIR=(\S+)", text)
        assert static_match and data_match
        static_value = static_match.group(1).strip('"\\')
        data_value = data_match.group(1).strip('"\\')
        # 与 COPY --from=web-build /web/dist ./web/dist 及过载卷 ./data:/app/data 对齐
        assert static_value == "/app/web/dist"
        assert data_value == "/app/data"
        settings = Settings.from_env(
            {"WECHATIP_STATIC_DIR": static_value, "WECHATIP_DATA_DIR": data_value}
        )
        assert settings.static_dir == Path("/app/web/dist")
        assert settings.data_dir == Path("/app/data")


class TestStaticServingRegression:
    async def _client(self, tmp_path: Path, static_dir: Path):
        settings = Settings(
            data_dir=tmp_path / "data",
            static_dir=static_dir,
            scheduler_enabled=False,
        )
        app = create_app(settings, start_scheduler=False)

        @asynccontextmanager
        async def ctx():
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as client:
                    yield client

        return app, ctx

    async def test_serves_index_and_assets_from_container_like_layout(self, tmp_path):
        # 模拟容器：/app/web/dist 里是构建产物，但包安装在别的目录（PROJECT_ROOT 无效）
        site_parent = tmp_path / "site-lib"
        site_parent.mkdir()
        app_dir = tmp_path / "app"
        dist = app_dir / "web" / "dist"
        write_index(dist, "WECHATIP-CONTAINER-INDEX")
        (dist / "assets").mkdir()
        (dist / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")

        resolved = default_static_dir(site_parent, app_dir=app_dir, cwd=app_dir)
        assert resolved == dist

        app, ctx = await self._client(tmp_path, resolved)
        async with ctx() as client:
            root = await client.get("/")
            assert root.status_code == 200
            assert "text/html" in root.headers["content-type"]
            assert "WECHATIP-CONTAINER-INDEX" in root.text

            asset = await client.get("/assets/app.js")
            assert asset.status_code == 200
            assert "console.log('ok')" in asset.text

            # SPA fallback（hash 路由外的任意路径也返回 index）
            spa = await client.get("/apps")
            assert spa.status_code == 200
            assert "WECHATIP-CONTAINER-INDEX" in spa.text

            health = await client.get("/api/health")
            assert health.json() == {"ok": True}

    async def test_missing_static_dir_reports_build_hint(self, tmp_path):
        _app, ctx = await self._client(tmp_path, tmp_path / "no-dist")
        async with ctx() as client:
            root = await client.get("/")
            assert root.status_code == 200
            data = root.json()
            assert data["name"] == "WeChatIP"
            assert "前端尚未构建" in data["message"]


def _static_client(tmp_path: Path, static_dir: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        static_dir=static_dir,
        scheduler_enabled=False,
    )
    app = create_app(settings, start_scheduler=False)

    @asynccontextmanager
    async def ctx():
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                yield client

    return ctx


class TestFaviconServing:
    """favicon 采集：/favicon.ico 必须是真实 ICO（image/x-icon），缺失静态路径不能落回 SPA HTML。"""

    def test_repo_has_real_favicon_ico_and_head_link(self):
        ico = PROJECT_ROOT / "web" / "public" / "favicon.ico"
        assert ico.is_file(), "缺少 web/public/favicon.ico"
        data = ico.read_bytes()
        assert data[:4] == b"\x00\x00\x01\x00", data[:8]
        assert len(data) > 100
        index = (PROJECT_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        assert 'href="/favicon.ico"' in index
        assert 'href="/logo.svg"' in index
        assert 'href="/favicon-32.png"' in index

    async def test_favicon_ico_content_type_and_bytes(self, tmp_path):
        dist = tmp_path / "dist"
        write_index(dist, "WECHATIP-SPA-INDEX")
        source = PROJECT_ROOT / "web" / "public" / "favicon.ico"
        (dist / "favicon.ico").write_bytes(source.read_bytes())
        async with _static_client(tmp_path, dist)() as client:
            res = await client.get("/favicon.ico")
            assert res.status_code == 200
            assert res.headers["content-type"].split(";")[0].strip() == "image/x-icon"
            assert res.content[:4] == b"\x00\x00\x01\x00"
            assert b"WECHATIP-SPA-INDEX" not in res.content
            # HEAD（curl -I）同样返回 image/x-icon，供只做 HEAD 的图标采集器判断
            head = await client.head("/favicon.ico")
            assert head.status_code == 200
            assert head.headers["content-type"].split(";")[0].strip() == "image/x-icon"
            assert int(head.headers["content-length"]) == len(source.read_bytes())

    async def test_missing_static_paths_return_404_not_spa_html(self, tmp_path):
        dist = tmp_path / "dist"
        write_index(dist, "WECHATIP-SPA-INDEX")
        (dist / "favicon-32.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        async with _static_client(tmp_path, dist)() as client:
            for path in ("/favicon.svg", "/favicon.ico", "/robots.txt", "/apple-touch-icon.png"):
                res = await client.get(path)
                assert res.status_code == 404, f"{path} -> {res.status_code}"
                assert "WECHATIP-SPA-INDEX" not in res.text
            # 存在的静态文件仍正常返回
            png = await client.get("/favicon-32.png")
            assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
            # 无扩展名的前端路径仍走 SPA 兜底
            spa = await client.get("/apps")
            assert spa.status_code == 200 and "WECHATIP-SPA-INDEX" in spa.text


class TestComposeSplit:
    def _text(self, name: str) -> str:
        return (PROJECT_ROOT / name).read_text(encoding="utf-8")

    @staticmethod
    def _uncommented_lines(text: str) -> list[str]:
        return [line for line in text.splitlines() if not line.lstrip().startswith("#")]

    def test_default_compose_uses_ghcr_image_without_build(self):
        lines = self._uncommented_lines(self._text("docker-compose.yml"))
        body = "\n".join(lines)
        assert "image: ${WECHATIP_IMAGE:-ghcr.io/nikoyomi/wechat-ip:latest}" in body
        assert not any(re.match(r"^\s*build\s*:", line) for line in lines), (
            "默认 docker-compose.yml 不应包含 build:（飞牛 NAS 的 compose 构建会做本地 docker build）"
        )
        assert "container_name: wechatip" in body
        assert '"8723:8723"' in body
        assert "./data:/app/data" in body

    def test_build_overlay_adds_build_context(self):
        path = PROJECT_ROOT / "docker-compose.build.yml"
        assert path.is_file()
        body = "\n".join(self._uncommented_lines(path.read_text(encoding="utf-8")))
        assert "wechatip:" in body
        assert re.search(r"^\s+build:\s*\.\s*$", body, re.MULTILINE), body
