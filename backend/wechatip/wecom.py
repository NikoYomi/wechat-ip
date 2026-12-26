"""企业微信管理后台自动化：会话校验/保活、更新应用「企业可信IP」。

所有选择器来自对 DynamicWeChat 插件实际运行记录的整理（见设计文档），
流程已重新设计：保存后重新打开弹窗回读校验，而不是只看点击成功。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .browser import BrowserManager
from .config import Settings
from .db import Database
from .ip_service import join_trusted_ips, merge_trusted_ips, parse_ipv4s
from .session import SessionStore

logger = logging.getLogger(__name__)

LOGIN_PATH = "/wework_admin/loginpage_wx?from=myhome"
FRAME_PATH = "/wework_admin/frame"

# 登录成功后的页面特征：登录页 URL 含 loginpage，成功进入 frame 页后出现这些元素之一。
LOGIN_SUCCESS_SELECTORS: tuple[str, ...] = (
    ".frame_nav",
    ".frame_nav_item_title",
    "#_hmt_click",
    ".index_colLeft",
    ".index_info",
    ".js_show_ipConfig_dialog a._mod_card_operationLink",
)

# 应用详情页「企业可信IP」的「配置」入口（参考插件已验证的 XPath）。
CONFIG_LINK_XPATH = (
    "//div[contains(@class,'js_show_ipConfig_dialog')]"
    "//a[contains(@class,'_mod_card_operationLink') and normalize-space(text())='配置']"
)
TEXTAREA_SELECTOR = "textarea.js_ipConfig_textarea"
CONFIRM_SELECTOR = ".js_ipConfig_confirmBtn"
CANCEL_SELECTOR = ".js_ipConfig_cancelBtn"
CAPTCHA_PANEL_SELECTOR = ".receive_captcha_panel"
CAPTCHA_CONFIRM_SELECTOR = ".confirm_btn"

# 页面上可能出现的错误提示容器（用于把保存失败原因反馈给用户）。
_ERROR_TEXT_SELECTORS: tuple[str, ...] = (
    ".ip_config_dialog .error_tip",
    ".js_ipConfig_dialog .error_tip",
    ".dialog_error_tip",
    ".error_tip",
    "[class*='error_tip']",
    "[class*='errorTip']",
    "[class*='toast']",
    "[class*='Toast']",
    ".weui_desktop_dialog .dialog_note",
)


def login_url(origin: str) -> str:
    return f"{origin}{LOGIN_PATH}"


def frame_url(origin: str) -> str:
    return f"{origin}{FRAME_PATH}"


def app_admin_url(origin: str, app_id: str) -> str:
    return f"{origin}{FRAME_PATH}#apps/modApiApp/{app_id}"


def scrub_message(text: str, limit: int = 300) -> str:
    """把异常文本压缩成可展示给用户的简短消息（不包含任何会话数据）。"""
    cleaned = " ".join(str(text).split())
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1] + "…"
    return cleaned


class SessionExpiredError(Exception):
    """本地没有可用会话，或企业微信后台判定登录已失效。"""


class UpdateFlowError(Exception):
    """更新可信 IP 流程中的可预期失败（附带中文原因）。"""


@dataclass
class UpdateResult:
    ok: bool
    message: str
    changed: bool = False


def _auto_accept_dialog(dialog: Any) -> None:
    try:
        asyncio.get_running_loop().create_task(dialog.accept())
    except Exception:  # noqa: BLE001 - 对话框处理失败不影响主流程
        pass


async def _is_logged_in_now(page: Any) -> bool:
    """当前页面是否已处于登录后的管理后台。"""
    from playwright.async_api import Error as PlaywrightError

    try:
        url = page.url
    except PlaywrightError:
        return False
    if "loginpage" in url or f"{FRAME_PATH}" not in url:
        return False
    for selector in LOGIN_SUCCESS_SELECTORS:
        try:
            locator = page.locator(selector).first
            if await locator.count() > 0 and await locator.is_visible():
                return True
        except PlaywrightError:
            continue
    return False


async def wait_logged_in(page: Any, timeout_ms: int = 8000) -> bool:
    """等待页面进入登录后的管理后台；被重定向回登录页则立即返回 False。"""
    deadline = time.monotonic() + timeout_ms / 1000
    while True:
        if await _is_logged_in_now(page):
            return True
        try:
            url = page.url
        except Exception:  # noqa: BLE001
            url = ""
        if "loginpage" in url:
            return False
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(0.25)


class WeComAutomation:
    def __init__(
        self,
        browser: BrowserManager,
        settings: Settings,
        session: SessionStore,
        db: Database,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.browser = browser
        self.settings = settings
        self.session = session
        self.db = db
        self.now = now

    # ---------- 会话状态 ----------
    def save_session(self, storage_state: dict[str, Any], *, event: str | None = None) -> None:
        self.session.save(storage_state)
        ts = self.now()
        self.db.set_kv("session_updated_at", ts)
        self.db.set_kv("session_checked_at", ts)
        self.db.set_kv("session_keepalive_at", ts)
        self.db.set_kv("session_status", "valid")
        if event:
            self.db.add_event("success", "login", event, ts=ts)

    def mark_expired(self) -> None:
        prev = self.db.get_kv("session_status")
        self.db.set_kv("session_status", "expired")
        if prev != "expired":
            self.db.add_event("error", "login", "登录已失效，请重新扫码登录", ts=self.now())

    def clear_session(self) -> None:
        self.session.delete()
        self.db.set_kv("session_status", "none")
        self.db.add_event("info", "login", "已退出登录，本地会话已清除", ts=self.now())

    # ---------- 会话校验 / 保活 ----------
    async def check_session(self, storage_state: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
        from playwright.async_api import Error as PlaywrightError

        context = await self.browser.new_context(storage_state=storage_state)
        try:
            page = await context.new_page()
            page.on("dialog", _auto_accept_dialog)
            try:
                await page.goto(frame_url(self.settings.wecom_origin), wait_until="domcontentloaded")
            except PlaywrightError as exc:
                logger.debug("打开管理后台失败: %s", scrub_message(str(exc)))
                return False, None
            if not await wait_logged_in(page, timeout_ms=8000):
                return False, None
            try:
                state = await context.storage_state()
            except PlaywrightError:
                return False, None
            if not state.get("cookies"):
                return False, None
            return True, state
        finally:
            try:
                await context.close()
            except Exception:  # noqa: BLE001
                pass

    async def keepalive(self) -> bool:
        """访问管理后台维持会话；有效则把（可能已轮换的）cookie 重新落盘。"""
        storage_state = self.session.load()
        if storage_state is None:
            self.db.set_kv("session_status", "none")
            return False
        ok, new_state = await self.check_session(storage_state)
        ts = self.now()
        self.db.set_kv("session_checked_at", ts)
        if ok and new_state is not None:
            prev = self.db.get_kv("session_status")
            self.save_session(new_state)
            if prev not in ("valid", None):
                self.db.add_event("success", "login", "会话重新校验有效，保活已恢复", ts=ts)
            return True
        self.mark_expired()
        return False

    # ---------- 更新应用可信 IP ----------
    async def _visible_error_text(self, page: Any) -> str:
        from playwright.async_api import Error as PlaywrightError

        for selector in _ERROR_TEXT_SELECTORS:
            try:
                locator = page.locator(selector)
                count = min(await locator.count(), 5)
                for index in range(count):
                    item = locator.nth(index)
                    if await item.is_visible():
                        text = (await item.inner_text()).strip()
                        if text:
                            return scrub_message(text, 120)
            except PlaywrightError:
                continue
        return ""

    async def _click_config_link(self, page: Any) -> None:
        from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

        link = page.locator(CONFIG_LINK_XPATH).first
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                await link.wait_for(state="visible", timeout=500)
                await link.click()
                return
            except PlaywrightTimeoutError:
                pass
            except PlaywrightError:
                pass
            # 页面明确提示应用不存在/无权限时快速失败，不必等满超时
            try:
                body_text = (await page.locator("body").inner_text(timeout=500)).strip()
            except PlaywrightError:
                body_text = ""
            for keyword in ("应用不存在", "不存在", "没有权限", "无权限", "已被禁用"):
                if keyword in body_text:
                    raise UpdateFlowError(
                        f"应用页面提示「{keyword}」，无法配置可信 IP：请确认应用 ID 正确且账号有管理权限"
                    )
            await asyncio.sleep(0.3)

        # 兜底：在「企业可信IP」相关卡片内找文本为「配置」的链接
        try:
            title = page.get_by_text("企业可信IP", exact=False).first
            if await title.count() > 0:
                fallback = title.locator(
                    "xpath=ancestor::*[.//a[normalize-space(text())='配置']][1]"
                    "//a[normalize-space(text())='配置']"
                ).first
                if await fallback.count() > 0:
                    await fallback.click(timeout=5000)
                    return
        except PlaywrightError:
            pass
        raise UpdateFlowError(
            "未找到「企业可信IP」的配置入口：请确认应用 ID 正确、账号有管理权限且页面结构未变化"
        )

    async def _open_ip_config_dialog(self, page: Any) -> Any:
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError

        await self._click_config_link(page)
        textarea = page.locator(TEXTAREA_SELECTOR).first
        try:
            await textarea.wait_for(state="visible", timeout=8000)
        except PlaywrightTimeoutError as exc:
            raise UpdateFlowError("点击「配置」后未出现可信 IP 编辑框") from exc
        return textarea

    async def _close_dialog_quietly(self, page: Any) -> None:
        from playwright.async_api import Error as PlaywrightError

        try:
            cancel = page.locator(CANCEL_SELECTOR).first
            if await cancel.count() > 0 and await cancel.is_visible():
                await cancel.click(timeout=2000)
                return
        except PlaywrightError:
            pass
        try:
            await page.keyboard.press("Escape")
        except PlaywrightError:
            pass

    async def update_app(self, app_id: str, ips: list[str]) -> UpdateResult:
        """把 ips 合并进应用已有可信 IP 并确认保存结果。"""
        from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

        storage_state = self.session.load()
        if storage_state is None:
            raise SessionExpiredError("尚未登录企业微信管理后台")

        context = await self.browser.new_context(storage_state=storage_state)
        try:
            page = await context.new_page()
            page.on("dialog", _auto_accept_dialog)
            try:
                await page.goto(
                    app_admin_url(self.settings.wecom_origin, app_id),
                    wait_until="domcontentloaded",
                )
            except PlaywrightError as exc:
                return UpdateResult(False, "打开应用管理页失败：" + scrub_message(str(exc), 120))

            if not await wait_logged_in(page, timeout_ms=8000):
                try:
                    url = page.url
                except Exception:  # noqa: BLE001
                    url = ""
                if "loginpage" in url or not url:
                    self.mark_expired()
                    raise SessionExpiredError("登录已失效，请重新扫码登录")
                return UpdateResult(False, "应用页面未进入管理后台（可能被重定向或加载超时）")

            # 页面加载过程中企业微信可能轮换 cookie：及时落盘
            try:
                fresh_state = await context.storage_state()
                if fresh_state.get("cookies"):
                    self.save_session(fresh_state)
            except PlaywrightError:
                pass

            try:
                textarea = await self._open_ip_config_dialog(page)
                existing_text = await textarea.input_value()
                existing_ips = parse_ipv4s(existing_text)
                merged = merge_trusted_ips(
                    existing_text, ips, self.settings.trusted_ip_limit
                )
                if merged == existing_ips:
                    await self._close_dialog_quietly(page)
                    return UpdateResult(
                        True,
                        f"可信 IP 已包含当前 IP，无需修改（共 {len(existing_ips)} 个）",
                        changed=False,
                    )

                await textarea.fill(
                    join_trusted_ips(merged, self.settings.trusted_ip_separator)
                )
                confirm = page.locator(CONFIRM_SELECTOR).first
                if await confirm.count() == 0:
                    await self._close_dialog_quietly(page)
                    return UpdateResult(False, "未找到「确定」按钮，无法保存可信 IP")
                await confirm.click()

                try:
                    await textarea.wait_for(state="hidden", timeout=8000)
                except PlaywrightTimeoutError:
                    detail = await self._visible_error_text(page)
                    suffix = f"：{detail}" if detail else "（可能被页面校验拦截）"
                    return UpdateResult(False, "保存后配置弹窗未关闭" + suffix)

                # 确认保存成功：重新打开弹窗回读
                try:
                    textarea_again = await self._open_ip_config_dialog(page)
                    after_text = await textarea_again.input_value()
                except UpdateFlowError:
                    return UpdateResult(False, "保存后无法重新打开配置弹窗，无法确认保存结果")
                after_ips = parse_ipv4s(after_text)
                missing = [ip for ip in merged if ip not in after_ips]
                if missing:
                    await self._close_dialog_quietly(page)
                    current = "、".join(after_ips) if after_ips else "空"
                    return UpdateResult(
                        False,
                        f"保存后回读校验失败：缺少 {'、'.join(missing)}（当前可信 IP：{current}）",
                    )
                await self._close_dialog_quietly(page)
                return UpdateResult(
                    True,
                    f"可信 IP 已更新：{join_trusted_ips(after_ips, '、')}",
                    changed=True,
                )
            except UpdateFlowError as exc:
                return UpdateResult(False, str(exc))
            except PlaywrightTimeoutError as exc:
                return UpdateResult(False, "操作超时：" + scrub_message(str(exc), 120))
            except PlaywrightError as exc:
                return UpdateResult(False, "浏览器操作失败：" + scrub_message(str(exc), 120))
        finally:
            try:
                await context.close()
            except Exception:  # noqa: BLE001
                pass
