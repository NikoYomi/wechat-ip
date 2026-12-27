"""企业微信管理后台自动化：会话校验/保活、更新应用「企业可信IP」。

所有选择器来自对 DynamicWeChat 插件实际运行记录的整理（见设计文档），
流程已重新设计：保存后重新打开弹窗回读校验，而不是只看点击成功。

弱性能 NAS（如 Celeron J1900）上企业微信管理后台 SPA 渲染很慢：
- 页面就绪判定结合 URL（/wework_admin/frame 且非 loginpage）+ 关键选择器/正文文字，
  轮询到即继续，不等满；
- 页面等待预算默认 45 秒（WECHATIP_PAGE_TIMEOUT），更新应用时超时自动重试一次；
- 单个页面动作（配置入口 / 编辑框 / 保存后弹窗关闭）默认 15 秒（WECHATIP_ACTION_TIMEOUT）；
- 失败消息附带诊断：当前 URL（host+path#hash，去掉 query）、页面标题、正文前 80 字摘要。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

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
    "#_hct_click",
    "_hmt_click",
    ".index_colLeft",
    ".index_info",
    ".js_show_ipConfig_dialog",
    ".js_show_ipConfig_dialog a._mod_card_operationLink",
    "[class*='frame_nav']",
)

# 判定「已进入登录后的管理后台（frame 页）」的可见选择器（比成功选择器更宽）。
FRAME_READY_SELECTORS: tuple[str, ...] = (
    ".frame_nav",
    ".frame_nav_item_title",
    "#_hmt_click",
    "#_hct_click",
    ".index_colLeft",
    ".index_info",
    "[class*='frame_nav']",
)

# 正文兜底关键字：选择器改版时仍能判定页面已渲染出后台内容。
FRAME_BODY_HINTS: tuple[str, ...] = (
    "企业可信IP",
    "企业可信 IP",
    "应用管理",
    "我的企业",
    "通讯录",
    "工作台",
)
APP_BODY_HINTS: tuple[str, ...] = ("企业可信IP", "企业可信 IP", "可信IP")
APP_ERROR_HINTS: tuple[str, ...] = ("应用不存在", "没有权限", "无权限", "已被禁用")

# 应用详情页里的应用名称（不同版本页面结构可能不同，多个候选依次尝试；
# 取不到时返回 None，由用户手动命名）。
APP_NAME_SELECTORS: tuple[str, ...] = (
    ".js_appName",
    ".app_name",
    ".app-name",
    ".app_detail_name",
    ".app-detail-name",
    "[class*='appName']",
    "[class*='app_name']",
)
APP_NAME_MAX_LEN = 64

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


def clean_app_name(text: Any) -> str:
    """规范化从页面读到的应用名称：压空白、去首尾引号、限长，空则返回空串。"""
    cleaned = " ".join(str(text or "").split()).strip("\"'“”‘’")
    if not cleaned:
        return ""
    return cleaned[:APP_NAME_MAX_LEN]


class SessionExpiredError(Exception):
    """本地没有可用会话，或企业微信后台判定登录已失效。"""


class SessionCheckInconclusive(Exception):
    """会话校验因页面加载超时等不确定原因未完成：不判定失效、不触发登录通知。"""


class UpdateFlowError(Exception):
    """更新可信 IP 流程中的可预期失败（附带中文原因）。"""


@dataclass
class UpdateResult:
    ok: bool
    message: str
    changed: bool = False


@dataclass
class SessionCheckOutcome:
    status: str  # "valid" | "expired" | "timeout"
    state: dict[str, Any] | None = None
    detail: str = ""


def _auto_accept_dialog(dialog: Any) -> None:
    try:
        asyncio.get_running_loop().create_task(dialog.accept())
    except Exception:  # noqa: BLE001 - 对话框处理失败不影响主流程
        pass


def url_diag(url: str | None) -> str:
    """页面地址摘要：host+path#hash（去掉 query，避免把任何查询参数带进消息/日志）。"""
    if not url:
        return "空"
    try:
        parsed = urlparse(url)
        host_path = f"{parsed.netloc}{parsed.path}"
        if parsed.fragment:
            fragment = parsed.fragment.split("?", 1)[0]
            host_path += "#" + fragment[:80]
        return scrub_message(host_path, 140)
    except ValueError:
        return scrub_message(str(url).split("?", 1)[0], 140)


