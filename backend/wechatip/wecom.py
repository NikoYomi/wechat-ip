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
import contextlib
import json
import logging
import re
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
# 取不到时返回 None，由用户手动命名）。选择器之外还有「应用名称」标签附近的值、
# 页面标题等兜底策略（见 _read_app_name）。
APP_NAME_SELECTORS: tuple[str, ...] = (
    ".js_appName",
    ".js_app_name",
    ".app_name",
    ".app-name",
    ".app_detail_name",
    ".app-detail-name",
    ".app_card_name",
    ".app_card_title",
    ".mod_app_name",
    ".app_detail_title",
    "[class*='appName']",
    "[class*='app_name']",
    "[data-app-name]",
)
APP_NAME_MAX_LEN = 64
APP_NAME_NO_SESSION_REASON = "尚未登录企业微信管理后台，请先扫码登录"
APP_NAME_LOGIN_REASON = "登录已失效，请先扫码登录后再获取"
APP_NAME_NOT_FOUND_REASON = "页面已改版，未找到应用名称（可在卡片上手动填写）"
# 明显不是应用名称的通用文案（避免把导航/卡片标题误当成应用名称）。
APP_NAME_REJECT_TEXTS: frozenset[str] = frozenset(
    {
        "应用管理",
        "应用详情",
        "自建应用",
        "企业微信",
        "企业微信管理后台",
        "企业微信登录",
        "微信插件",
        "企业可信IP",
        "企业可信 IP",
        "可信IP",
        "我的企业",
        "通讯录",
        "工作台",
        "管理工具",
        "配置",
        "确定",
        "取消",
        "保存",
        "编辑",
    }
)

# 新版管理后台的路由形如 `#/apps/modApiApp/<应用编号>`（旧写法 `#apps/modApiApp/<id>`
# 在部分版本会被重定向回首页）；应用管理列表页路由为 `#/apps`。
APP_LIST_HASH = "#/apps"
APP_ADMIN_HASH = "#/apps/modApiApp/"
# 管理后台「应用管理」页自身会请求的应用总览接口（返回自建应用清单，含名称）。
APP_LIST_API_PATH = "/wework_admin/getCorpApplication"
# 应用列表接口响应里可能出现的应用编号/名称字段。
_APP_ID_KEYS: tuple[str, ...] = ("app_id", "appid", "appId")
_APP_AGENT_ID_KEYS: tuple[str, ...] = ("agentid", "agent_id", "agentId", "app_open_id", "appOpenId")
_APP_NAME_KEYS: tuple[str, ...] = (
    "name",
    "app_name",
    "appName",
    "agent_name",
    "agentName",
    "title",
)
_DIGIT_APP_ID_RE = re.compile(r"^\d{4,20}$")
_LOGIN_PAGE_MARKERS: tuple[str, ...] = (
    "loginpage_wx",
    "qrcode_login_img",
    "ww_login_qrcode",
    "login_qrcode",
    "企业微信登录",
)
# 应用列表接口响应体上限（只解析 JSON，不落日志）。
_MAX_JSON_BODY_CHARS = 2_000_000

# 从「应用名称」标签附近取值：<label for> 指向的输入框、同父级输入框、或标签后的兄弟文本。
_APP_NAME_LABEL_JS = """
() => {
  const norm = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const labels = Array.from(document.querySelectorAll('label, dt, th, .label, [class*="label"], span, div'))
    .filter((el) => norm(el.textContent) === '应用名称' && el.children.length === 0);
  for (const label of labels) {
    const forId = label.getAttribute && label.getAttribute('for');
    if (forId) {
      const el = document.getElementById(forId);
      if (el && 'value' in el && norm(el.value)) return el.value;
    }
    const parent = label.parentElement;
    if (!parent) continue;
    const input = parent.querySelector('input, textarea');
    if (input && norm(input.value)) return input.value;
    let sib = label.nextElementSibling;
    while (sib) {
      const t = norm(sib.innerText || sib.textContent);
      if (t && t !== '应用名称') return t;
      sib = sib.nextElementSibling;
    }
  }
  return '';
}
"""

# 应用详情页「企业可信IP」的「配置」入口（参考插件已验证的 XPath）。
CONFIG_LINK_XPATH = (
    "//div[contains(@class,'js_show_ipConfig_dialog')]"
    "//a[contains(@class,'_mod_card_operationLink') and normalize-space(text())='配置']"
)
TEXTAREA_SELECTOR = "textarea.js_ipConfig_textarea"
# 兼容企业微信不同版本/不同应用弹窗结构（按顺序尝试，先标准选择器后兜底）。
TEXTAREA_SELECTORS: tuple[str, ...] = (
    TEXTAREA_SELECTOR,
    ".ip_config_dialog textarea",
    ".js_ipConfig_dialog textarea",
    "[class*='ipConfig_dialog'] textarea",
)
CONFIRM_SELECTOR = ".js_ipConfig_confirmBtn"
CONFIRM_SELECTORS: tuple[str, ...] = (
    CONFIRM_SELECTOR,
    ".ip_config_dialog .js_ipConfig_confirmBtn",
    ".js_ipConfig_dialog .js_ipConfig_confirmBtn",
    ".ip_config_dialog a:has-text('确定')",
    ".ip_config_dialog button:has-text('确定')",
    ".js_ipConfig_dialog a:has-text('确定')",
    ".js_ipConfig_dialog button:has-text('确定')",
)
CANCEL_SELECTOR = ".js_ipConfig_cancelBtn"
CANCEL_SELECTORS: tuple[str, ...] = (
    CANCEL_SELECTOR,
    ".ip_config_dialog .js_ipConfig_cancelBtn",
    ".js_ipConfig_dialog .js_ipConfig_cancelBtn",
    ".ip_config_dialog a:has-text('取消')",
    ".ip_config_dialog button:has-text('取消')",
)
DIALOG_SELECTORS: tuple[str, ...] = (
    ".ip_config_dialog",
    ".js_ipConfig_dialog",
)
CAPTCHA_PANEL_SELECTOR = ".receive_captcha_panel"
CAPTCHA_CONFIRM_SELECTOR = ".confirm_btn"

# 兜底写入：绕过 actionability 检查，用原生 setter 赋值并触发 input/change，
# 兼容 React/Vue 等受控组件（直接 el.value = ... 不会被框架识别）。
_JS_SET_TEXTAREA_VALUE = """
(el, value) => {
  const proto = el instanceof HTMLTextAreaElement
    ? HTMLTextAreaElement.prototype
    : HTMLInputElement.prototype;
  const desc = Object.getOwnPropertyDescriptor(proto, 'value');
  try { el.focus(); } catch (e) {}
  if (desc && desc.set) desc.set.call(el, value); else el.value = value;
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  return el.value;
}
"""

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

# 诊断用的宽松提示类选择器：只收集少量可见文字写进失败诊断，不作为「保存失败」的判定。
_PAGE_HINT_SELECTORS: tuple[str, ...] = (
    ".weui_desktop_dialog .dialog_note",
    ".weui_desktop_dialog",
    ".weui_toast",
    "[class*='toast']",
    "[class*='Toast']",
    "[class*='tip']",
    "[class*='Tip']",
    "[class*='message']",
    "[class*='Message']",
    "[class*='notice']",
    "[class*='Notice']",
    "[class*='verify']",
    "[class*='Verify']",
    "[class*='captcha']",
    "[class*='Captcha']",
    ".error_tip",
    "[class*='errorTip']",
)

# 保存后的二次确认/安全验证弹窗：在配置弹窗之外的可见 dialog/modal 里找「确定/确认」按钮并点击。
# 返回 "clicked:<sig>"（已点击）、"waiting:<sig>"（同一弹窗已在等待，不重复点）或 ""（没有二次弹窗）。
# 只返回按钮文字 + 容器前 60 字作为签名，不涉及 Cookie/Token/整页 HTML。
_SECONDARY_CONFIRM_JS = """
(lastSig) => {
  const cfg = document.querySelector('.ip_config_dialog, .js_ipConfig_dialog');
  const ta = document.querySelector('textarea.js_ipConfig_textarea')
    || document.querySelector('.ip_config_dialog textarea');
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const st = window.getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden';
  };
  const insideCfg = (el) => !!cfg && (el === cfg || cfg.contains(el));
  const containers = Array.from(document.querySelectorAll(
    ".weui_desktop_dialog, [role='dialog'], [class*='dialog'], [class*='Dialog'],"
    + " [class*='modal'], [class*='Modal'], [class*='popup'], [class*='Popup'],"
    + " [class*='confirm'], [class*='Confirm']"
  ));
  const words = ['确定', '确认', '确认修改', '确定修改', '确认保存', '确定保存', '继续'];
  for (const box of containers) {
    if (!visible(box) || insideCfg(box)) continue;
    if (cfg && box.contains(cfg)) continue;
    if (ta && (box === ta || box.contains(ta))) continue;
    const boxText = (box.innerText || '').replace(/\\s+/g, '');
    if (!boxText || boxText.length >= 400) continue;
    const btns = Array.from(box.querySelectorAll(
      "button, a, [role='button'], input[type='button'], input[type='submit'], .weui_btn"
    ));
    for (const btn of btns) {
      if (!visible(btn) || btn.disabled) continue;
      const text = ((btn.innerText || btn.value || '') + '').replace(/\\s+/g, '');
      if (!words.includes(text)) continue;
      const sig = text + '|' + boxText.slice(0, 60);
      if (sig === lastSig) return 'waiting:' + sig;
      try { btn.click(); } catch (e) { return 'waiting:' + sig; }
      return 'clicked:' + sig;
    }
  }
  return '';
}
"""


