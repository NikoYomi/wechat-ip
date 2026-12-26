"""扫码登录流程管理：生成二维码、轮询扫码/验证码/成功、保存会话。"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urljoin

from .wecom import (
    CAPTCHA_CONFIRM_SELECTOR,
    CAPTCHA_PANEL_SELECTOR,
    FRAME_PATH,
    WeComAutomation,
    _auto_accept_dialog,
    _is_logged_in_now,
    login_url,
    scrub_message,
)

logger = logging.getLogger(__name__)

_CAPTCHA_ERROR_SELECTORS = (
    ".captcha_error",
    ".receive_captcha_panel .error_tip",
    ".js_captcha_error",
    ".receive_captcha_panel [class*='error']",
)


class LoginFlowError(Exception):
    """登录流程的调用时机错误或验证码格式错误。"""


class LoginManager:
    def __init__(
        self,
        automation: WeComAutomation,
        *,
        now: Callable[[], float] = time.time,
        on_login_success: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.automation = automation
        self.settings = automation.settings
        self.now = now
        self.on_login_success = on_login_success
        self._state = "idle"
        self._qr_image: str | None = None
        self._expires_at: float | None = None
        self._message = ""
        self._context: Any = None
        self._page: Any = None
        self._poll_task: asyncio.Task[None] | None = None
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._frame_seen_at: float | None = None

    # ---------- 公开状态 ----------
    def to_public(self) -> dict[str, Any]:
        return {
            "state": self._state,
            "qr_image": self._qr_image,
            "expires_at": self._expires_at,
            "ttl": self.settings.login_qr_ttl,
            "message": self._message,
        }

    def _fail(self, message: str) -> None:
        self._state = "error"
        self._qr_image = None
        self._expires_at = None
        self._message = message

    # ---------- 流程控制 ----------
    async def start(self) -> dict[str, Any]:
        await self._teardown()
        self._state = "qr_pending"
        self._qr_image = None
        self._expires_at = None
        self._frame_seen_at = None
        self._message = "正在获取登录二维码…"
        try:
            context = await self.automation.browser.new_context()
            page = await context.new_page()
            page.on("dialog", _auto_accept_dialog)
            self._context = context
            self._page = page
            await page.goto(login_url(self.settings.wecom_origin), wait_until="domcontentloaded")
            src = await self._find_qr_src(page)
            if not src:
                raise LoginFlowError("登录页面未找到二维码（可能是页面结构变化或网络异常）")
            self._qr_image = await self._fetch_qr(context, page, src)
            self._expires_at = self.now() + self.settings.login_qr_ttl
            self._message = "请使用企业微信 App 扫码登录"
            self._spawn_poll()
        except LoginFlowError as exc:
            await self._teardown()
            self._fail(str(exc))
        except Exception as exc:  # noqa: BLE001 - 任何失败都要转成可见的错误状态
            await self._teardown()
            self._fail("获取登录二维码失败：" + scrub_message(str(exc)))
        return self.to_public()

    async def refresh(self) -> dict[str, Any]:
        if self._state == "need_captcha":
            # 正在等待短信验证码时不能刷新二维码
            return self.to_public()
        return await self.start()

    async def cancel(self) -> dict[str, Any]:
        await self._teardown()
        self._state = "idle"
        self._qr_image = None
        self._expires_at = None
        self._frame_seen_at = None
        self._message = ""
        return self.to_public()

    async def submit_captcha(self, code: str) -> dict[str, Any]:
        code = (code or "").strip()
        if not re.fullmatch(r"\d{4,8}", code):
            raise LoginFlowError("验证码应为 4–8 位数字")
        if self._state != "need_captcha" or self._page is None:
            raise LoginFlowError("当前没有等待短信验证码的登录流程")

        page = self._page
        frame = await self._captcha_frame(page)
        if frame is None:
            raise LoginFlowError("未找到短信验证码输入面板")
        try:
            await self._type_captcha(frame, code)
            confirm = frame.locator(CAPTCHA_CONFIRM_SELECTOR).first
            await confirm.click(timeout=5000)
        except Exception as exc:  # noqa: BLE001
            raise LoginFlowError("提交验证码失败：" + scrub_message(str(exc), 120)) from exc

        self._message = "正在验证验证码…"
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            await asyncio.sleep(0.4)
            if await _is_logged_in_now(page):
                await self._on_logged_in()
                return self.to_public()
            if await self._captcha_visible(page):
                detail = await self._captcha_error_text(page)
                if detail:
                    self._state = "need_captcha"
                    self._message = f"验证码未通过：{detail}"
                    return self.to_public()
                continue
            try:
                url = page.url
            except Exception:  # noqa: BLE001
                url = ""
            if "loginpage" in url:
                # 面板消失且仍在登录页：可能页面已刷新出新二维码，回到轮询
                break

        if await self._captcha_visible(page):
            self._state = "need_captcha"
            self._message = "验证码未通过，请检查后重新输入"
            return self.to_public()
        if await _is_logged_in_now(page):
            await self._on_logged_in()
            return self.to_public()
        self._state = "qr_pending"
        self._expires_at = self.now() + self.settings.login_qr_ttl
        self._message = "正在确认登录状态…"
        self._spawn_poll()
        return self.to_public()

    # ---------- 页面辅助 ----------
    async def _find_qr_src(self, page: Any) -> str | None:
        from playwright.async_api import Error as PlaywrightError

        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            for frame in page.frames:
                try:
                    img = frame.locator("img.qrcode_login_img").first
                    if await img.count() > 0:
                        src = await img.get_attribute("src")
                        if src:
                            return src
                except PlaywrightError:
                    continue
            await asyncio.sleep(0.3)
        return None

    async def _fetch_qr(self, context: Any, page: Any, src: str) -> str:
        src = src.strip()
        if src.startswith("data:"):
            return src
        absolute = urljoin(page.url or self.settings.wecom_origin + "/", src)
        response = await context.request.get(absolute, timeout=15000)
        if not response.ok:
            raise LoginFlowError(f"获取二维码图片失败（HTTP {response.status}）")
        body = await response.body()
        if not body:
            raise LoginFlowError("获取二维码图片失败（响应为空）")
        mime = (response.headers.get("content-type") or "image/png").split(";")[0].strip()
        if not mime.startswith("image/"):
            mime = "image/png"
        return f"data:{mime};base64,{base64.b64encode(body).decode('ascii')}"

    async def _type_captcha(self, frame: Any, code: str) -> None:
        from playwright.async_api import Error as PlaywrightError

        input_locator = frame.locator(
            f"{CAPTCHA_PANEL_SELECTOR} input, input.js_captcha_input, #captcha_input"
        ).first
        typed = False
        try:
            if await input_locator.count() > 0 and await input_locator.is_visible():
                await input_locator.click(timeout=3000)
                await input_locator.fill("")
                await frame.page.keyboard.type(code, delay=110)
                typed = True
        except PlaywrightError:
            typed = False
        if not typed:
            try:
                panel = frame.locator(CAPTCHA_PANEL_SELECTOR).first
                if await panel.count() > 0:
                    await panel.click(timeout=3000)
            except PlaywrightError:
                pass
            await frame.page.keyboard.type(code, delay=120)

    async def _captcha_frame(self, page: Any) -> Any | None:
        """验证码面板可能在主页面，也可能在二维码 iframe 内：两个位置都找。"""
        from playwright.async_api import Error as PlaywrightError

        for frame in page.frames:
            for selector in (CAPTCHA_PANEL_SELECTOR, CAPTCHA_CONFIRM_SELECTOR):
                try:
                    locator = frame.locator(selector).first
                    if await locator.count() > 0 and await locator.is_visible():
                        return frame
                except PlaywrightError:
                    continue
        return None

    async def _captcha_visible(self, page: Any) -> bool:
        return await self._captcha_frame(page) is not None

    async def _captcha_error_text(self, page: Any) -> str:
        from playwright.async_api import Error as PlaywrightError

        frames = list(page.frames)
        for frame in frames:
            for selector in _CAPTCHA_ERROR_SELECTORS:
                try:
                    locator = frame.locator(selector).first
                    if await locator.count() > 0 and await locator.is_visible():
                        text = (await locator.inner_text()).strip()
                        if text:
                            return scrub_message(text, 100)
                except PlaywrightError:
                    continue
        return ""

    # ---------- 轮询与收尾 ----------
    def _spawn_poll(self) -> None:
        task = asyncio.create_task(self._poll_loop())
        self._poll_task = task

    async def _poll_loop(self) -> None:
        try:
            while self._state == "qr_pending":
                page = self._page
                if page is None or page.is_closed():
                    return
                if await _is_logged_in_now(page):
                    await self._on_logged_in()
                    return
                if await self._captcha_visible(page):
                    self._state = "need_captcha"
                    self._qr_image = None
                    # 等待短信验证码期间不按二维码 TTL 计时，避免用户输验证码时被判过期
                    self._expires_at = None
                    self._message = "需要短信验证：请输入企业微信发送的验证码"
                    return
                if self._expires_at is not None and self.now() >= self._expires_at:
                    # 已扫码跳进管理后台但 SPA 尚在渲染（弱性能设备可能很慢）：
                    # 给 page_timeout 的宽限，避免刚扫完码就被判「二维码已过期」。
                    try:
                        current_url = page.url
                    except Exception:  # noqa: BLE001
                        current_url = ""
                    if FRAME_PATH in current_url and "loginpage" not in current_url:
                        if self._frame_seen_at is None:
                            self._frame_seen_at = self.now()
                        if self.now() < self._expires_at + max(1.0, self.settings.page_timeout):
                            await asyncio.sleep(0.6)
                            continue
                    self._state = "expired"
                    self._qr_image = None
                    self._message = "二维码已过期，请点击刷新"
                    return
                await asyncio.sleep(0.6)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._fail("登录状态轮询异常：" + scrub_message(str(exc)))

    async def _on_logged_in(self) -> None:
        context = self._context
        if context is None:
            return
        try:
            state = await context.storage_state()
        except Exception as exc:  # noqa: BLE001
            await self._close_runtime()
            self._fail("登录成功但读取会话失败：" + scrub_message(str(exc)))
            return
        if not state.get("cookies"):
            await self._close_runtime()
            self._fail("登录成功但未获取到会话 Cookie")
            return
        self.automation.save_session(state, event="扫码登录成功，会话已保存并开始保活")
        self._state = "success"
        self._qr_image = None
        self._expires_at = None
        self._frame_seen_at = None
        self._message = "登录成功，会话已保存并开始保活"
        await self._close_runtime()
        self._spawn_success_callback()

    def _spawn_success_callback(self) -> None:
        if self.on_login_success is None:
            return
        callback = self.on_login_success

        async def runner() -> None:
            try:
                await callback()
            except Exception as exc:  # noqa: BLE001
                logger.warning("登录成功后的自动任务失败: %s", scrub_message(str(exc)))
                self.automation.db.add_event(
                    "warning",
                    "system",
                    "登录后的自动检测/更新未完成：" + scrub_message(str(exc), 150),
                )

        task = asyncio.create_task(runner())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _close_runtime(self) -> None:
        task, self._poll_task = self._poll_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        context, self._context = self._context, None
        self._page = None
        if context is not None:
            with contextlib.suppress(Exception):
                await context.close()

    async def _teardown(self) -> None:
        await self._close_runtime()

    async def shutdown(self) -> None:
        await self._teardown()
        for task in list(self._bg_tasks):
            task.cancel()
        self._bg_tasks.clear()