async def page_diag(page: Any) -> str:
    """失败诊断：URL（去 query）+ 标题 + 正文前 80 字摘要；不包含 Cookie/Token。"""
    from playwright.async_api import Error as PlaywrightError

    try:
        url = page.url
    except Exception:  # noqa: BLE001
        url = ""
    title = ""
    try:
        title = scrub_message(await page.title(), 60)
    except Exception:  # noqa: BLE001
        pass
    body = ""
    try:
        body = scrub_message(await page.locator("body").inner_text(timeout=800), 80)
    except Exception:  # noqa: BLE001
        pass
    return f"URL={url_diag(url)}；标题={title or '空'}；正文={body or '空'}"


async def _is_logged_in_now(page: Any) -> bool:
    """当前页面是否已处于登录后的管理后台（选择器 + 正文文字兜底）。"""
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
    try:
        text = await page.locator("body").inner_text(timeout=300)
    except PlaywrightError:
        return False
    return any(keyword in text for keyword in FRAME_BODY_HINTS)


async def _inspect_page_state(page: Any, *, want: str = "frame") -> str:
    """返回 ready / login_required / loading。

    - 被重定向到登录页（URL 含 loginpage）→ login_required；
    - URL 不在 /wework_admin/frame → loading；
    - body 尚无文字（SPA 未渲染）→ loading；
    - want="app"：出现「企业可信IP」等文字、可见的配置入口/卡片，或应用不存在/无权限提示 → ready；
    - want="frame"：后台框架选择器可见，或正文出现后台常见文字 → ready。
    """
    from playwright.async_api import Error as PlaywrightError

    try:
        url = page.url
    except PlaywrightError:
        return "loading"
    if not url:
        return "loading"
    if "loginpage" in url:
        return "login_required"
    if FRAME_PATH not in url:
        return "loading"
    try:
        body_text = await page.locator("body").inner_text(timeout=700)
    except PlaywrightError:
        return "loading"
    if not body_text or not body_text.strip():
        return "loading"

    if want == "app":
        if any(keyword in body_text for keyword in APP_ERROR_HINTS):
            return "ready"  # 后续入口查找会快速给出「应用不存在/无权限」的明确错误
        for keyword in APP_BODY_HINTS:
            if keyword in body_text:
                return "ready"
        try:
            link = page.locator(CONFIG_LINK_XPATH).first
            if await link.count() > 0 and await link.is_visible():
                return "ready"
            card = page.locator(".js_show_ipConfig_dialog").first
            if await card.count() > 0 and await card.is_visible():
                return "ready"
        except PlaywrightError:
            pass
        return "loading"

    for selector in FRAME_READY_SELECTORS:
        try:
            locator = page.locator(selector).first
            if await locator.count() > 0 and await locator.is_visible():
                return "ready"
        except PlaywrightError:
            continue
    if any(keyword in body_text for keyword in FRAME_BODY_HINTS):
        return "ready"
    return "loading"


async def wait_page_ready(
    page: Any,
    *,
    want: str = "frame",
    timeout_ms: int = 45000,
    poll_interval: float = 0.35,
) -> str:
    """轮询等待页面就绪，一出现立即返回；返回 ready / login_required / timeout。"""
    deadline = time.monotonic() + max(0.0, timeout_ms / 1000)
    while True:
        state = await _inspect_page_state(page, want=want)
        if state in ("ready", "login_required"):
            return state
        if time.monotonic() >= deadline:
            return "timeout"
        await asyncio.sleep(poll_interval)