def _extract_errcode(payload: Any) -> tuple[int | None, str]:
    """从响应 JSON 中提取 errcode / errmsg（兼容 WeCom 管理后台常见字段）。"""
    if not isinstance(payload, dict):
        return None, ""
    for key in ("errcode", "errCode", "error_code", "ret"):
        if key in payload:
            try:
                code = int(payload[key])
            except (TypeError, ValueError):
                continue
            msg = payload.get("errmsg") or payload.get("errMsg") or payload.get("message") or ""
            return code, str(msg)
    for subkey in ("result", "base_resp", "data"):
        sub = payload.get(subkey)
        if isinstance(sub, dict):
            code, msg = _extract_errcode(sub)
            if code is not None:
                return code, msg
    if payload.get("ok") is False:
        return -1, str(payload.get("message") or payload.get("msg") or "失败")
    if payload.get("ok") is True or payload.get("success") is True:
        return 0, ""
    return None, ""


def _format_network_diag(
    network: list[dict[str, Any]],
    websockets: list[str] | None = None,
    limit: int = 4,
) -> str:
    """把点击「确定」后捕获的请求/响应压成诊断（host+path 去 query，不含 headers/cookie/请求体/响应正文）。"""
    items: list[str] = []
    for entry in network[-limit:]:
        host_path = url_diag(str(entry.get("url") or ""))
        method = str(entry.get("method") or "?")
        rtype = str(entry.get("resource_type") or "?")
        status = entry.get("status")
        item = f"{method} {host_path}[{rtype}]"
        if status is None:
            item += "→无响应"
        elif isinstance(status, int):
            item += f"→{status}"
        else:
            item += f"→{status}"
        code = entry.get("errcode")
        if code is not None:
            item += f",errcode={code}"
            errmsg = entry.get("errmsg") or ""
            if errmsg:
                item += f",errmsg={errmsg}"
        items.append(item)
    parts = ["网络=" + (scrub_message("；".join(items), 240) if items else "未捕获到任何请求")]
    ws_list = [url_diag(str(ws)) for ws in (websockets or [])]
    if ws_list:
        parts.append("WS=" + scrub_message("；".join(ws_list[-2:]), 100))
    return "；".join(parts)


def login_url(origin: str) -> str:
    return f"{origin}{LOGIN_PATH}"


def frame_url(origin: str) -> str:
    return f"{origin}{FRAME_PATH}"


def app_admin_url(origin: str, app_id: str) -> str:
    """旧版应用详情页路由（更新可信 IP 流程沿用，保持与已验证的入口一致）。"""
    return f"{origin}{FRAME_PATH}#apps/modApiApp/{app_id}"


def app_admin_url_v2(origin: str, app_id: str) -> str:
    """新版管理后台的应用详情页路由（带斜杠的 `#/apps/...`）。"""
    return f"{origin}{FRAME_PATH}{APP_ADMIN_HASH}{app_id}"


def app_list_url(origin: str) -> str:
    """新版管理后台的应用管理列表页路由。"""
    return f"{origin}{FRAME_PATH}{APP_LIST_HASH}"


def app_admin_urls(origin: str, app_id: str) -> tuple[str, str]:
    """读取应用名称时依次尝试的应用详情页地址（新版优先，旧版兜底）。"""
    return (app_admin_url_v2(origin, app_id), app_admin_url(origin, app_id))


def admin_apps_api_url(origin: str) -> str:
    """管理后台应用总览接口（应用管理页自身使用的 XHR，返回应用清单 JSON）。"""
    return f"{origin}{APP_LIST_API_PATH}"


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


def looks_like_app_name(text: Any) -> bool:
    """排除导航/按钮/占位提示等通用文案，只接受像应用名称的短文本。"""
    name = clean_app_name(text)
    if not name or len(name) > APP_NAME_MAX_LEN:
        return False
    if name in APP_NAME_REJECT_TEXTS:
        return False
    if name.startswith(("请输入", "请选择", "搜索")) or "管理后台" in name:
        return False
    return True


def name_from_page_title(title: str) -> str:
    """从页面标题提取应用名称（兜底策略）：去掉「 - 企业微信」等后缀与通用标题。"""
    text = " ".join(str(title or "").split())
    for suffix in (
        " - 企业微信管理后台",
        "_企业微信管理后台",
        " 企业微信管理后台",
        " - 企业微信",
        "_企业微信",
        "-企业微信",
        " - 微信",
    ):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
            break
    if "登录" in text or not looks_like_app_name(text):
        return ""
    return clean_app_name(text)


def _iter_dicts(payload: Any):
    """递归遍历 JSON 里的所有 dict。"""
    if isinstance(payload, dict):
        yield payload
        for value in payload.values():
            yield from _iter_dicts(value)
    elif isinstance(payload, list):
        for item in payload:
            yield from _iter_dicts(item)


def extract_app_name_map(payload: Any) -> dict[str, str]:
    """从管理后台应用列表 JSON 里提取「应用编号/AgentId → 应用名称」映射。

    兼容字段名：app_id / appid / appId（控制台应用编号）、agentid / agent_id /
    agentId / app_open_id（AgentId，自建应用的 app_open_id 即 agentid），
    以及 name / app_name / appName / agent_name / title。
    """
    names: dict[str, str] = {}
    for entry in _iter_dicts(payload):
        raw_name = ""
        for key in _APP_NAME_KEYS:
            value = entry.get(key)
            if isinstance(value, str) and value.strip():
                raw_name = value
                break
        if not raw_name:
            continue
        name = clean_app_name(raw_name)
        if not looks_like_app_name(name):
            continue
        for key in _APP_ID_KEYS + _APP_AGENT_ID_KEYS:
            value = entry.get(key)
            if isinstance(value, bool) or value is None:
                continue
            text = str(value).strip()
            if _DIGIT_APP_ID_RE.match(text):
                names.setdefault(text, name)
    return names


def looks_like_login_html(text: str, url: str = "") -> bool:
    """判断响应是不是被重定向/返回的登录页（会话失效）。"""
    lowered_url = (url or "").lower()
    if "loginpage" in lowered_url:
        return True
    head = (text or "")[:4000].lower()
    if "<html" in head or "<!doctype" in head or "loginpage" in head:
        return any(marker in head for marker in _LOGIN_PAGE_MARKERS)
    return False


def payload_indicates_logout(payload: Any) -> bool:
    """管理后台接口用 errCode=-3 / errcode=42001 / outsession 表示会话失效。"""
    if not isinstance(payload, dict):
        return False
    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    for key in ("errCode", "errcode", "err_code"):
        value = result.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text in ("0", ""):
            continue
        message = " ".join(
            str(result.get("message") or result.get("errmsg") or "").split()
        ).lower()
        if text in ("-3", "42001", "40014") or "outsession" in message or "登录" in message or "login" in message:
            return True
    return False


@dataclass
class AppNameOutcome:
    """单个应用名称获取结果：成功时 name 非空；失败时 reason 为简短中文原因。"""

    name: str | None = None
    status: str = "ok"  # ok | not_logged_in | timeout | not_found | error
    reason: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.name)


class SessionExpiredError(Exception):
    """本地没有可用会话，或企业微信后台判定登录已失效。"""


class SessionCheckInconclusive(Exception):
    """会话校验因页面加载超时等不确定原因未完成：不判定失效、不触发登录通知。"""


class UpdateFlowError(Exception):
    """更新可信 IP 流程中的可预期失败（附带中文原因）。"""


# 可判断的更新失败类别（空字符串 = 未分类的普通失败）
FAILURE_NEED_RECEIVE_CONFIG = "need_receive_config"  # 应用未配置「接收消息 → 设置 API 接收」
# 需要用户到企业微信管理后台手动处理的失败类别（可扩展）；通知模块据此做配置提醒
USER_CONFIG_FAILURE_CATEGORIES = frozenset({FAILURE_NEED_RECEIVE_CONFIG})
_RECEIVE_CONFIG_HINTS = ("接收消息", "设置 API 接收", "设置API接收", "API接收", "API 接收")


def is_user_config_failure(category: str | None) -> bool:
    """该失败类别是否属于「需要用户手动配置」类（可按类别扩展）。"""
    return str(category or "") in USER_CONFIG_FAILURE_CATEGORIES


def classify_update_failure(message: str) -> str:
    """根据失败消息归类；无法归类返回空字符串。"""
    text = str(message or "")
    if any(keyword in text for keyword in _RECEIVE_CONFIG_HINTS):
        return FAILURE_NEED_RECEIVE_CONFIG
    return ""


