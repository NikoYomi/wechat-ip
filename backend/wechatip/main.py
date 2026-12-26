"""FastAPI 应用入口：组装依赖、生命周期、静态资源托管。"""

from __future__ import annotations

import contextlib
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import router as api_router
from .browser import BrowserManager
from .config import Settings
from .db import Database
from .ip_service import IpDetector
from .login import LoginManager
from .scheduler import BusyError, Scheduler
from .session import SessionStore
from .wecom import WeComAutomation

logger = logging.getLogger("wechatip")


def create_app(
    settings: Settings | None = None,
    *,
    detector: IpDetector | None = None,
    automation=None,
    login_manager=None,
    start_scheduler: bool | None = None,
) -> FastAPI:
    """构造应用。

    参数注入用于测试：detector / automation / login_manager 均可替换为内存替身。
    """
    settings = settings or Settings.from_env()
    should_start = settings.scheduler_enabled if start_scheduler is None else start_scheduler

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        db = Database(settings.db_path)
        session = SessionStore(settings.session_path)
        current_session_status = db.get_kv("session_status")
        if session.exists():
            if current_session_status in (None, "none"):
                db.set_kv("session_status", "unknown")
        elif current_session_status in ("valid", "unknown", "expired"):
            # 会话文件已被删除（例如手动清理）：回到未登录状态
            db.set_kv("session_status", "none")

        browser = BrowserManager(
            headless=settings.headless,
            user_agent=settings.user_agent,
            executable_path=settings.browser_executable,
        )
        actual_automation = automation or WeComAutomation(browser, settings, session, db)

        async def on_login_success() -> None:
            scheduler_ref = getattr(app.state, "scheduler", None)
            if scheduler_ref is None:
                return
            try:
                # 默认遵循 auto_update 设置：开启时自动同步，关闭时只检测
                await scheduler_ref.run_ip_check()
            except BusyError:
                pass

        actual_login = login_manager or LoginManager(
            actual_automation, on_login_success=on_login_success
        )
        scheduler = Scheduler(
            db,
            detector or IpDetector(settings.ip_sources, settings.source_timeout),
            actual_automation,
            settings,
        )

        app.state.settings = settings
        app.state.db = db
        app.state.session = session
        app.state.browser = browser
        app.state.automation = actual_automation
        app.state.login = actual_login
        app.state.scheduler = scheduler
        app.state.started_at = time.time()

        if should_start:
            scheduler.start()
            db.add_event("info", "system", "WeChatIP 已启动，后台检测与保活已开始")
        try:
            yield
        finally:
            await scheduler.stop()
            shutdown = getattr(actual_login, "shutdown", None)
            if shutdown is not None:
                with contextlib.suppress(Exception):
                    await shutdown()
            await browser.close()
            db.close()

    app = FastAPI(
        title="WeChatIP",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.include_router(api_router)

    @app.api_route(
        "/api/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    async def api_not_found(path: str) -> JSONResponse:
        return JSONResponse({"detail": "接口不存在"}, status_code=404)

    static_dir = Path(settings.static_dir)
    index_file = static_dir / "index.html"
    if index_file.is_file():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
        resolved_root = static_dir.resolve()

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path:
                candidate = (static_dir / full_path).resolve()
                try:
                    inside = candidate.is_relative_to(resolved_root)
                except ValueError:
                    inside = False
                if inside and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(index_file)
    else:

        @app.get("/", include_in_schema=False)
        async def root() -> JSONResponse:
            return JSONResponse(
                {
                    "name": "WeChatIP",
                    "message": "前端尚未构建（web/dist 不存在）。API 可用，健康检查：/api/health",
                }
            )

    return app


app = create_app()


def main() -> None:
    import uvicorn

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = Settings.from_env()
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