async def wait_logged_in(page: Any, timeout_ms: int = 45000) -> bool:
    """等待页面进入登录后的管理后台；被重定向回登录页则立即返回 False。"""
    return await wait_page_ready(page, want="frame", timeout_ms=timeout_ms) == "ready"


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

    @property
    def page_timeout_ms(self) -> int:
        return int(max(1.0, self.settings.page_timeout) * 1000)

    @property
    def action_timeout_ms(self) -> int:
        return int(max(0.5, self.settings.action_timeout) * 1000)

    # ---------- 会话状态 ----------
    def save_session(self, storage_state: dict[str, Any], *, event: str | None = None) -> None:
        self.session.save(storage_state)
        ts = self.now()
        self.db.set_kv("session_updated_at", ts)
        self.db.set_kv("session_checked_at", ts)
        self.db.set_kv("session_keepalive_at", ts)
        self.db.set_kv("session_status", "valid")
        self.db.set_kv("session_check_error", None)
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
        self.db.set_kv("session_check_error", None)
        self.db.add_event("info", "login", "已退出登录，本地会话已清除", ts=self.now())

    # ---------- 会话校验 / 保活 ----------
    async def check_session(self, storage_state: dict[str, Any]) -> SessionCheckOutcome:
        from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

        context = await self.browser.new_context(storage_state=storage_state)
        try:
            page = await context.new_page()
            page.on("dialog", _auto_accept_dialog)
            try:
                await page.goto(
                    frame_url(self.settings.wecom_origin),
                    wait_until="domcontentloaded",
                    timeout=self.page_timeout_ms,
                )
            except PlaywrightTimeoutError:
                return SessionCheckOutcome(
                    "timeout", detail="打开管理后台超时（" + await page_diag(page) + "）"
                )
            except PlaywrightError as exc:
                return SessionCheckOutcome(
                    "timeout", detail="打开管理后台失败：" + scrub_message(str(exc), 120)
                )
            state = await wait_page_ready(
                page, want="frame", timeout_ms=self.page_timeout_ms
            )
            if state == "login_required":
                return SessionCheckOutcome("expired")
            if state != "ready":
                return SessionCheckOutcome(
                    "timeout",
                    detail=(
                        f"等待管理后台渲染超时（{round(self.settings.page_timeout)} 秒）："
                        + await page_diag(page)
                    ),
                )
            try:
                new_state = await context.storage_state()
            except PlaywrightError as exc:
                return SessionCheckOutcome(
                    "timeout", detail="读取会话状态失败：" + scrub_message(str(exc), 120)
                )
            if not new_state.get("cookies"):
                return SessionCheckOutcome("expired")
            return SessionCheckOutcome("valid", state=new_state)
        finally:
            try:
                await context.close()
            except Exception:  # noqa: BLE001
                pass

    async def keepalive(self) -> bool:
        """访问管理后台维持会话；有效则把（可能已轮换的）cookie 重新落盘。

        页面加载超时（弱性能 NAS）等不确定情况抛出 SessionCheckInconclusive：
        不判定失效、不触发登录通知，由调度器忽略并等下次保活重试。
        """
        storage_state = self.session.load()
        if storage_state is None:
            self.db.set_kv("session_status", "none")
            return False
        outcome = await self.check_session(storage_state)
        ts = self.now()
        self.db.set_kv("session_checked_at", ts)
        if outcome.status == "valid" and outcome.state is not None:
            prev = self.db.get_kv("session_status")
            self.save_session(outcome.state)
            if prev not in ("valid", None):
                self.db.add_event("success", "login", "会话重新校验有效，保活已恢复", ts=ts)
            return True
        if outcome.status == "expired":
            self.db.set_kv("session_check_error", None)
            self.mark_expired()
            return False
        detail = scrub_message(outcome.detail or "页面加载超时", 200)
        prev_err = self.db.get_kv("session_check_error")
        self.db.set_kv("session_check_error", detail)
        if prev_err != detail:
            self.db.add_event(
                "warning",
                "login",
                "会话保活校验未完成（页面加载过慢），暂未判定登录失效：" + detail,
                ts=ts,
            )
        raise SessionCheckInconclusive(detail)

    # ---------- 读取应用名称（尽力而为，失败返回 None 不阻塞添加） ----------
    async def _read_app_name(self, page: Any) -> str | None:
        from playwright.async_api import Error as PlaywrightError

        for selector in APP_NAME_SELECTORS:
            try:
                locator = page.locator(selector).first
                if await locator.count() == 0:
                    continue
                info = await locator.evaluate(
                    "el => ({tag: el.tagName || '', value: el.value == null ? '' : String(el.value),"
                    " text: el.innerText || el.textContent || '',"
                    " visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)})"
                )
                tag = str(info.get("tag") or "").upper()
                value = str(info.get("value") or "")
                text = str(info.get("text") or "")
                raw = value if tag in ("INPUT", "TEXTAREA") and value.strip() else text
                if not raw.strip() and not info.get("visible"):
                    continue
                if not info.get("visible") and tag not in ("INPUT", "TEXTAREA"):
                    continue
                name = clean_app_name(raw)
                if name:
                    return name
            except PlaywrightError:
                continue
        return None

    async def fetch_app_name(self, app_id: str, *, timeout_ms: int | None = None) -> str | None:
        """打开应用详情页读取应用名称（已登录且页面可读时）。

        任何失败（未登录、超时、页面改版、网络错误）都返回 None，不抛异常，
        由调用方决定稍后重试或让用户手动命名。
        """
        from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

        storage_state = self.session.load()
        if storage_state is None:
            return None
        context = await self.browser.new_context(storage_state=storage_state)
        try:
            page = await context.new_page()
            page.on("dialog", _auto_accept_dialog)
            budget = self.page_timeout_ms if timeout_ms is None else max(500, int(timeout_ms))
            try:
                await page.goto(
                    app_admin_url(self.settings.wecom_origin, app_id),
                    wait_until="domcontentloaded",
                    timeout=budget,
                )
            except PlaywrightTimeoutError:
                return None
            except PlaywrightError:
                return None
            state = await wait_page_ready(page, want="app", timeout_ms=budget)
            if state == "login_required":
                self.mark_expired()
                return None
            if state != "ready":
                return None
            # 页面加载过程中可能轮换 cookie：及时落盘（与 update_app 一致）
            try:
                fresh_state = await context.storage_state()
                if fresh_state.get("cookies"):
                    self.save_session(fresh_state)
            except PlaywrightError:
                pass
            try:
                return await self._read_app_name(page)
            except Exception:  # noqa: BLE001 - 读取名称失败不影响主流程
                return None
        except Exception:  # noqa: BLE001 - 尽力而为，不向调用方抛错
            return None
        finally:
            try:
                await context.close()
            except Exception:  # noqa: BLE001
                pass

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
                        text = (await item.inner_text(timeout=800)).strip()
                        if text:
                            return scrub_message(text, 120)
            except PlaywrightError:
                continue
        return ""

    async def _click_config_link(self, page: Any) -> None:
        from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

        link = page.locator(CONFIG_LINK_XPATH).first
        deadline = time.monotonic() + max(1.0, self.settings.action_timeout)
        while time.monotonic() < deadline:
            try:
                await link.wait_for(state="visible", timeout=min(500, self.action_timeout_ms))
                await link.click(timeout=min(5000, self.action_timeout_ms))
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
            for keyword in APP_ERROR_HINTS + ("不存在",):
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
                    await fallback.click(timeout=self.action_timeout_ms)
                    return
        except PlaywrightError:
            pass
        raise UpdateFlowError(
            "未找到「企业可信IP」的配置入口（等待 "
            f"{round(self.settings.action_timeout)} 秒）："
            + await page_diag(page)
            + "；请确认应用 ID 正确、账号有管理权限且页面结构未变化"
        )

    async def _open_ip_config_dialog(self, page: Any) -> Any:
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError

        await self._click_config_link(page)
        textarea = page.locator(TEXTAREA_SELECTOR).first
        try:
            await textarea.wait_for(state="visible", timeout=max(2000, self.action_timeout_ms))
        except PlaywrightTimeoutError as exc:
            raise UpdateFlowError(
                f"点击「配置」后未出现可信 IP 编辑框（等待 {round(self.settings.action_timeout)} 秒）"
            ) from exc
        return textarea

    async def _wait_dialog_closed_or_error(self, page: Any, textarea: Any) -> tuple[str, str]:
        """保存后等待弹窗关闭：一旦弹窗消失返回 closed，出现错误提示立即返回 error，超时返回 timeout。"""
        from playwright.async_api import Error as PlaywrightError

        deadline = time.monotonic() + max(1.0, self.settings.action_timeout)
        while True:
            try:
                if not await textarea.is_visible():
                    return "closed", ""
            except PlaywrightError:
                return "closed", ""
            detail = await self._visible_error_text(page)
            if detail:
                return "error", detail
            if time.monotonic() >= deadline:
                return "timeout", ""
            await asyncio.sleep(0.35)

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
            url = app_admin_url(self.settings.wecom_origin, app_id)
            timeout_ms = self.page_timeout_ms

            # 弱性能设备慢渲染：等待应用页就绪，超时重试一次
            ready = False
            retried = False
            diag = ""
            nav_error = ""
            for attempt in range(2):
                try:
                    if attempt == 0:
                        await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                    else:
                        retried = True
                        try:
                            current_url = page.url
                        except Exception:  # noqa: BLE001
                            current_url = ""
                        logger.info(
                            "应用 %s 页面未就绪，重试一次（第 2 次加载，超时 %s 秒）",
                            app_id,
                            round(self.settings.page_timeout),
                        )
                        if current_url.startswith(f"{self.settings.wecom_origin}{FRAME_PATH}"):
                            # 同一个 URL 再 goto 只会是 hash 同文档跳转、不会重新加载页面，必须 reload
                            await page.reload(wait_until="domcontentloaded", timeout=timeout_ms)
                        else:
                            # 被带到了别的页面：重新导航回应用管理页
                            await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                except PlaywrightTimeoutError:
                    nav_error = f"打开应用管理页超时（{round(self.settings.page_timeout)} 秒）"
                except PlaywrightError as exc:
                    nav_error = "打开应用管理页失败：" + scrub_message(str(exc), 120)
                    if attempt == 0:
                        continue
                    return UpdateResult(False, nav_error)

                state = await wait_page_ready(page, want="app", timeout_ms=timeout_ms)
                if state == "ready":
                    ready = True
                    break
                if state == "login_required":
                    self.mark_expired()
                    raise SessionExpiredError("登录已失效，请重新扫码登录")
                # timeout：记录诊断后重试（或最终失败）
                diag = await page_diag(page)
                if nav_error:
                    diag = f"{nav_error}；{diag}"
                    nav_error = ""

            if not ready:
                prefix = (
                    "应用页面加载超时，未能进入管理后台（已重试 1 次）"
                    if retried
                    else "应用页面未进入管理后台"
                )
                return UpdateResult(False, f"{prefix}：{diag or nav_error or '未知页面状态'}")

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
                await confirm.click(timeout=max(2000, self.action_timeout_ms))

                closed_state, detail = await self._wait_dialog_closed_or_error(page, textarea)
                if closed_state == "error":
                    return UpdateResult(False, "保存后配置弹窗未关闭：" + detail)
                if closed_state == "timeout":
                    return UpdateResult(
                        False,
                        "保存后配置弹窗未关闭（等待 "
                        f"{round(self.settings.action_timeout)} 秒，可能页面卡顿或校验拦截）",
                    )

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