@dataclass
class UpdateResult:
    ok: bool
    message: str
    changed: bool = False
    category: str = ""

    @property
    def needs_user_config(self) -> bool:
        return (not self.ok) and is_user_config_failure(self.category)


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

    # ---------- 读取应用名称（多策略 + 可诊断原因；失败不阻塞添加/更新） ----------
    async def _read_app_name(self, page: Any) -> str | None:
        """在应用详情页上按多策略读取应用名称：候选选择器 → 「应用名称」标签 → 页面标题。"""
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
                if looks_like_app_name(name):
                    return name
            except PlaywrightError:
                continue
        # 兜底 1：「应用名称」标签附近的输入框值 / 兄弟文本
        try:
            raw = await page.evaluate(_APP_NAME_LABEL_JS)
            name = clean_app_name(raw)
            if looks_like_app_name(name):
                return name
        except PlaywrightError:
            pass
        # 兜底 2：页面标题（如「影视插件 - 企业微信」）
        try:
            title = await page.title()
        except PlaywrightError:
            title = ""
        name = name_from_page_title(title)
        if name:
            return name
        return None

    async def _persist_fresh_state(self, context: Any) -> None:
        """页面/接口访问过程中企业微信可能轮换 cookie：及时落盘（与 update_app 一致）。"""
        from playwright.async_api import Error as PlaywrightError

        try:
            fresh_state = await context.storage_state()
        except PlaywrightError:
            return
        if fresh_state.get("cookies"):
            self.save_session(fresh_state)

    async def _fetch_names_from_admin_api(
        self, storage_state: dict[str, Any]
    ) -> tuple[dict[str, str], bool] | None:
        """策略 1：直接请求管理后台「应用管理」页自身使用的应用清单接口。

        返回 (应用编号→名称映射, 是否登录失效)；接口不可用（改版/网络错误/非 JSON）时返回 None，
        由调用方继续尝试页面策略。
        """
        from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

        context = None
        try:
            context = await self.browser.new_context(storage_state=storage_state)
            params = {
                "lang": "zh_CN",
                "f": "json",
                "ajax": "1",
                "timeZoneInfo[zone_offset]": "-8",
                "random": f"{time.time():.6f}",
            }
            headers = {
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": frame_url(self.settings.wecom_origin),
            }
            url = admin_apps_api_url(self.settings.wecom_origin)
            for method in ("post", "get"):
                try:
                    if method == "post":
                        response = await context.request.post(
                            url,
                            params=params,
                            headers=headers,
                            timeout=min(self.page_timeout_ms, 20000),
                        )
                    else:
                        response = await context.request.get(
                            url,
                            params=params,
                            headers=headers,
                            timeout=min(self.page_timeout_ms, 20000),
                        )
                    text = await response.text()
                except (PlaywrightTimeoutError, PlaywrightError):
                    continue
                if looks_like_login_html(text, response.url):
                    return ({}, True)
                if response.status != 200:
                    continue
                stripped = text.lstrip()
                if not stripped.startswith(("{", "[")):
                    continue
                try:
                    payload = json.loads(stripped)
                except ValueError:
                    continue
                if payload_indicates_logout(payload):
                    return ({}, True)
                names = extract_app_name_map(payload)
                await self._persist_fresh_state(context)
                return (names, False)
            return None
        except Exception:  # noqa: BLE001 - 兜底策略失败不抛错
            return None
        finally:
            if context is not None:
                with contextlib.suppress(Exception):
                    await context.close()

    async def _fetch_names_from_list_page(
        self,
        storage_state: dict[str, Any],
        *,
        timeout_ms: int,
        want_ids: list[str],
    ) -> tuple[dict[str, str], AppNameOutcome | None]:
        """策略 2：打开应用管理列表页，捕获页面自身发出的应用清单 XHR（无需猜接口参数）。"""
        from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

        found: dict[str, str] = {}
        captured_count = 0
        tasks: set[asyncio.Task[Any]] = set()
        context = None
        try:
            context = await self.browser.new_context(storage_state=storage_state)
            page = await context.new_page()
            page.on("dialog", _auto_accept_dialog)
            origin = self.settings.wecom_origin

            async def capture(response: Any) -> None:
                nonlocal captured_count
                try:
                    body = await response.text()
                except Exception:  # noqa: BLE001
                    return
                if not body or len(body) > _MAX_JSON_BODY_CHARS:
                    return
                stripped = body.lstrip()
                if not stripped.startswith(("{", "[")):
                    return
                head = stripped[:200000].lower()
                if not any(key in head for key in ("agentid", "app_id", "appid", "app_open_id", "name")):
                    return
                try:
                    payload = json.loads(stripped)
                except ValueError:
                    return
                captured_count += 1
                found.update(extract_app_name_map(payload))

            def handle_response(response: Any) -> None:
                try:
                    if response.status != 200:
                        return
                    if response.request.resource_type not in ("xhr", "fetch"):
                        return
                    url = response.url or ""
                    if origin not in url and "work.weixin.qq.com" not in url:
                        return
                except Exception:  # noqa: BLE001
                    return
                task = asyncio.create_task(capture(response))
                tasks.add(task)
                task.add_done_callback(tasks.discard)

            context.on("response", handle_response)
            candidates = (app_list_url(origin), frame_url(origin))
            deadline = time.monotonic() + max(0.5, timeout_ms / 1000)
            ready_any = False
            for url in candidates:
                remaining = deadline - time.monotonic()
                if remaining <= 0.3:
                    break
                remaining_ms = max(500, int(remaining * 1000))
                try:
                    if page.url == url:
                        await page.reload(wait_until="domcontentloaded", timeout=remaining_ms)
                    else:
                        await page.goto(url, wait_until="domcontentloaded", timeout=remaining_ms)
                except (PlaywrightTimeoutError, PlaywrightError):
                    continue
                state = await wait_page_ready(page, want="frame", timeout_ms=remaining_ms)
                if state == "login_required":
                    return ({}, AppNameOutcome(status="not_logged_in", reason=APP_NAME_LOGIN_REASON))
                if state != "ready":
                    continue
                ready_any = True
                # 等待列表页发出应用清单请求：先等网络安静（最多 3 秒），
                # 再在截止前等捕获结果；拿到名称 / 收到过 JSON 且安静下来即继续
                capture_deadline = time.monotonic() + min(max(1.0, timeout_ms / 1000), 10.0)
                try:
                    await page.wait_for_load_state(
                        "networkidle",
                        timeout=max(
                            300, min(3000, int((capture_deadline - time.monotonic()) * 1000))
                        ),
                    )
                except PlaywrightTimeoutError:
                    pass
                last_seen = captured_count
                last_change = time.monotonic()
                while time.monotonic() < capture_deadline:
                    if want_ids and all(app_id in found for app_id in want_ids):
                        break
                    if captured_count != last_seen:
                        last_seen = captured_count
                        last_change = time.monotonic()
                    elif captured_count and time.monotonic() - last_change > 0.8:
                        break
                    elif not captured_count and time.monotonic() - last_change > 0.5:
                        break
                    await asyncio.sleep(0.2)
                if found:
                    break
            if tasks:
                await asyncio.gather(*list(tasks), return_exceptions=True)
            if found:
                await self._persist_fresh_state(context)
                return (dict(found), None)
            if not ready_any:
                return (
                    {},
                    AppNameOutcome(
                        status="timeout",
                        reason=(
                            f"打开应用管理列表页超时（{round(self.settings.page_timeout)} 秒），"
                            "可稍后点「重新获取」"
                        ),
                    ),
                )
            return ({}, None)
        except Exception:  # noqa: BLE001 - 兜底策略失败不抛错
            return ({}, None)
        finally:
            for task in list(tasks):
                task.cancel()
            if context is not None:
                with contextlib.suppress(Exception):
                    await context.close()

    async def _fetch_name_from_detail_page(
        self, storage_state: dict[str, Any], app_id: str, *, timeout_ms: int
    ) -> AppNameOutcome:
        """策略 3：逐个应用详情页读取名称（新版路由优先、旧版路由兜底）。"""
        from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

        context = None
        try:
            context = await self.browser.new_context(storage_state=storage_state)
            page = await context.new_page()
            page.on("dialog", _auto_accept_dialog)
            deadline = time.monotonic() + max(0.5, timeout_ms / 1000)
            saw_ready = False
            last_error = ""
            for url in app_admin_urls(self.settings.wecom_origin, app_id):
                remaining_ms = int((deadline - time.monotonic()) * 1000)
                if remaining_ms < 500:
                    break
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=remaining_ms)
                except PlaywrightTimeoutError:
                    last_error = "timeout"
                    continue
                except PlaywrightError as exc:
                    last_error = "error:" + scrub_message(str(exc), 120)
                    continue
                # 路由被重定向走（例如旧版路由被重定向回首页）：立即换下一个路由，不白等超时
                try:
                    current_url = page.url
                except PlaywrightError:
                    current_url = ""
                if "modApiApp" not in current_url:
                    last_error = "redirected"
                    continue
                state = await wait_page_ready(
                    page, want="app", timeout_ms=max(500, int((deadline - time.monotonic()) * 1000))
                )
                if state == "login_required":
                    return AppNameOutcome(status="not_logged_in", reason=APP_NAME_LOGIN_REASON)
                if state != "ready":
                    last_error = "timeout"
                    continue
                saw_ready = True
                await self._persist_fresh_state(context)
                name = await self._read_app_name(page)
                if name:
                    return AppNameOutcome(name=name)
                # 页面已就绪但没找到名称：换另一个路由也是同一页面，不再重复加载
                break
            if saw_ready:
                body_text = ""
                try:
                    body_text = await page.locator("body").inner_text(timeout=800)
                except PlaywrightError:
                    pass
                if any(hint in body_text for hint in APP_ERROR_HINTS):
                    return AppNameOutcome(
                        status="not_found", reason="应用不存在或没有管理权限，无法读取应用名称"
                    )
                return AppNameOutcome(status="not_found", reason=APP_NAME_NOT_FOUND_REASON)
            if last_error.startswith("error:"):
                return AppNameOutcome(
                    status="error", reason="打开应用详情页失败：" + last_error.split(":", 1)[1]
                )
            return AppNameOutcome(
                status="timeout",
                reason=(
                    f"打开应用详情页超时（{round(self.settings.page_timeout)} 秒），"
                    "可稍后点「重新获取」"
                ),
            )
        except Exception as exc:  # noqa: BLE001 - 尽力而为，不向调用方抛错
            return AppNameOutcome(status="error", reason="获取应用名称失败：" + scrub_message(str(exc), 120))
        finally:
            if context is not None:
                with contextlib.suppress(Exception):
                    await context.close()

    async def fetch_app_names(
        self,
        app_ids: list[str],
        *,
        timeout_ms: int | None = None,
        inter_app_delay: float = 1.0,
    ) -> dict[str, AppNameOutcome]:
        """批量获取应用名称（串行、多策略、可诊断），返回 应用ID → AppNameOutcome。

        策略顺序：管理后台应用列表接口 → 应用管理列表页 XHR 捕获 → 逐个应用详情页
        （多选择器 / 「应用名称」标签 / 页面标题）。未登录/登录失效时标记会话状态；
        页面加载超时只记超时原因、不判定登录失效。任何失败都不抛异常。
        """
        ids: list[str] = []
        for raw in app_ids or []:
            app_id = str(raw or "").strip()
            if app_id and app_id not in ids:
                ids.append(app_id)
        if not ids:
            return {}
        budget_ms = self.page_timeout_ms if timeout_ms is None else max(500, int(timeout_ms))
        storage_state = self.session.load()
        if storage_state is None:
            return {
                app_id: AppNameOutcome(status="not_logged_in", reason=APP_NAME_NO_SESSION_REASON)
                for app_id in ids
            }
        if str(self.db.get_kv("session_status") or "") == "expired":
            return {
                app_id: AppNameOutcome(status="not_logged_in", reason=APP_NAME_LOGIN_REASON)
                for app_id in ids
            }

        results: dict[str, AppNameOutcome] = {}
        remaining = list(ids)

        # 策略 1：管理后台内部应用列表接口（最快，不渲染页面）
        api_result = await self._fetch_names_from_admin_api(storage_state)
        if api_result is not None:
            names, logged_out = api_result
            if logged_out:
                self.mark_expired()
                return {
                    app_id: AppNameOutcome(status="not_logged_in", reason=APP_NAME_LOGIN_REASON)
                    for app_id in ids
                }
            for app_id in list(remaining):
                name = names.get(app_id)
                if name:
                    results[app_id] = AppNameOutcome(name=name)
                    remaining.remove(app_id)

        # 策略 2：应用管理列表页（捕获页面自身发出的应用清单 XHR）
        if remaining:
            names, failure = await self._fetch_names_from_list_page(
                storage_state, timeout_ms=budget_ms, want_ids=remaining
            )
            if failure is not None and failure.status == "not_logged_in":
                self.mark_expired()
                for app_id in remaining:
                    results[app_id] = failure
                remaining = []
            else:
                for app_id in list(remaining):
                    name = names.get(app_id)
                    if name:
                        results[app_id] = AppNameOutcome(name=name)
                        remaining.remove(app_id)

        # 策略 3：逐个应用详情页（多选择器 / 「应用名称」标签 / 页面标题）
        page_unavailable: AppNameOutcome | None = None
        for index, app_id in enumerate(remaining):
            if page_unavailable is not None:
                results[app_id] = page_unavailable
                continue
            if index > 0 and inter_app_delay > 0:
                await asyncio.sleep(inter_app_delay)
            outcome = await self._fetch_name_from_detail_page(
                storage_state, app_id, timeout_ms=budget_ms
            )
            results[app_id] = outcome
            if outcome.status == "not_logged_in":
                self.mark_expired()
                page_unavailable = outcome
            elif outcome.status == "timeout":
                # 页面整体加载超时（弱性能/网络问题）：本轮不再逐个等待，避免 N × 45 秒
                page_unavailable = outcome

        for app_id in ids:
            if app_id not in results:
                results[app_id] = AppNameOutcome(status="not_found", reason=APP_NAME_NOT_FOUND_REASON)
        return results

    async def fetch_app_name(self, app_id: str, *, timeout_ms: int | None = None) -> str | None:
        """读取单个应用的名称（兼容旧接口）；失败返回 None，原因见 fetch_app_names。"""
        outcome = (await self.fetch_app_names([app_id], timeout_ms=timeout_ms)).get(str(app_id).strip())
        return outcome.name if outcome is not None else None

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
        """点击「配置」并等待编辑框真正可编辑；弹窗缺失/关闭/久不可编辑时重试一次。"""
        wait_s = max(0.5, self.settings.action_timeout)
        await self._click_config_link(page)
        locator: Any | None = None
        state = "missing"
        for attempt in range(2):
            locator, state = await self._wait_textarea_ready(page, wait_s)
            if state == "editable":
                return locator
            if attempt == 0:
                # 弹窗未出现/闪现后关闭，或可见但久不可编辑：收起后重新点击配置入口再试
                if state == "not_editable":
                    await self._close_dialog_quietly(page)
                await asyncio.sleep(0.2)
                try:
                    await self._click_config_link(page)
                except UpdateFlowError:
                    if state != "not_editable":
                        raise
        if locator is not None and state == "not_editable":
            # 编辑框可见但仍 disabled/readonly：交给写入步骤尝试键盘/JS 兜底
            return locator
        raise UpdateFlowError(
            "点击「配置」后未出现可信 IP 编辑框（等待 "
            f"{round(self.settings.action_timeout)} 秒）："
            + await self._ip_dialog_diag(page)
        )

    def _confirm_wait_seconds(self) -> float:
        """点击「确定」后等待弹窗关闭/接口响应的预算（秒）。"""
        return max(1.0, self.settings.confirm_timeout, self.settings.action_timeout)

    async def _flush_network(self, network_tasks: list[asyncio.Task[Any]] | None) -> None:
        if not network_tasks:
            return
        pending = [task for task in network_tasks if not task.done()]
        if pending:
            await asyncio.wait(pending, timeout=0.5)

    @staticmethod
    def _status_int(entry: dict[str, Any]) -> int:
        status = entry.get("status")
        return status if isinstance(status, int) else 0

    def _network_success(self, network: list[dict[str, Any]]) -> bool:
        for entry in network:
            code = entry.get("errcode")
            status = self._status_int(entry)
            if code == 0 and 200 <= status < 300:
                return True
        return False

    def _network_failure_detail(self, network: list[dict[str, Any]]) -> str:
        for entry in network:
            code = entry.get("errcode")
            status = self._status_int(entry)
            is_fail = (code is not None and code != 0) or (code is None and status >= 500)
            if not is_fail:
                continue
            host_path = url_diag(str(entry.get("url") or ""))
            method = str(entry.get("method") or "POST")
            if code is not None:
                text = f"服务端返回 errcode={code}"
                errmsg = entry.get("errmsg") or ""
                if errmsg:
                    text += f" errmsg={errmsg}"
            else:
                text = f"服务端 HTTP {status}"
            return f"{text}（{method} {host_path}）"
        return ""

    async def _probe_secondary_confirm(self, page: Any, last_sig: str) -> tuple[str, str]:
        """探测配置弹窗之外的二次确认/安全验证弹窗；首次发现时点击其中「确定/确认」按钮。"""
        from playwright.async_api import Error as PlaywrightError

        try:
            result = await page.evaluate(_SECONDARY_CONFIRM_JS, last_sig)
        except PlaywrightError:
            return "", ""
        if not isinstance(result, str) or not result:
            return "", ""
        status, _, sig = result.partition(":")
        return status, sig

    async def _probe_confirm_action(self, page: Any, strategy: int) -> str:
        """点击确定后没有任何请求时的兜底触发尝试；返回动作描述（供诊断）。"""
        from playwright.async_api import Error as PlaywrightError

        confirm = await self._resolve_visible(page, CONFIRM_SELECTORS)
        if strategy == 0:
            if confirm is None:
                return "再次点击确定(未找到按钮)"
            try:
                state = await confirm.evaluate(
                    "el => ({disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true'})"
                )
            except PlaywrightError:
                state = {}
            if state.get("disabled"):
                return "再次点击确定(按钮 disabled，跳过)"
            try:
                await confirm.click(timeout=400)
                return "再次点击确定"
            except PlaywrightError:
                try:
                    await confirm.evaluate("el => el.click()")
                    return "再次点击确定(JS)"
                except PlaywrightError:
                    return "再次点击确定(点击失败)"
        if strategy == 1:
            if confirm is not None:
                try:
                    await confirm.press("Enter", timeout=500)
                    return "按 Enter"
                except PlaywrightError:
                    pass
            try:
                await page.keyboard.press("Enter")
                return "按 Enter(页面)"
            except PlaywrightError:
                return "按 Enter(失败)"
        if strategy == 2:
            ta = await self._resolve_visible(page, TEXTAREA_SELECTORS)
            if ta is None:
                return "键盘编辑(未找到编辑框)"
            try:
                if not await ta.is_editable():
                    return "键盘编辑(编辑框不可编辑，跳过)"
            except PlaywrightError:
                return "键盘编辑(读取编辑框失败)"
            text = await self._textarea_value(ta)
            if not text:
                return "键盘编辑(编辑框为空，跳过)"
            try:
                await ta.click(timeout=400)
                await ta.evaluate(
                    "el => { el.focus(); const n = (el.value || '').length;"
                    " try { el.setSelectionRange(n, n); } catch (e) {} }"
                )
                await page.keyboard.press("Backspace")
                await ta.press_sequentially(text[-1], delay=30, timeout=800)
                if await self._textarea_value(ta) != text:
                    # 恢复原值，绝不把被改坏的内容保存出去
                    await ta.evaluate(_JS_SET_TEXTAREA_VALUE, text)
                    if await self._textarea_value(ta) != text:
                        return "键盘编辑(值恢复失败，跳过)"
                if confirm is None:
                    confirm = await self._resolve_visible(page, CONFIRM_SELECTORS)
                if confirm is None:
                    return "键盘编辑后未找到确定按钮"
                try:
                    await confirm.click(timeout=400)
                    return "键盘编辑后点击确定"
                except PlaywrightError:
                    await confirm.evaluate("el => el.click()")
                    return "键盘编辑后点击确定(JS)"
            except PlaywrightError:
                return "键盘编辑(失败)"
        return ""

    async def _wait_dialog_closed_or_error(
        self,
        page: Any,
        *,
        network: list[dict[str, Any]] | None = None,
        network_tasks: list[asyncio.Task[Any]] | None = None,
        probe: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        """保存后等待弹窗关闭。

        返回 (state, detail)：
        - closed：弹窗消失；
        - error：出现错误提示或服务端返回失败（detail 为原因）；
        - security：检测到企业微信验证码/滑块等安全验证（detail 为检测描述）；
        - saved_open：服务端返回成功但弹窗仍未关闭（由调用方重新打开回读确认）；
        - timeout：在确认等待预算内没有结果。
        等待期间若出现二次确认弹窗会自动点击其中的「确定/确认」按钮；点击确定后若
        迟迟没有任何请求，会依次尝试再次点击确定、按 Enter、键盘编辑编辑框后再点确定。
        """
        if network is None:
            network = []
        if probe is None:
            probe = {"actions": []}
        probe_actions = probe.setdefault("actions", [])
        started = time.monotonic()
        total = self._confirm_wait_seconds()
        deadline = started + total
        grace = min(2.0, max(0.4, total / 4.0))
        probe_delay = min(1.5, max(0.3, total / 8.0))
        probe_interval = min(1.2, max(0.3, total / 8.0))
        next_probe_at = started + probe_delay
        next_strategy = 0
        saved_at: float | None = None
        secondary_sig = ""
        while True:
            if await self._resolve_visible(page, TEXTAREA_SELECTORS) is None:
                return "closed", ""
            security = await self._security_verification_detail(page)
            if security:
                return "security", security
            status, sig = await self._probe_secondary_confirm(page, secondary_sig)
            if status == "clicked":
                secondary_sig = sig
                await asyncio.sleep(0.2)
                continue
            if status == "waiting":
                if time.monotonic() >= deadline:
                    return "timeout", ""
                await asyncio.sleep(0.3)
                continue
            detail = await self._visible_error_text(page)
            if detail:
                # 给同一次点击触发的请求/响应一点时间落入诊断（不改变失败判定）
                await asyncio.sleep(0.15)
                await self._flush_network(network_tasks)
                return "error", detail
            await self._flush_network(network_tasks)
            failure = self._network_failure_detail(network)
            if failure:
                return "error", failure
            if saved_at is None and self._network_success(network):
                saved_at = time.monotonic()
            if saved_at is not None and time.monotonic() - saved_at >= grace:
                return "saved_open", ""
            if (
                not network
                and next_strategy < 3
                and time.monotonic() >= next_probe_at
                and time.monotonic() < deadline
            ):
                action = await self._probe_confirm_action(page, next_strategy)
                next_strategy += 1
                if action:
                    probe_actions.append(action)
                next_probe_at = time.monotonic() + probe_interval
                await asyncio.sleep(0.15)
                continue
            if time.monotonic() >= deadline:
                return "timeout", ""
            await asyncio.sleep(0.35)

    async def _reopen_dialog_after_reload(self, page: Any) -> Any:
        """保存后重新打开配置弹窗；弹窗仍挡住入口或打开失败时刷新应用页再试一次。"""
        from playwright.async_api import Error as PlaywrightError

        if await self._resolve_visible(page, TEXTAREA_SELECTORS) is not None:
            return await self._reopen_via_reload(page)

        try:
            return await self._open_ip_config_dialog(page)
        except (UpdateFlowError, PlaywrightError):
            return await self._reopen_via_reload(page)

    async def _reopen_via_reload(self, page: Any) -> Any:
        await page.reload(wait_until="domcontentloaded", timeout=self.page_timeout_ms)
        state = await wait_page_ready(page, want="app", timeout_ms=self.page_timeout_ms)
        if state == "login_required":
            self.mark_expired()
            raise SessionExpiredError("登录已失效，请重新扫码登录")
        if state != "ready":
            raise UpdateFlowError("保存后刷新应用页仍未就绪：" + await page_diag(page))
        return await self._open_ip_config_dialog(page)

    async def _textarea_value(self, locator: Any) -> str:
        from playwright.async_api import Error as PlaywrightError

        try:
            return await locator.input_value(timeout=1000)
        except PlaywrightError:
            return ""

    async def _write_textarea(self, page: Any, textarea: Any, value: str) -> None:
        """写入编辑框：fill 失败时依次兜底「点击+键盘输入」「JS 赋值并触发 input 事件」。"""
        from playwright.async_api import Error as PlaywrightError

        timeout_ms = max(1000, min(self.action_timeout_ms, 5000))
        errors: list[str] = []

        # 1) fill（标准方式，自带 actionability 检查）
        try:
            await textarea.fill(value, timeout=timeout_ms)
            return
        except PlaywrightError as exc:
            errors.append("fill:" + scrub_message(str(exc), 80))

        # 弹窗可能已重渲染：重新定位，避免旧 locator 指向已卸载节点
        current = await self._resolve_visible(page, TEXTAREA_SELECTORS) or textarea

        # 2) 点击聚焦 + 全选清空 + 键盘输入（不依赖 fill 的可编辑/稳定检查）
        try:
            await current.click(timeout=min(1500, timeout_ms))
            try:
                await page.keyboard.press("ControlOrMeta+A")
            except PlaywrightError:
                await page.keyboard.press("Control+A")
            await page.keyboard.press("Backspace")
            await page.keyboard.insert_text(value)
            if await self._textarea_value(current) == value:
                return
            errors.append("键盘输入:写入后内容不一致")
        except PlaywrightError as exc:
            errors.append("键盘输入:" + scrub_message(str(exc), 80))

        # 3) JS 赋值并触发 input/change 事件（绕过动画/遮挡/readonly/disabled）
        try:
            current = await self._resolve_visible(page, TEXTAREA_SELECTORS) or textarea
            await current.evaluate(_JS_SET_TEXTAREA_VALUE, value)
            if await self._textarea_value(current) == value:
                return
            errors.append("JS赋值:写入后内容不一致")
        except PlaywrightError as exc:
            errors.append("JS赋值:" + scrub_message(str(exc), 80))

        raise UpdateFlowError(
            "写入可信 IP 失败（fill/键盘输入/JS 赋值均未成功："
            + "；".join(errors[:3])
            + "）："
            + await self._ip_dialog_diag(page, current)
        )

    async def _resolve_visible(self, page: Any, selectors: tuple[str, ...]) -> Any | None:
        """按顺序返回第一个存在且可见的 locator；都没有返回 None。"""
        from playwright.async_api import Error as PlaywrightError

        for selector in selectors:
            locator = page.locator(selector).first
            try:
                if await locator.count() > 0 and await locator.is_visible():
                    return locator
            except PlaywrightError:
                continue
        return None

    async def _confirm_button_state(self, page: Any) -> str:
        """「确定」按钮状态：可见/不可见/未找到 + 是否 disabled + 文字/class。"""
        from playwright.async_api import Error as PlaywrightError

        locator = await self._resolve_visible(page, CONFIRM_SELECTORS)
        if locator is None:
            for selector in CONFIRM_SELECTORS:
                candidate = page.locator(selector).first
                try:
                    if await candidate.count() > 0:
                        locator = candidate
                        break
                except PlaywrightError:
                    continue
        if locator is None:
            return "未找到"
        try:
            state = await locator.evaluate(
                """el => ({
                    visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length),
                    disabled: !!el.disabled
                        || el.getAttribute('aria-disabled') === 'true'
                        || /(^|\\s|_|-)(disabled|is-disabled|weui_btn_disabled)(\\s|$)/i.test(el.className || ''),
                    text: ((el.innerText || el.value || '') + '').replace(/\\s+/g, '').slice(0, 24),
                    className: String(el.className || '').trim().slice(0, 60)
                })"""
            )
        except PlaywrightError:
            return "读取失败"
        flags: list[str] = ["可见" if state.get("visible") else "不可见"]
        if state.get("disabled"):
            flags.append("disabled")
        label = "/".join(flags)
        if state.get("text"):
            label += "/文字=" + str(state["text"])
        if state.get("className"):
            label += "/class=" + str(state["className"])
        return label

    async def _confirm_button_detail(self, locator: Any) -> dict[str, Any]:
        """点击前记录确定按钮详情（disabled/aria-disabled/文字/class/位置），供诊断与点击命中检测。"""
        from playwright.async_api import Error as PlaywrightError

        try:
            detail = await locator.evaluate(
                """el => {
                    const r = el.getBoundingClientRect();
                    return {
                        visible: !!(r.width || r.height || el.getClientRects().length),
                        disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true'
                            || /(^|\\s|_|-)(disabled|is-disabled|weui_btn_disabled)(\\s|$)/i.test(el.className || ''),
                        text: ((el.innerText || el.value || '') + '').replace(/\\s+/g, '').slice(0, 24),
                        className: String(el.className || '').trim().slice(0, 60),
                        tag: (el.tagName || '').toLowerCase(),
                        rect: {x: r.left, y: r.top, w: r.width, h: r.height}
                    };
                }"""
            )
        except PlaywrightError:
            return {}
        return detail if isinstance(detail, dict) else {}

    async def _hit_test_confirm(self, page: Any, rect: dict[str, Any] | None) -> str:
        """点击后在按钮中心做 elementFromPoint，判断是否被遮挡/点歪（只返回元素 tag.class 与少量文字）。"""
        from playwright.async_api import Error as PlaywrightError

        if not rect or not rect.get("w") or not rect.get("h"):
            return ""
        point = {"x": rect.get("x", 0) + rect.get("w", 0) / 2, "y": rect.get("y", 0) + rect.get("h", 0) / 2}
        try:
            hit = await page.evaluate(
                """(pt) => {
                    const el = document.elementFromPoint(pt.x, pt.y);
                    if (!el) return '';
                    const tag = (el.tagName || '').toLowerCase();
                    const cls = String(el.className || '').trim().split(/\\s+/).slice(0, 2).join('.');
                    const text = ((el.innerText || el.value || '') + '').replace(/\\s+/g, '').slice(0, 24);
                    return tag + (cls ? '.' + cls : '') + (text ? '「' + text + '」' : '');
                }""",
                point,
            )
        except PlaywrightError:
            return ""
        return scrub_message(str(hit), 60)

    async def _dom_summary(self, page: Any) -> list[str]:
        """页面 DOM 结构摘要：class/id 含 ipConfig/dialog/captcha/verify/slider/tip/toast/error 的元素（最多 10 个）。"""
        from playwright.async_api import Error as PlaywrightError

        try:
            items = await page.evaluate(
                """() => {
                    const kw = ['ipconfig', 'dialog', 'captcha', 'verify', 'slider', 'tip', 'toast', 'error'];
                    const skip = ['script', 'style', 'noscript', 'head', 'meta', 'link', 'title'];
                    const out = [];
                    for (const el of document.querySelectorAll('*')) {
                        if (out.length >= 10) break;
                        const tag = (el.tagName || '').toLowerCase();
                        if (skip.includes(tag)) continue;
                        const cls = typeof el.className === 'string' ? el.className : '';
                        const id = String(el.id || '');
                        const key = (cls + ' ' + id).toLowerCase();
                        if (!kw.some(k => key.includes(k))) continue;
                        const r = el.getBoundingClientRect();
                        const st = window.getComputedStyle(el);
                        const visible = !!(r.width > 0 && r.height > 0
                            && st.display !== 'none' && st.visibility !== 'hidden');
                        const text = ((el.innerText || '') + '').replace(/\\s+/g, ' ').trim().slice(0, 80);
                        out.push({tag, cls: cls.trim().slice(0, 48), id: id.slice(0, 24), visible, text});
                    }
                    return out;
                }"""
            )
        except PlaywrightError:
            return []
        result: list[str] = []
        for item in items or []:
            if not isinstance(item, dict) or len(result) >= 10:
                continue
            selector = str(item.get("tag") or "")
            cls = str(item.get("cls") or "").strip()
            if cls:
                selector += "." + ".".join(cls.split()[:2])
            ident = str(item.get("id") or "")
            if ident:
                selector += "#" + ident
            vis = "可见" if item.get("visible") else "隐藏"
            text = scrub_message(str(item.get("text") or ""), 40)
            entry = f"{selector}({vis})" + (f":{text}" if text else "")
            result.append(scrub_message(entry, 90))
        return result

    async def _security_verification_detail(self, page: Any) -> str:
        """检测企业微信验证码/滑块/安全验证形态（验证码面板、确认按钮、验证类元素/iframe）。"""
        from playwright.async_api import Error as PlaywrightError

        hits: list[str] = []
        for selector in (
            ".receive_captcha_panel",
            ".confirm_btn",
            "[class*='captcha']",
            "[class*='Captcha']",
            "[class*='slider']",
            "[class*='Slider']",
            "[class*='verify']",
            "[class*='Verify']",
        ):
            locator = page.locator(selector).first
            try:
                if await locator.count() > 0 and await locator.is_visible():
                    hits.append(selector)
                    break
            except PlaywrightError:
                continue
        if not hits:
            try:
                frames = list(getattr(page, "frames", []) or [])
            except Exception:  # noqa: BLE001
                frames = []
            for frame in frames[1:]:
                try:
                    url = str(getattr(frame, "url", "") or "")
                except Exception:  # noqa: BLE001
                    url = ""
                low = url.lower()
                if any(key in low for key in ("captcha", "verify", "slider")):
                    hits.append("iframe:" + url_diag(url))
                    break
        if not hits:
            return ""
        return "检测到 " + "、".join(hits[:2])

    async def _receive_message_hint(self, page: Any) -> str:
        """检测页面是否可见「接收消息 / 设置 API 接收 / EncodingAESKey」等文案。

        企业微信自建应用首次保存「企业可信IP」前需要先配置「接收消息 → 设置 API 接收」
        （URL / Token / EncodingAESKey），否则点确定不会发出保存请求、弹窗不关闭。
        """
        from playwright.async_api import Error as PlaywrightError

        try:
            body = await page.locator("body").inner_text(timeout=600)
        except PlaywrightError:
            return ""
        compact = " ".join(str(body).split())
        for key in ("设置API接收", "设置 API 接收", "API接收", "API 接收", "EncodingAESKey", "接收消息"):
            idx = compact.find(key)
            if idx >= 0:
                start = max(0, idx - 12)
                return scrub_message(compact[start : idx + 44], 60)
        return ""

    async def _frames_summary(self, page: Any) -> str:
        try:
            frames = list(getattr(page, "frames", []) or [])
        except Exception:  # noqa: BLE001
            frames = []
        items: list[str] = []
        for frame in frames[:4]:
            try:
                url = str(getattr(frame, "url", "") or "")
            except Exception:  # noqa: BLE001
                url = ""
            diag = url_diag(url)
            if diag not in items:
                items.append(diag)
        return "frames=" + (scrub_message("；".join(items), 120) if items else "空")

    async def _popup_pages_summary(self, pages: list[Any]) -> str:
        if not pages:
            return "新窗口=无"
        items: list[str] = []
        for popup in pages[:3]:
            try:
                url = str(getattr(popup, "url", "") or "")
            except Exception:  # noqa: BLE001
                url = ""
            items.append(url_diag(url))
        return "新窗口=" + scrub_message("、".join(items), 100)

    async def _iframes_summary(self, page: Any) -> str:
        from playwright.async_api import Error as PlaywrightError

        try:
            frames = page.locator("iframe")
            count = await frames.count()
        except PlaywrightError:
            return "iframe=读取失败"
        if count == 0:
            return "iframe=0"
        srcs: list[str] = []
        for index in range(min(count, 3)):
            item = frames.nth(index)
            try:
                src = str(await item.get_attribute("src") or "")
            except PlaywrightError:
                src = ""
            srcs.append(url_diag(src) if src else "空")
        return f"iframe={count}({'、'.join(srcs)})"

    async def _page_hint_texts(self, page: Any) -> list[str]:
        """收集页面上可见的 toast/提示类元素文字（少量、截断，仅用于诊断）。"""
        from playwright.async_api import Error as PlaywrightError

        texts: list[str] = []
        for selector in _PAGE_HINT_SELECTORS:
            try:
                locator = page.locator(selector)
                count = min(await locator.count(), 6)
            except PlaywrightError:
                continue
            for index in range(count):
                item = locator.nth(index)
                try:
                    if not await item.is_visible():
                        continue
                    text = scrub_message(await item.inner_text(timeout=300), 40)
                except PlaywrightError:
                    continue
                if text and text not in texts:
                    texts.append(text)
                if len(texts) >= 4:
                    return texts
        return texts

    async def _ip_dialog_diag(
        self,
        page: Any,
        textarea: Any = None,
        *,
        write_note: str = "",
        network: list[dict[str, Any]] | None = None,
        websockets: list[str] | None = None,
        probe: dict[str, Any] | None = None,
        dialogs: list[dict[str, str]] | None = None,
        popups: list[Any] | None = None,
    ) -> str:
        """可信 IP 弹窗失败诊断（只含状态/截断文本/去 query 的请求摘要，不含 Cookie/Token/headers/整页 HTML）。"""
        from playwright.async_api import Error as PlaywrightError

        parts: list[str] = []
        dialog = await self._resolve_visible(page, DIALOG_SELECTORS)
        visible_ta = await self._resolve_visible(page, TEXTAREA_SELECTORS)
        parts.append("弹窗=" + ("打开" if (dialog is not None or visible_ta is not None) else "未找到或已关闭"))

        candidate = visible_ta or textarea
        if candidate is None:
            parts.append("编辑框=未找到")
        else:
            selector_hit = TEXTAREA_SELECTOR
            for selector in TEXTAREA_SELECTORS:
                try:
                    if await page.locator(selector).count() > 0:
                        selector_hit = selector
                        break
                except PlaywrightError:
                    continue
            try:
                meta = await candidate.evaluate(
                    """el => ({
                        visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length),
                        disabled: !!el.disabled,
                        readonly: !!el.readOnly
                    })"""
                )
                flags: list[str] = []
                if not meta.get("visible"):
                    flags.append("不可见")
                if meta.get("disabled"):
                    flags.append("disabled")
                if meta.get("readonly"):
                    flags.append("readonly")
                if not flags:
                    flags.append("可见可编辑")
                parts.append(f"编辑框[{selector_hit}]={'/'.join(flags)}")
            except PlaywrightError:
                parts.append(f"编辑框[{selector_hit}]=读取失败")

        parts.append("确定按钮=" + await self._confirm_button_state(page))
        if write_note:
            parts.append(write_note)

        # 网络/请求摘要尽量靠前，保证即使事件消息被截断也能看到关键证据
        if network is not None:
            parts.append(_format_network_diag(network, websockets))

        if probe:
            before = probe.get("confirm_before") or {}
            hit = str(probe.get("hit") or "")
            if hit:
                ctext = str(before.get("text") or "")
                cclass = str(before.get("className") or "").split(" ")[0].strip() if before.get("className") else ""
                matched = bool((ctext and ctext in hit) or (cclass and cclass in hit))
                parts.append("点击命中=" + hit + ("(命中确定按钮)" if matched else "(未命中确定按钮)"))
            actions = [str(a) for a in (probe.get("actions") or [])]
            parts.append("探测=" + (scrub_message("；".join(actions), 120) if actions else "无"))

        security = await self._security_verification_detail(page)
        parts.append("安全验证=" + (security or "无"))

        if dialogs:
            counts: dict[str, int] = {}
            order: list[str] = []
            for d in dialogs[:5]:
                key = f"{d.get('type') or '?'}「{d.get('message') or ''}」"
                if key not in counts:
                    counts[key] = 0
                    order.append(key)
                counts[key] += 1
            items = [f"{k}×{counts[k]}" if counts[k] > 1 else k for k in order]
            parts.append("原生对话框=" + scrub_message("；".join(items[:3]), 100))
        else:
            parts.append("原生对话框=无")

        hint_texts = await self._page_hint_texts(page)
        if hint_texts:
            parts.append("页面提示=" + scrub_message("、".join(hint_texts), 90))

        dialog_text = ""
        button_texts: list[str] = []
        if dialog is not None:
            try:
                dialog_text = scrub_message(await dialog.inner_text(timeout=500), 170)
            except PlaywrightError:
                dialog_text = ""
            nodes = dialog.locator("button, a, [role='button'], input[type='button'], input[type='submit']")
            try:
                count = min(await nodes.count(), 12)
            except PlaywrightError:
                count = 0
            for index in range(count):
                node = nodes.nth(index)
                try:
                    if not await node.is_visible():
                        continue
                    text = scrub_message(await node.inner_text(timeout=300), 24)
                except PlaywrightError:
                    continue
                if text and text not in button_texts:
                    button_texts.append(text)
                if len(button_texts) >= 8:
                    break
        elif visible_ta is not None:
            # 真实页面弹窗容器类名未必匹配 DIALOG_SELECTORS：从编辑框向上找最近的 dialog/popup 容器
            try:
                fallback = await visible_ta.evaluate(
                    """el => {
                        const box = el.closest("[class*='dialog'], [class*='Dialog'], [class*='popup']," +
                            " [class*='Popup'], [role='dialog'], [class*='modal'], [class*='Modal']")
                            || el.parentElement;
                        if (!box) return {text: '', buttons: []};
                        const text = ((box.innerText || '') + '').replace(/\\s+/g, ' ').trim().slice(0, 170);
                        const btns = Array.from(box.querySelectorAll(
                            "button, a, [role='button'], input[type='button'], input[type='submit']"))
                            .filter(b => { const r = b.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
                            .map(b => ((b.innerText || b.value || '') + '').trim())
                            .filter(t => t && t.length <= 24);
                        return {text, buttons: btns.slice(0, 8)};
                    }"""
                )
            except PlaywrightError:
                fallback = {}
            if isinstance(fallback, dict):
                dialog_text = scrub_message(str(fallback.get("text") or ""), 170)
                raw_btns = fallback.get("buttons")
                if isinstance(raw_btns, list):
                    button_texts = [scrub_message(str(t), 24) for t in raw_btns if str(t).strip()][:8]
        if dialog_text:
            parts.append("弹窗文字=" + dialog_text)
        if button_texts:
            parts.append("弹窗文案=" + scrub_message("、".join(button_texts), 70))

        receive_hint = await self._receive_message_hint(page)
        if receive_hint:
            parts.append("接收消息=" + receive_hint)

        dom_items = await self._dom_summary(page)
        if dom_items:
            parts.append("DOM=" + scrub_message("；".join(dom_items), 300))

        parts.append(await self._frames_summary(page))
        parts.append(await self._popup_pages_summary(popups or []))
        parts.append(await self._iframes_summary(page))

        error_text = await self._visible_error_text(page)
        if error_text:
            parts.append("错误提示=" + error_text)
        return "；".join(parts) + "；" + await page_diag(page)

    async def _wait_textarea_ready(self, page: Any, timeout_s: float) -> tuple[Any | None, str]:
        """等待可见的 textarea 并确认其真正可编辑（不只是可见）。

        一旦可编辑立即返回 (locator, "editable")；超时返回
        (最后一个可见 locator 或 None, "not_editable" 或 "missing")。
        """
        from playwright.async_api import Error as PlaywrightError

        deadline = time.monotonic() + max(0.2, timeout_s)
        while True:
            locator = await self._resolve_visible(page, TEXTAREA_SELECTORS)
            if locator is not None:
                try:
                    if await locator.is_editable():
                        return locator, "editable"
                except PlaywrightError:
                    pass
            if time.monotonic() >= deadline:
                return locator, ("not_editable" if locator is not None else "missing")
            await asyncio.sleep(0.15)

    async def _close_dialog_quietly(self, page: Any) -> None:
        from playwright.async_api import Error as PlaywrightError

        try:
            cancel = await self._resolve_visible(page, CANCEL_SELECTORS)
            if cancel is not None:
                await cancel.click(timeout=2000)
                return
        except PlaywrightError:
            pass
        try:
            await page.keyboard.press("Escape")
        except PlaywrightError:
            pass

    async def update_app(self, app_id: str, ips: list[str]) -> UpdateResult:
        """把 ips 合并进应用已有可信 IP 并确认保存结果；失败时归类（category）。"""
        result = await self._update_app_impl(app_id, ips)
        if not result.ok and not result.category:
            result.category = classify_update_failure(result.message)
        return result

    async def _update_app_impl(self, app_id: str, ips: list[str]) -> UpdateResult:
        """把 ips 合并进应用已有可信 IP 并确认保存结果。"""
        from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

        storage_state = self.session.load()
        if storage_state is None:
            raise SessionExpiredError("尚未登录企业微信管理后台")

        context = await self.browser.new_context(storage_state=storage_state)
        try:
            page = await context.new_page()
            # 点击「确定」后全量记录请求/响应/WebSocket（只记 method、host+path（去 query）、
            # resource_type、状态与 JSON 的 errcode/errmsg；绝不记 headers、Cookie、请求体或响应正文）
            network: list[dict[str, Any]] = []
            network_tasks: list[asyncio.Task[Any]] = []
            request_map: dict[int, dict[str, Any]] = {}
            websockets: list[str] = []
            native_dialogs: list[dict[str, str]] = []
            popup_pages: list[Any] = []
            capture_network = {"on": False}

            def _record_request(request: Any) -> dict[str, Any] | None:
                try:
                    if len(network) >= 30:
                        return None
                    entry: dict[str, Any] = {
                        "method": request.method,
                        "url": request.url,
                        "resource_type": request.resource_type,
                        "status": None,
                        "errcode": None,
                        "errmsg": "",
                    }
                except Exception:  # noqa: BLE001
                    return None
                network.append(entry)
                request_map[id(request)] = entry
                return entry

            def _on_request(request: Any) -> None:
                if capture_network["on"]:
                    _record_request(request)

            def _on_response(response: Any) -> None:
                if not capture_network["on"]:
                    return
                try:
                    request = response.request
                    entry = request_map.get(id(request))
                    if entry is None:
                        entry = _record_request(request)
                    if entry is None:
                        return
                    entry["status"] = response.status
                except Exception:  # noqa: BLE001
                    return
                item, resp = entry, response

                async def _read_json() -> None:
                    try:
                        payload = await resp.json()
                    except Exception:  # noqa: BLE001 - 非 JSON 响应不影响主流程
                        return
                    try:
                        code, msg = _extract_errcode(payload)
                        if code is not None:
                            item["errcode"] = code
                            item["errmsg"] = scrub_message(msg, 80)
                    except Exception:  # noqa: BLE001
                        return

                try:
                    network_tasks.append(asyncio.create_task(_read_json()))
                except RuntimeError:
                    pass

            def _on_requestfailed(request: Any) -> None:
                if not capture_network["on"]:
                    return
                try:
                    entry = request_map.get(id(request))
                    if entry is not None and entry.get("status") is None:
                        entry["status"] = "failed"
                except Exception:  # noqa: BLE001
                    pass

            def _on_websocket(ws: Any) -> None:
                if not capture_network["on"]:
                    return
                try:
                    url = ws.url
                except Exception:  # noqa: BLE001
                    return
                if len(websockets) < 5:
                    websockets.append(url_diag(str(url)))

            def _on_dialog(dialog: Any) -> None:
                try:
                    dtype = str(getattr(dialog, "type", "") or "")
                    text = scrub_message(str(getattr(dialog, "message", "") or ""), 40)
                except Exception:  # noqa: BLE001
                    dtype, text = "", ""
                if len(native_dialogs) < 5:
                    native_dialogs.append({"type": dtype, "message": text})
                try:
                    asyncio.get_running_loop().create_task(dialog.accept())
                except Exception:  # noqa: BLE001 - 对话框处理失败不影响主流程
                    pass

            def _on_page(new_page: Any) -> None:
                try:
                    if len(popup_pages) < 5:
                        popup_pages.append(new_page)
                except Exception:  # noqa: BLE001
                    pass

            context.on("page", _on_page)
            page.on("dialog", _on_dialog)
            page.on("request", _on_request)
            page.on("response", _on_response)
            page.on("requestfailed", _on_requestfailed)
            page.on("websocket", _on_websocket)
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

            write_note = ""
            probe_state: dict[str, Any] = {"actions": []}

            async def _diag(ta: Any = None) -> str:
                await self._flush_network(network_tasks)
                return await self._ip_dialog_diag(
                    page,
                    ta,
                    write_note=write_note,
                    network=network,
                    websockets=websockets,
                    probe=probe_state,
                    dialogs=native_dialogs,
                    popups=popup_pages,
                )

            try:
                textarea = await self._open_ip_config_dialog(page)
                # 弹窗加载/重渲染后可能换了节点：读取前重新定位一次
                textarea = await self._resolve_visible(page, TEXTAREA_SELECTORS) or textarea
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

                expected_value = join_trusted_ips(merged, self.settings.trusted_ip_separator)
                await self._write_textarea(page, textarea, expected_value)
                textarea = await self._resolve_visible(page, TEXTAREA_SELECTORS) or textarea
                actual_value = await self._textarea_value(textarea)
                write_note = (
                    f"写入校验={'一致' if actual_value == expected_value else '不一致'}"
                    f"(期望{len(expected_value)}字/实际{len(actual_value)}字)"
                )
                confirm = await self._resolve_visible(page, CONFIRM_SELECTORS)
                if confirm is None:
                    diag = await _diag(textarea)
                    await self._close_dialog_quietly(page)
                    return UpdateResult(False, "未找到「确定」按钮，无法保存可信 IP：" + diag)
                probe_state["confirm_before"] = await self._confirm_button_detail(confirm)
                capture_network["on"] = True
                try:
                    await confirm.click(timeout=max(2000, self.action_timeout_ms))
                except PlaywrightError:
                    try:
                        await confirm.evaluate("el => el.click()")
                    except PlaywrightError:
                        return UpdateResult(
                            False,
                            "无法点击「确定」按钮保存可信 IP：" + await _diag(textarea),
                        )
                probe_state["hit"] = await self._hit_test_confirm(
                    page, (probe_state.get("confirm_before") or {}).get("rect")
                )

                closed_state, detail = await self._wait_dialog_closed_or_error(
                    page, network=network, network_tasks=network_tasks, probe=probe_state
                )
                await self._flush_network(network_tasks)
                if closed_state == "security":
                    diag = await _diag(textarea)
                    await self._close_dialog_quietly(page)
                    return UpdateResult(
                        False,
                        "企业微信要求安全验证，请在管理后台手动保存一次该应用的可信 IP（"
                        + detail
                        + "）；"
                        + diag,
                    )
                if closed_state == "error":
                    diag = await _diag(textarea)
                    await self._close_dialog_quietly(page)
                    return UpdateResult(False, "保存后配置弹窗未关闭：" + detail + "；" + diag)
                if closed_state == "timeout":
                    hint = ""
                    if not network:
                        hint = (
                            "；提示=点击确定后未发出任何保存请求：若该应用是新添加的自建应用，"
                            "请先在管理后台为该应用配置「接收消息 → 设置 API 接收」"
                            "（URL / Token / EncodingAESKey），未配置时企业微信不允许保存可信 IP；"
                            "配置后再点「立即更新可信 IP」重试"
                        )
                    return UpdateResult(
                        False,
                        "保存后配置弹窗未关闭（等待 "
                        f"{round(self._confirm_wait_seconds())} 秒，可能页面卡顿或校验拦截）："
                        + await _diag(textarea)
                        + hint,
                    )
                if closed_state == "saved_open":
                    # 保存接口已返回成功但弹窗没关：收起弹窗并重新打开回读校验
                    await self._close_dialog_quietly(page)
                    try:
                        textarea_again = await self._reopen_dialog_after_reload(page)
                        textarea_again = (
                            await self._resolve_visible(page, TEXTAREA_SELECTORS) or textarea_again
                        )
                        after_text = await textarea_again.input_value()
                    except UpdateFlowError as exc:
                        return UpdateResult(
                            False,
                            "保存接口返回成功但弹窗未关闭，且无法重新打开配置弹窗确认："
                            + str(exc)
                            + "；"
                            + await _diag(None),
                        )
                    except PlaywrightError as exc:
                        return UpdateResult(
                            False,
                            "保存接口返回成功但弹窗未关闭，且无法重新打开配置弹窗确认："
                            + scrub_message(str(exc), 120)
                            + "；"
                            + await _diag(None),
                        )
                    after_ips = parse_ipv4s(after_text)
                    missing = [ip for ip in merged if ip not in after_ips]
                    if missing:
                        diag = await _diag(None)
                        await self._close_dialog_quietly(page)
                        current = "、".join(after_ips) if after_ips else "空"
                        return UpdateResult(
                            False,
                            "保存接口返回成功但回读校验失败：缺少 "
                            f"{'、'.join(missing)}（当前可信 IP：{current}）；"
                            + diag,
                        )
                    await self._close_dialog_quietly(page)
                    return UpdateResult(
                        True,
                        f"可信 IP 已更新：{join_trusted_ips(after_ips, '、')}",
                        changed=True,
                    )

                # 确认保存成功：重新打开弹窗回读
                try:
                    textarea_again = await self._open_ip_config_dialog(page)
                    textarea_again = (
                        await self._resolve_visible(page, TEXTAREA_SELECTORS) or textarea_again
                    )
                    after_text = await textarea_again.input_value()
                except UpdateFlowError as exc:
                    return UpdateResult(
                        False, "保存后无法重新打开配置弹窗，无法确认保存结果：" + str(exc)
                    )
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
                return UpdateResult(
                    False,
                    "操作超时："
                    + scrub_message(str(exc), 120)
                    + "；"
                    + await _diag(None),
                )
            except PlaywrightError as exc:
                return UpdateResult(
                    False,
                    "浏览器操作失败："
                    + scrub_message(str(exc), 120)
                    + "；"
                    + await _diag(None),
                )
        finally:
            try:
                await context.close()
            except Exception:  # noqa: BLE001
                pass
