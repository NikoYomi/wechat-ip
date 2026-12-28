"""FastAPI 应用入口：组装依赖、生命周期、静态资源托管。"""

from __future__ import annotations

import contextlib
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import router as api_router
from .app_names import AppNameService
from .auth import COOKIE_NAME, AuthService
from .browser import BrowserManager
from .callback import WeComCallbackService
from .callback_app import create_callback_app, start_callback_server
from .config import Settings
from .db import Database
from .ip_service import IpDetector
from .login import LoginManager
from .notify import NotifyCoordinator
from .scheduler import BusyError, Scheduler
from .session import SessionStore
from .version import VersionChecker, get_version
from .wecom import WeComAutomation

logger = logging.getLogger("wechatip")


def create_app(
    settings: Settings | None = None,
    *,
    detector: IpDetector | None = None,
    automation=None,
    login_manager=None,
    notifier=None,
    notify_poll_interval: float = 0.5,
    version_checker: VersionChecker | None = None,
    auth_clock=None,
    start_scheduler: bool | None = None,
) -> FastAPI:
    """构造应用。

    参数注入用于测试：detector / automation / login_manager 均可替换为内存替身。
    """
    settings = settings or Settings.from_env()
    should_start = settings.scheduler_enabled if start_scheduler is None else start_scheduler
    callback_app = create_callback_app() if settings.callback_port else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        db = Database(settings.db_path)
        # 网页登录鉴权：首次启动时用初始密码（WECHATIP_PASSWORD 或默认 admin123456）生成哈希
        auth = AuthService(settings, db, now=auth_clock or time.time)
        auth.ensure_initialized()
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
            notify_ref = getattr(app.state, "notify", None)
            if notify_ref is not None:
                # 清除「主动退出」静默与推送次数上限标记
                notify_ref.handle_login_success()
            scheduler_ref = getattr(app.state, "scheduler", None)
            if scheduler_ref is not None:
                try:
                    # 默认遵循 auto_update 设置：开启时自动同步，关闭时只检测
                    await scheduler_ref.run_ip_check()
                except BusyError:
                    pass
            # 登录成功后回填名称为空的应用（在 IP 检查之后执行，避免弱性能设备并发压垮）
            name_service = getattr(app.state, "app_names", None)
            if name_service is not None:
                name_service.schedule(None, source="login")

        actual_login = login_manager or LoginManager(
            actual_automation, on_login_success=on_login_success
        )
        scheduler = Scheduler(
            db,
            detector or IpDetector(settings.ip_sources, settings.source_timeout),
            actual_automation,
            settings,
        )
        notify = NotifyCoordinator(
            settings,
            db,
            session,
            scheduler,
            actual_login,
            notifier=notifier,
            poll_interval=notify_poll_interval,
        )
        scheduler.on_session_invalid = notify.handle_session_invalid
        scheduler.on_ip_updated = notify.handle_ip_updated
        scheduler.on_user_config_required = notify.handle_user_config_required
        app_names = AppNameService(
            db,
            session,
            actual_automation,
            delay=settings.app_name_delay,
            busy_check=lambda: scheduler.busy,
        )
        wecom_callback = WeComCallbackService(db, notify, actual_login, scheduler=scheduler)
        checker = version_checker or VersionChecker(
            current_version=get_version(),
            update_url=settings.update_url or None,
            github_token=settings.github_token,
            ghcr_api_origin=settings.ghcr_api_origin,
            ghcr_repository=settings.ghcr_repository,
        )

        app.state.settings = settings
        app.state.db = db
        app.state.auth = auth
        app.state.session = session
        app.state.browser = browser
        app.state.automation = actual_automation
        app.state.login = actual_login
        app.state.scheduler = scheduler
        app.state.notify = notify
        app.state.wecom_callback = wecom_callback
        app.state.callback_app = callback_app
        app.state.app_names = app_names
        app.state.version_checker = checker
        app.state.started_at = time.time()
        if callback_app is not None:
            # 回调专用端口只复用回调服务，不重复启动调度器/通知等后台任务
            callback_app.state.wecom_callback = wecom_callback

        if should_start:
            scheduler.start()
            db.add_event("info", "system", "WeChatIP 已启动，后台检测与保活已开始")
        # 启动时检查会话：未登录/已过期且启用了通知 → 自动推送登录二维码
        await notify.startup()
        # 启动后回填名称为空的应用（未登录/已失效时只记录原因，不开浏览器）
        app_names.schedule(None, source="startup")
        callback_runtime = None
        try:
            if callback_app is not None:
                callback_runtime = await start_callback_server(callback_app, settings)
            yield
        finally:
            if callback_runtime is not None:
                with contextlib.suppress(Exception):
                    await callback_runtime.shutdown()
            with contextlib.suppress(Exception):
                await wecom_callback.shutdown()
            with contextlib.suppress(Exception):
                await app_names.shutdown()
            with contextlib.suppress(Exception):
                await notify.shutdown()
            await scheduler.stop()
            shutdown = getattr(actual_login, "shutdown", None)
            if shutdown is not None:
                with contextlib.suppress(Exception):
                    await shutdown()
            await browser.close()
            db.close()

    app = FastAPI(
        title="WeChatIP",
        version=get_version(),
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.state.settings = settings
    app.include_router(api_router)

    def _is_public_path(path: str) -> bool:
        """无需登录即可访问：健康检查、/api/auth/*、企业微信回调与静态前端资源。"""
        if path == "/api/health":
            return True
        if path.startswith("/api/auth/"):
            return True
        if path == "/api/wecom/callback":
            # 企业微信服务器回调：不能要求网页登录 Cookie，按回调签名/加解密校验身份
            return True
        return not path.startswith("/api/")

    @app.middleware("http")
    async def require_auth(request, call_next):
        """除公开路径外，所有 /api/* 都需要有效登录会话，否则 401 JSON。

        非 /api 页面由前端 SPA 守卫处理（未登录时显示登录页）；/api/auth/logout 与
        /api/auth/password 在各自路由内校验会话。
        """
        path = request.url.path
        if _is_public_path(path):
            return await call_next(request)
        auth = getattr(app.state, "auth", None)
        token = request.cookies.get(COOKIE_NAME)
        info = auth.validate_token(token) if auth is not None else None
        if info is None:
            response = JSONResponse(
                {"detail": "未登录或登录已过期，请重新登录"}, status_code=401
            )
            response.headers["WWW-Authenticate"] = "Cookie"
            if token:
                response.delete_cookie(COOKIE_NAME, path="/")
            return response
        request.state.username = info[0]
        return await call_next(request)

    @app.middleware("http")
    async def capture_site_origin(request, call_next):
        """记住浏览器访问本站时使用的地址，通知消息里的链接在未配置站点地址时用它。"""
        response = await call_next(request)
        try:
            host = request.headers.get("x-forwarded-host") or request.headers.get("host")
            scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
            if host and scheme in ("http", "https"):
                origin = f"{scheme}://{host}".rstrip("/")
                if origin != getattr(app.state, "site_origin_hint", None):
                    db = getattr(app.state, "db", None)
                    if db is not None:
                        app.state.site_origin_hint = origin
                        db.set_kv("site_origin_hint", origin)
        except Exception:  # noqa: BLE001 - 记录来源失败不影响请求
            logger.debug("记录站点地址失败", exc_info=True)
        return response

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

        @app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
        async def favicon_ico() -> FileResponse:
            """真实的 /favicon.ico（多尺寸 ICO，image/x-icon）；缺失时 404 而不是 SPA HTML。"""
            ico_file = static_dir / "favicon.ico"
            if not ico_file.is_file():
                raise HTTPException(status_code=404, detail="资源不存在")
            return FileResponse(ico_file, media_type="image/x-icon")

        @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path:
                candidate = (static_dir / full_path).resolve()
                try:
                    inside = candidate.is_relative_to(resolved_root)
                except ValueError:
                    inside = False
                if inside and candidate.is_file():
                    if candidate.suffix.lower() == ".ico":
                        # 明确返回 image/x-icon（不同系统的 mimetypes 对 .ico 的映射不一致）
                        return FileResponse(candidate, media_type="image/x-icon")
                    return FileResponse(candidate)
                # 带扩展名的静态资源路径（/favicon.ico、/favicon.svg、/robots.txt 等）
                # 不存在时返回 404，绝不落到 SPA 兜底返回 index.html。
                if Path(full_path).suffix:
                    raise HTTPException(status_code=404, detail="资源不存在")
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


# 作为模块导入（如 `uvicorn wechatip.main:app`）时提供应用对象；以脚本
# `python -m wechatip.main` 运行时由 main() 自行解析配置并输出清晰的启动错误日志。
app: FastAPI | None = None if __name__ == "__main__" else create_app()


def main() -> None:
    import uvicorn

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx 在 INFO 级别会打印包含查询串的完整 URL（gettoken 的 corpsecret 在查询串里），
    # 这类日志必须压到 WARNING 以上，避免 Secret 出现在容器日志里。
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        logger.error("启动配置错误：%s", exc)
        raise SystemExit(2) from None
    app = create_app(settings)
    if settings.callback_port:
        logger.info(
            "启动端口：主端口 %s（Web 界面/API），回调专用端口 %s（只服务 /api/wecom/callback）",
            settings.port,
            settings.callback_port,
        )
    else:
        logger.info("启动端口：主端口 %s（未启用回调专用端口）", settings.port)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
