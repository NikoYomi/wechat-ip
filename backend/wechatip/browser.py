"""Playwright 浏览器实例的懒启动与复用。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)

_LAUNCH_ARGS = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-sync",
    "--mute-audio",
    "--no-first-run",
    "--lang=zh-CN",
]


class BrowserManager:
    """整个进程共用一个无头 Chromium 实例，任务间通过独立 context 隔离。"""

    def __init__(
        self,
        headless: bool = True,
        user_agent: str | None = None,
        executable_path: str | None = None,
    ) -> None:
        self.headless = headless
        self.user_agent = user_agent
        self.executable_path = executable_path
        self._playwright: Any = None
        self._browser: Any = None
        self._lock = asyncio.Lock()

    async def browser(self) -> Any:
        if self._browser is not None and self._browser.is_connected():
            return self._browser
        async with self._lock:
            if self._browser is not None and self._browser.is_connected():
                return self._browser
            from playwright.async_api import async_playwright

            if self._playwright is None:
                self._playwright = await async_playwright().start()
            launch_kwargs: dict[str, Any] = {"headless": self.headless, "args": _LAUNCH_ARGS}
            if self.executable_path:
                launch_kwargs["executable_path"] = self.executable_path
            self._browser = await self._playwright.chromium.launch(**launch_kwargs)
            logger.info("Chromium 已启动（headless=%s）", self.headless)
            return self._browser

    async def new_context(self, storage_state: dict[str, Any] | None = None, **overrides: Any) -> Any:
        browser = await self.browser()
        options: dict[str, Any] = {
            "viewport": {"width": 1366, "height": 900},
            "locale": "zh-CN",
            "timezone_id": "Asia/Shanghai",
        }
        if self.user_agent:
            options["user_agent"] = self.user_agent
        if storage_state is not None:
            options["storage_state"] = storage_state
        options.update(overrides)
        context = await browser.new_context(**options)
        context.set_default_timeout(10_000)
        context.set_default_navigation_timeout(25_000)
        return context

    async def close(self) -> None:
        async with self._lock:
            browser, self._browser = self._browser, None
            playwright, self._playwright = self._playwright, None
        if browser is not None:
            try:
                await browser.close()
            except Exception:  # noqa: BLE001 - 关闭阶段的错误只记调试日志
                logger.debug("关闭 Chromium 失败", exc_info=True)
        if playwright is not None:
            try:
                await playwright.stop()
            except Exception:  # noqa: BLE001
                logger.debug("停止 Playwright 失败", exc_info=True)
