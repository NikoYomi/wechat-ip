"""企业微信回调专用端口：只服务 GET/POST ``/api/wecom/callback``，其它路径一律 404。

- 与主应用共用同一进程/事件循环与 ``WeComCallbackService``（签名验证、加解密、
  去重、快速 200 与后台命令处理完全复用），但不会再次启动主应用的 lifespan /
  调度器 / 通知等后台任务；
- 独立 uvicorn Server 通过 ``startup(sockets=[sock])`` 启动（不安装信号处理器，
  由主应用 lifespan 统一优雅退出），主应用收到 SIGTERM 时在 finally 里
  ``shutdown`` 本服务。
"""

from __future__ import annotations

import contextlib
import logging
import socket

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
import uvicorn

from .api import handle_wecom_callback_receive, handle_wecom_callback_verify
from .config import Settings

logger = logging.getLogger("wechatip")

CALLBACK_PATH = "/api/wecom/callback"


def create_callback_app() -> FastAPI:
    """构建只暴露回调路径的应用（无登录页、无 API、无静态资源、无文档页）。"""
    app = FastAPI(
        title="WeChatIP Callback",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.api_route(CALLBACK_PATH, methods=["GET"], include_in_schema=False)
    async def callback_verify(request: Request):
        return await handle_wecom_callback_verify(request)

    @app.api_route(CALLBACK_PATH, methods=["POST"], include_in_schema=False)
    async def callback_receive(request: Request):
        return await handle_wecom_callback_receive(request)

    @app.api_route(
        "/{full_path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        include_in_schema=False,
    )
    async def callback_not_found(full_path: str) -> PlainTextResponse:
        return PlainTextResponse("not found", status_code=404)

    return app


class CallbackServerRuntime:
    """回调专用端口的 uvicorn Server 句柄（负责优雅关停）。"""

    def __init__(self, server: uvicorn.Server, sock: socket.socket, host: str, port: int) -> None:
        self.server = server
        self.sock = sock
        self.host = host
        self.port = port

    async def shutdown(self) -> None:
        await self.server.shutdown(sockets=[self.sock])
        with contextlib.suppress(OSError):
            self.sock.close()


def _bind_socket(host: str, port: int) -> socket.socket:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.listen(2048)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


async def start_callback_server(
    callback_app: FastAPI, settings: Settings
) -> CallbackServerRuntime:
    """在当前事件循环里启动回调专用端口监听；端口不可用时抛 RuntimeError。"""
    port = settings.callback_port
    host = settings.host
    if not port:
        raise RuntimeError("未配置 WECHATIP_CALLBACK_PORT")
    try:
        sock = _bind_socket(host, port)
    except OSError as exc:
        logger.error(
            "企业微信回调专用端口 %s:%s 启动失败：%s（请检查端口是否被占用或 WECHATIP_CALLBACK_PORT 配置）",
            host,
            port,
            exc,
        )
        raise RuntimeError(
            f"企业微信回调专用端口 {port} 启动失败：{exc}（请检查端口是否被占用或 WECHATIP_CALLBACK_PORT 配置）"
        ) from exc

    config = uvicorn.Config(
        callback_app,
        host=host,
        port=port,
        log_level="info",
        log_config=None,
    )
    config.load()
    server = uvicorn.Server(config)
    # uvicorn 只在 _serve() 里创建 lifespan，这里手动 startup/shutdown 需先初始化
    server.lifespan = config.lifespan_class(config)
    try:
        await server.startup(sockets=[sock])
    except BaseException:
        with contextlib.suppress(Exception):
            await server.shutdown(sockets=[sock])
        with contextlib.suppress(OSError):
            sock.close()
        raise
    logger.info(
        "企业微信回调专用端口已启动：%s:%s（只服务 %s；主端口 %s 不再处理回调）",
        host,
        port,
        CALLBACK_PATH,
        settings.port,
    )
    return CallbackServerRuntime(server, sock, host, port)
