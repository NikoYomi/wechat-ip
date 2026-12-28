"""企业微信应用消息通知：登录失效时自动推送登录二维码。

- WeComNotifier：直接用 httpx 调企业微信 API（gettoken 缓存、message/send、media/upload），
  不引入额外 SDK。任何异常消息都不包含 corpsecret / access_token / URL 查询串。
- NotifyCoordinator：监听会话失效事件，驱动共享的 LoginManager 生成二维码并通过企业微信
  推送；二维码过期按上限自动重发；扫码进入短信验证/登录成功时推送对应提示；
  用户主动「退出登录」后不自动触发。
- 配置存 SQLite kv（`notify_settings`），环境变量提供默认值；Secret 只写不读。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from .config import Settings
from .db import Database
from .session import SessionStore
from .wecom import is_user_config_failure, scrub_message
from .wecom_crypto import validate_callback_aes_key, validate_callback_token

logger = logging.getLogger(__name__)

DEFAULT_API_ORIGIN = "https://qyapi.weixin.qq.com"
NOTIFY_KV_KEY = "notify_settings"
SITE_HINT_KV_KEY = "site_origin_hint"
LOGOUT_SUPPRESS_KV_KEY = "notify_logout_suppressed"
NOTIFY_IP_MARKER_KV_KEY = "notify_last_ip_notified"
# 「需要用户手动配置」类失败提醒的节流标记：{app_id: category}（同一应用同一类别只通知一次）
NOTIFY_USER_CONFIG_MARKER_KV_KEY = "notify_user_config_notified"

# access_token 无效 / 过期：清掉缓存并重试一次
_TOKEN_INVALID_ERRCODES = (40014, 42001)
_ALLOWED_PATCH_KEYS = {
    "enabled",
    "corpid",
    "agent_id",
    "secret",
    "touser",
    "base_url",
    "callback_token",
    "callback_aes_key",
    "notify_on_ip_update",
}
_TOUSER_RE = re.compile(r"@all|[A-Za-z0-9_.@-]+(\|[A-Za-z0-9_.@-]+)*")


class NotifyError(Exception):
    """企业微信通知 API 调用失败（消息可直接展示给用户，不含敏感信息）。"""

    def __init__(self, message: str, errcode: int | None = None) -> None:
        super().__init__(message)
        self.errcode = errcode


@dataclass
class NotifyConfig:
    enabled: bool = False
    corpid: str = ""
    agent_id: int | None = None
    secret: str = ""
    touser: str = "@all"
    base_url: str = ""
    callback_token: str = ""
    callback_aes_key: str = ""
    notify_on_ip_update: bool = True
    max_qr_pushes: int = 5
    min_interval: int = 30

    @property
    def configured(self) -> bool:
        return bool(self.corpid and self.agent_id and self.secret and self.touser)

    @property
    def callback_configured(self) -> bool:
        """接收消息回调是否可用（Token + EncodingAESKey + 企业ID 均已配置）。"""
        return bool(
            self.callback_token
            and validate_callback_token(self.callback_token)
            and self.callback_aes_key
            and validate_callback_aes_key(self.callback_aes_key)
            and self.corpid
        )

    def missing_fields(self) -> list[str]:
        missing: list[str] = []
        if not self.corpid:
            missing.append("企业ID")
        if not self.agent_id:
            missing.append("应用 AgentId")
        if not self.secret:
            missing.append("应用 Secret")
        if not self.touser:
            missing.append("接收人")
        return missing


def _cfg_from_overrides(settings: Settings, overrides: dict[str, Any] | None) -> NotifyConfig:
    cfg = NotifyConfig(
        enabled=settings.notify_enabled,
        corpid=(settings.notify_corpid or "").strip(),
        agent_id=settings.notify_agent_id or None,
        secret=(settings.notify_secret or "").strip(),
        touser=(settings.notify_touser or "@all").strip() or "@all",
        base_url=(settings.notify_base_url or "").strip().rstrip("/"),
        callback_token=(settings.notify_callback_token or "").strip(),
        callback_aes_key=(settings.notify_callback_aes_key or "").strip(),
        notify_on_ip_update=bool(settings.notify_on_ip_update),
        max_qr_pushes=settings.notify_max_qr_pushes,
        min_interval=settings.notify_min_interval,
    )
    if isinstance(overrides, dict):
        if isinstance(overrides.get("enabled"), bool):
            cfg.enabled = overrides["enabled"]
        if isinstance(overrides.get("corpid"), str) and overrides["corpid"].strip():
            cfg.corpid = overrides["corpid"].strip()
        agent = overrides.get("agent_id")
        if isinstance(agent, int) and not isinstance(agent, bool) and agent > 0:
            cfg.agent_id = agent
        if isinstance(overrides.get("secret"), str) and overrides["secret"].strip():
            cfg.secret = overrides["secret"].strip()
        if isinstance(overrides.get("touser"), str) and overrides["touser"].strip():
            cfg.touser = overrides["touser"].strip()
        if isinstance(overrides.get("base_url"), str):
            # 旧版本 UI 可能把 base_url 存成了空串；空串表示「未设置」，回退使用环境变量
            # WECHATIP_NOTIFY_BASE_URL 的默认值（否则环境变量里的公网地址会被空串顶掉）。
            stored_base = overrides["base_url"].strip().rstrip("/")
            if stored_base:
                cfg.base_url = stored_base
        if isinstance(overrides.get("callback_token"), str) and overrides["callback_token"].strip():
            cfg.callback_token = overrides["callback_token"].strip()
        if isinstance(overrides.get("callback_aes_key"), str) and overrides["callback_aes_key"].strip():
            cfg.callback_aes_key = overrides["callback_aes_key"].strip()
        if isinstance(overrides.get("notify_on_ip_update"), bool):
            cfg.notify_on_ip_update = overrides["notify_on_ip_update"]
    return cfg


def load_notify_config(settings: Settings, db: Database) -> NotifyConfig:
    """环境变量默认值 + SQLite kv 覆盖（kv 优先）。"""
    return _cfg_from_overrides(settings, db.get_kv(NOTIFY_KV_KEY))


def public_notify_settings(cfg: NotifyConfig, *, active: bool = False, pushes: int = 0) -> dict[str, Any]:
    """可安全返回给前端的通知设置（绝不包含 Secret 明文）。"""
    return {
        "enabled": cfg.enabled,
        "corpid": cfg.corpid,
        "agent_id": cfg.agent_id,
        "touser": cfg.touser,
        "base_url": cfg.base_url,
        "has_secret": bool(cfg.secret),
        "configured": cfg.configured,
        "has_callback_token": bool(cfg.callback_token),
        "has_callback_aes_key": bool(cfg.callback_aes_key),
        "callback_configured": cfg.callback_configured,
        "notify_on_ip_update": cfg.notify_on_ip_update,
        "max_qr_pushes": cfg.max_qr_pushes,
        "min_interval": cfg.min_interval,
        "active": active,
        "pushes": pushes,
    }


def decode_qr_data_url(data_url: str | None) -> bytes | None:
    if not data_url or not isinstance(data_url, str) or not data_url.startswith("data:"):
        return None
    header, sep, payload = data_url.partition(",")
    if not sep or ";base64" not in header:
        return None
    try:
        return base64.b64decode(payload)
    except Exception:  # noqa: BLE001
        return None


def _format_errcode(prefix: str, errcode: int, errmsg: Any) -> str:
    text = scrub_message(str(errmsg or ""), 160)
    return f"{prefix}（errcode {errcode}）：{text}" if text else f"{prefix}（errcode {errcode}）"


class WeComNotifier:
    """企业微信应用消息 API 的最小客户端（httpx）。"""

    def __init__(
        self,
        api_origin: str = DEFAULT_API_ORIGIN,
        *,
        now: Callable[[], float] = time.time,
        timeout: float = 10.0,
    ) -> None:
        self.api_origin = (api_origin or DEFAULT_API_ORIGIN).rstrip("/")
        self.now = now
        self.timeout = timeout
        self._tokens: dict[tuple[str, str], tuple[str, float]] = {}
        self._client: Any = None

    def _get_client(self) -> Any:
        import httpx

        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self.timeout)
        return self._client

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(Exception):
                await client.close()

    # ---------- 底层请求 ----------
    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        import httpx

        url = self.api_origin + path
        try:
            response = await self._get_client().request(
                method, url, params=params, json=json_body, files=files
            )
        except httpx.TimeoutException as exc:
            # 注意：异常消息里可能带完整 URL（含 corpsecret/token），这里只给通用文案
            raise NotifyError("请求企业微信 API 超时") from exc
        except httpx.HTTPError as exc:
            raise NotifyError("无法连接企业微信 API（网络错误）") from exc
        if response.status_code != 200:
            raise NotifyError(f"企业微信 API 返回 HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise NotifyError("企业微信 API 返回了无法解析的内容") from exc
        if not isinstance(payload, dict):
            raise NotifyError("企业微信 API 返回了无法解析的内容")
        return payload

    # ---------- access_token ----------
    def invalidate_token(self, corpid: str, secret: str) -> None:
        self._tokens.pop((corpid, secret), None)

    async def get_access_token(self, corpid: str, secret: str, *, force: bool = False) -> str:
        key = (corpid, secret)
        if not force:
            cached = self._tokens.get(key)
            if cached and cached[1] > self.now() + 60:
                return cached[0]
        self._tokens.pop(key, None)
        payload = await self._request(
            "GET",
            "/cgi-bin/gettoken",
            params={"corpid": corpid, "corpsecret": secret},
        )
        errcode = int(payload.get("errcode") or 0)
        if errcode != 0:
            raise NotifyError(
                _format_errcode("获取企业微信 access_token 失败", errcode, payload.get("errmsg")),
                errcode,
            )
        token = str(payload.get("access_token") or "")
        if not token:
            raise NotifyError("企业微信未返回 access_token")
        expires_in = payload.get("expires_in")
        ttl = int(expires_in) if isinstance(expires_in, (int, float)) and expires_in > 0 else 7200
        self._tokens[key] = (token, self.now() + ttl)
        return token

    async def _call_with_token(self, cfg: NotifyConfig, call) -> dict[str, Any]:
        """带 token 调用；遇到 token 失效（40014/42001）时刷新后重试一次。"""
        last_error: NotifyError | None = None
        for attempt in range(2):
            token = await self.get_access_token(cfg.corpid, cfg.secret, force=(attempt > 0))
            payload = await call(token)
            errcode = int(payload.get("errcode") or 0)
            if errcode in _TOKEN_INVALID_ERRCODES and attempt == 0:
                self.invalidate_token(cfg.corpid, cfg.secret)
                last_error = NotifyError(
                    _format_errcode("企业微信 access_token 失效", errcode, payload.get("errmsg")),
                    errcode,
                )
                continue
            if errcode != 0:
                raise NotifyError(
                    _format_errcode("企业微信接口返回错误", errcode, payload.get("errmsg")),
                    errcode,
                )
            return payload
        raise last_error or NotifyError("企业微信 access_token 失效", 40014)

    # ---------- 消息发送 ----------
    async def _send_message(self, cfg: NotifyConfig, msgtype: str, content: dict[str, Any]) -> None:
        body = {
            "touser": cfg.touser,
            "msgtype": msgtype,
            "agentid": cfg.agent_id,
            msgtype: content,
            "safe": 0,
        }

        async def call(token: str) -> dict[str, Any]:
            return await self._request(
                "POST",
                "/cgi-bin/message/send",
                params={"access_token": token},
                json_body=body,
            )

        result = await self._call_with_token(cfg, call)
        invalid = str(result.get("invaliduser") or "").strip()
        if invalid:
            raise NotifyError(f"接收人无效：{invalid}（请检查接收人设置）")

    async def send_text(self, cfg: NotifyConfig, content: str) -> None:
        await self._send_message(cfg, "text", {"content": content})

    async def send_textcard(
        self,
        cfg: NotifyConfig,
        *,
        title: str,
        description: str,
        url: str,
        btntxt: str = "打开 WeChatIP",
    ) -> None:
        await self._send_message(
            cfg,
            "textcard",
            {"title": title, "description": description, "url": url, "btntxt": btntxt},
        )

    async def upload_image(self, cfg: NotifyConfig, png_bytes: bytes, filename: str = "wechatip_qrcode.png") -> str:
        async def call(token: str) -> dict[str, Any]:
            return await self._request(
                "POST",
                "/cgi-bin/media/upload",
                params={"access_token": token, "type": "image"},
                files={"media": (filename, png_bytes, "image/png")},
            )

        result = await self._call_with_token(cfg, call)
        media_id = str(result.get("media_id") or "")
        if not media_id:
            raise NotifyError("企业微信未返回图片 media_id")
        return media_id

    async def send_image(self, cfg: NotifyConfig, media_id: str) -> None:
        await self._send_message(cfg, "image", {"media_id": media_id})

    async def send_test(self, cfg: NotifyConfig) -> tuple[bool, str]:
        """发送测试消息（使用已保存的配置），返回 (是否成功, 中文说明)。"""
        if not cfg.configured:
            return False, "请先填写：" + "、".join(cfg.missing_fields())
        content = "WeChatIP 企业微信通知测试：配置成功，登录失效时将通过本应用推送登录二维码。"
        if cfg.base_url:
            content += f" 站点地址：{cfg.base_url}"
        try:
            await self.send_text(cfg, content)
        except NotifyError as exc:
            return False, f"发送失败：{exc}"
        return True, "测试消息已发送，请在企业微信中查看"


class NotifyCoordinator:
    """把「会话失效」事件变成「自动生成二维码 + 企业微信推送 + 过期重发 + 结果提示」。"""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        session: SessionStore,
        scheduler: Any,
        login: Any,
        *,
        notifier: WeComNotifier | None = None,
        now: Callable[[], float] = time.time,
        poll_interval: float = 0.5,
    ) -> None:
        self.settings = settings
        self.db = db
        self.session = session
        self.scheduler = scheduler
        self.login = login
        self.notifier = notifier or WeComNotifier(settings.wecom_api_origin, now=now)
        self.now = now
        self.poll_interval = poll_interval

        self._task: asyncio.Task[None] | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._mode = "idle"
        self._pushes = 0
        self._last_push_at: float | None = None
        self._pushed_expires_at: float | None = None
        self._captcha_notified = False
        self._success_notified = False
        self._error_retries = 0
        self._exhausted = False
        # 回调「登录」命令触发的定向推送：二维码/提示只发给发消息的用户；
        # 普通登录失效通知为 None（发给配置的 touser）。
        self._target_touser: str | None = None
        self._command_target: str | None = None
        self._reuse_existing_qr = False

    # ---------- 配置 ----------
    def config(self) -> NotifyConfig:
        return load_notify_config(self.settings, self.db)

    @property
    def is_notifying(self) -> bool:
        return self._mode == "notifying"

    @property
    def pushes(self) -> int:
        return self._pushes

    def public_settings(self) -> dict[str, Any]:
        return public_notify_settings(
            self.config(), active=self.is_notifying, pushes=self._pushes
        )

    def _suppressed(self) -> bool:
        return bool(self.db.get_kv(LOGOUT_SUPPRESS_KV_KEY))

    def site_base_url(self) -> str:
        cfg = self.config()
        base = cfg.base_url or str(self.db.get_kv(SITE_HINT_KV_KEY) or "")
        base = base.strip().rstrip("/")
        return base or "http://localhost:8723"

    def login_link(self) -> str:
        return f"{self.site_base_url()}/?login=1"

    async def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        """校验并保存通知设置（Secret 留空表示保持不变），返回公开设置。"""
        if not isinstance(patch, dict):
            raise ValueError("通知设置格式不正确")
        unknown = set(patch) - _ALLOWED_PATCH_KEYS
        if unknown:
            raise ValueError(f"未知的通知设置项：{', '.join(sorted(unknown))}")

        existing = self.db.get_kv(NOTIFY_KV_KEY)
        if not isinstance(existing, dict):
            existing = {}
        new = dict(existing)

        if "enabled" in patch:
            if not isinstance(patch["enabled"], bool):
                raise ValueError("启用开关必须是布尔值")
            new["enabled"] = patch["enabled"]
        if "corpid" in patch:
            value = str(patch["corpid"] or "").strip()
            if not value:
                raise ValueError("企业ID 不能为空")
            if len(value) > 64 or re.search(r"\s", value):
                raise ValueError("企业ID 格式不正确")
            new["corpid"] = value
        if "agent_id" in patch:
            raw = patch["agent_id"]
            if raw is None or isinstance(raw, bool) or str(raw).strip() == "":
                raise ValueError("应用 AgentId 必须为正整数")
            try:
                agent_id = int(str(raw).strip())
            except ValueError as exc:
                raise ValueError("应用 AgentId 必须为正整数") from exc
            if agent_id <= 0 or agent_id > 2**31 - 1:
                raise ValueError("应用 AgentId 必须为正整数")
            new["agent_id"] = agent_id
        if "secret" in patch:
            raw_secret = patch["secret"]
            if raw_secret is not None:
                text = str(raw_secret).strip()
                if text:  # 留空表示保持原有 Secret 不变
                    if len(text) > 256:
                        raise ValueError("应用 Secret 过长")
                    new["secret"] = text
        if "touser" in patch:
            value = str(patch["touser"] or "").strip()
            if not value:
                raise ValueError("接收人不能为空（可填 @all，多个成员用 | 分隔）")
            if len(value) > 1000 or not _TOUSER_RE.fullmatch(value):
                raise ValueError("接收人格式不正确：多个成员用 | 分隔（如 zhangsan|lisi），或填 @all")
            new["touser"] = value
        if "base_url" in patch:
            value = str(patch["base_url"] or "").strip().rstrip("/")
            if value and (not re.match(r"^https?://[^\s/]+", value) or len(value) > 300):
                raise ValueError("站点地址需以 http:// 或 https:// 开头")
            new["base_url"] = value
        callback_touched = "callback_token" in patch or "callback_aes_key" in patch
        if "callback_token" in patch:
            raw_token = patch["callback_token"]
            if raw_token is not None:
                text = str(raw_token).strip()
                if text:  # 留空表示保持原有值不变（与 Secret 相同）
                    if not validate_callback_token(text):
                        raise ValueError(
                            "回调 Token 格式不正确：只能包含字母和数字，长度 1–64 位"
                        )
                    new["callback_token"] = text
        if "callback_aes_key" in patch:
            raw_aes = patch["callback_aes_key"]
            if raw_aes is not None:
                text = str(raw_aes).strip()
                if text:  # 留空表示保持原有值不变
                    if not validate_callback_aes_key(text):
                        raise ValueError(
                            "EncodingAESKey 格式不正确：必须为 43 位 Base64 字符（A–Z、a–z、0–9、+、/）"
                        )
                    new["callback_aes_key"] = text
        if "notify_on_ip_update" in patch:
            if not isinstance(patch["notify_on_ip_update"], bool):
                raise ValueError("更新 IP 通知开关必须是布尔值")
            new["notify_on_ip_update"] = patch["notify_on_ip_update"]

        candidate = _cfg_from_overrides(self.settings, new)
        if callback_touched and (candidate.callback_token or candidate.callback_aes_key):
            if not (
                validate_callback_token(candidate.callback_token)
                and validate_callback_aes_key(candidate.callback_aes_key)
            ):
                raise ValueError(
                    "请同时填写回调 Token 与 EncodingAESKey（两者都填写后才会启用回调）"
                )
        if candidate.enabled and not candidate.configured:
            raise ValueError(
                "启用企业微信通知前请先填写：" + "、".join(candidate.missing_fields())
            )

        previous = self.config()
        self.db.set_kv(NOTIFY_KV_KEY, new)
        if candidate.enabled and not previous.enabled:
            # 重新启用通知：清除「主动退出登录」带来的静默
            self.db.set_kv(LOGOUT_SUPPRESS_KV_KEY, False)
        self._exhausted = False
        self._error_retries = 0
        self.db.add_event(
            "info",
            "system",
            "企业微信通知设置已更新"
            + ("（已启用）" if candidate.enabled else "（未启用）")
            + ("，回调已配置" if candidate.callback_configured else ""),
            ts=self.now(),
        )
        if candidate.enabled and candidate.configured:
            status = self.db.get_kv("session_status") or "none"
            if self.session.load() is None or status in ("none", "expired"):
                await self.handle_session_invalid()
        return self.public_settings()

    # ---------- 触发与状态钩子 ----------
    async def handle_session_invalid(self) -> bool:
        """会话失效/未登录时调用；满足条件则在后台启动通知流程（不阻塞调用方）。"""
        cfg = self.config()
        if not cfg.enabled or not cfg.configured:
            return False
        if self._suppressed() or self._exhausted:
            return False
        if self._task is not None and not self._task.done():
            return False
        self._target_touser = None
        self._command_target = None
        self._reuse_existing_qr = False
        self._task = asyncio.create_task(self._incident_loop())
        return True

    def start_login_for(self, target_user: str) -> dict[str, Any]:
        """回调「登录」命令专用：为指定用户启动一次登录流程并把二维码发给他。

        - 不受「主动退出登录后的静默」与推送次数上限影响（用户显式要求）；
        - 当前已有未过期的二维码（qr_pending）时复用它，不重复生成；
        - 返回 {"ok": True, "reused": bool} 或 {"ok": False, "reason": ...}。
        """
        cfg = self.config()
        if not cfg.configured:
            return {"ok": False, "reason": "not_configured"}
        if self._task is not None and not self._task.done():
            return {"ok": False, "reason": "busy"}
        pub = self.login.to_public() or {}
        expires_at = pub.get("expires_at")
        reuse = (
            pub.get("state") == "qr_pending"
            and bool(pub.get("qr_image"))
            and (expires_at is None or float(expires_at) > self.now())
        )
        self.db.set_kv(LOGOUT_SUPPRESS_KV_KEY, False)
        self._exhausted = False
        self._error_retries = 0
        self._target_touser = (target_user or "").strip() or None
        self._command_target = self._target_touser
        self._reuse_existing_qr = reuse
        self._task = asyncio.create_task(self._incident_loop())
        return {"ok": True, "reused": reuse}

    def handle_login_success(self) -> None:
        """登录成功（无论网页扫码还是通知流程）：恢复通知、清除静默与上限标记。"""
        self.db.set_kv(LOGOUT_SUPPRESS_KV_KEY, False)
        self._exhausted = False
        self._error_retries = 0

    async def handle_logout(self) -> None:
        """用户主动退出登录：取消通知流程并静默，之后不再自动推送。"""
        self.db.set_kv(LOGOUT_SUPPRESS_KV_KEY, True)
        self._exhausted = False
        self._pushes = 0
        self._last_push_at = None
        self._pushed_expires_at = None
        self._target_touser = None
        self._command_target = None
        self._reuse_existing_qr = False
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._mode = "idle"

    async def test_notify(self) -> dict[str, Any]:
        cfg = self.config()
        ok, message = await self.notifier.send_test(cfg)
        self.db.add_event(
            "success" if ok else "error", "system", f"企业微信通知测试：{message}", ts=self.now()
        )
        return {"ok": ok, "message": message}

    # ---------- 生命周期 ----------
    def _track(self, task: asyncio.Task[Any]) -> None:
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def startup(self) -> None:
        """启动时：没有有效会话就立刻推送；有会话文件但未校验则先校验一次。"""
        cfg = self.config()
        if not cfg.enabled or not cfg.configured or self._suppressed() or self._exhausted:
            return
        try:
            status = self.db.get_kv("session_status")
            if self.session.load() is None or status in ("none", "expired"):
                await self.handle_session_invalid()
            elif status == "unknown":
                self._track(asyncio.create_task(self.scheduler.run_keepalive()))
        except Exception as exc:  # noqa: BLE001 - 启动检查失败不影响服务
            logger.warning("启动时检查登录会话失败: %s", scrub_message(str(exc), 150))

    async def shutdown(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        bg = list(self._bg_tasks)
        for item in bg:
            item.cancel()
        for item in bg:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await item
        self._bg_tasks.clear()
        aclose = getattr(self.notifier, "aclose", None)
        if aclose is not None:
            with contextlib.suppress(Exception):
                await aclose()
        self._mode = "idle"

    # ---------- 通知内容 ----------
    def _captcha_text(self) -> str:
        link = self.login_link()
        if self.config().callback_configured:
            return (
                "已扫码，如提示需要短信验证码，请直接回复本消息输入验证码（格式 #123456），"
                f"也可打开 {link} 输入。"
            )
        return (
            f"已扫码，如提示需要短信验证码，请打开 {link} 输入验证码完成登录"
            "（短信验证码需在网页上输入）。"
        )

    def _success_text(self) -> str:
        return "WeChatIP 重新登录成功，Cookie 已恢复保活，可信 IP 将自动同步。"

    def _exhausted_message(self, cfg: NotifyConfig) -> str:
        return (
            f"登录二维码已连续推送 {self._pushes} 次仍未登录（上限 {cfg.max_qr_pushes} 次），"
            f"已暂停自动推送，请手动打开 {self.site_base_url()} 扫码登录"
        )

    # ---------- 推送动作 ----------
    def _target_cfg(self, cfg: NotifyConfig) -> NotifyConfig:
        """回调「登录」命令触发时只发给发消息的用户；普通通知保持配置的 touser。"""
        target = self._target_touser
        if target and target != cfg.touser:
            return replace(cfg, touser=target)
        return cfg

    async def _push_plain(self, content: str, *, event_message: str) -> None:
        cfg = self._target_cfg(self.config())
        try:
            await self.notifier.send_text(cfg, content)
            self.db.add_event("info", "login", event_message, ts=self.now())
        except NotifyError as exc:
            self.db.add_event(
                "warning", "login", f"{event_message}失败：{exc}", ts=self.now()
            )

    def format_ip_update_text(self, info: dict[str, Any]) -> str:
        """IP 变化并更新成功后推送的消息（emoji + 旧/新 IP + 应用名称/ID + 失败项）。"""
        old_ip = str(info.get("old_ip") or "").strip() or "未记录"
        new_ip = str(info.get("new_ip") or "").strip()
        ts = info.get("notified_at")
        lines = [
            "🌐 公网 IP 已变化并更新完成",
            f"📡 旧 IP：{old_ip} → 新 IP：{new_ip}",
        ]
        if isinstance(ts, (int, float)):
            lines.append(f"🕒 时间：{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts))}")
        ok_labels: list[str] = []
        fail_labels: list[str] = []
        for item in info.get("results") or []:
            app_id = str(item.get("app_id") or "")
            app = self.db.get_app(app_id) if app_id else None
            name = (app.name or "").strip() if app is not None else ""
            label = f"{name}（{app_id}）" if name else app_id
            if item.get("ok"):
                ok_labels.append(label)
            else:
                reason = scrub_message(str(item.get("message") or "更新失败"), 80)
                fail_labels.append(f"{label}：{reason}")
        if ok_labels:
            lines.append("✅ 已更新：" + "、".join(ok_labels))
        if fail_labels:
            lines.append("❌ 失败：" + "；".join(fail_labels))
        return "\n".join(lines)

    async def handle_ip_updated(self, info: dict[str, Any]) -> bool:
        """Scheduler 钩子：IP 发生变化且更新流程结束后，按开关推送一次通知。

        条件：通知已启用且配置完整、notify_on_ip_update 开启、本次 IP 确实变化、
        至少一个应用更新成功、同一新 IP 尚未通知过。发送失败只记事件。
        """
        cfg = self.config()
        if not (cfg.enabled and cfg.configured and cfg.notify_on_ip_update):
            return False
        new_ip = str(info.get("new_ip") or "").strip()
        results = [r for r in (info.get("results") or []) if isinstance(r, dict)]
        if not new_ip or not any(r.get("ok") for r in results):
            return False
        if self.db.get_kv(NOTIFY_IP_MARKER_KV_KEY) == new_ip:
            return False
        payload = {**info, "new_ip": new_ip, "notified_at": self.now()}
        text = self.format_ip_update_text(payload)
        # 先记标记：一次 IP 变更只尝试推送一次，避免并发/重试导致重复消息
        self.db.set_kv(NOTIFY_IP_MARKER_KV_KEY, new_ip)
        try:
            await self.notifier.send_text(cfg, text)
        except NotifyError as exc:
            self.db.add_event(
                "warning", "update", f"IP 变更通知发送失败：{exc}", ts=self.now()
            )
            return False
        self.db.add_event(
            "info",
            "update",
            f"已推送公网 IP 变更通知：{payload.get('old_ip') or '未记录'} → {new_ip}",
            ts=self.now(),
        )
        return True

    def format_user_config_required_text(self, items: list[dict[str, Any]]) -> str:
        """保存可信 IP 因「需要用户手动配置」失败时的提醒文案（应用名称/ID + 原因 + 处理步骤）。"""
        lines = ["⚠️ WeChatIP 可信 IP 更新失败，需要你手动配置"]
        for item in items:
            app_id = str(item.get("app_id") or "")
            app = self.db.get_app(app_id) if app_id else None
            name = (app.name or "").strip() if app is not None else ""
            label = f"{name}（{app_id}）" if name else app_id
            reason = scrub_message(str(item.get("message") or "需要到企业微信管理后台手动配置"), 100)
            lines.append(f"📱 应用：{label}")
            lines.append(f"❌ 原因：{reason}")
        lines.append(
            "🛠 请在企业微信管理后台进入该应用 →「接收消息」→「设置 API 接收」，"
            "填写 URL / Token / EncodingAESKey 并保存"
        )
        lines.append(
            "✅ 配好后：在 WeChatIP 网页点「立即更新可信 IP」，或直接在企业微信里发送「更新IP」"
        )
        return "\n".join(lines)

    def _load_user_config_marker(self) -> dict[str, str]:
        raw = self.db.get_kv(NOTIFY_USER_CONFIG_MARKER_KV_KEY)
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v) for k, v in raw.items() if k and v}

    async def handle_user_config_required(self, results: list[dict[str, Any]]) -> bool:
        """Scheduler 钩子：更新结果里出现「需要用户手动配置」类失败时推送一次配置提醒。

        - 发送条件：通知已启用且配置完整、notify_on_ip_update 开启；
        - 节流：同一应用同一类别只通知一次（标记存 kv）；某应用成功或失败类别变化（原因消失）
          时重置该应用的标记；
        - 发送失败只记事件（先记标记，避免每轮重复尝试刷屏）。
        """
        items = [r for r in (results or []) if isinstance(r, dict)]
        marker = self._load_user_config_marker()
        before = dict(marker)

        current_ids = {app.app_id for app in self.db.list_apps()}
        for app_id in list(marker):
            if app_id not in current_ids:  # 应用已删除：清理陈旧标记
                marker.pop(app_id, None)

        pending: list[dict[str, Any]] = []
        for item in items:
            app_id = str(item.get("app_id") or "")
            if not app_id:
                continue
            category = str(item.get("category") or "")
            if item.get("ok") or not is_user_config_failure(category):
                # 成功或失败原因不再是「需要用户配置」：重置该应用的节流标记
                marker.pop(app_id, None)
                continue
            if marker.get(app_id) == category:
                continue
            pending.append(item)

        if not pending:
            if marker != before:
                self.db.set_kv(NOTIFY_USER_CONFIG_MARKER_KV_KEY, marker)
            return False

        cfg = self.config()
        if not (cfg.enabled and cfg.configured and cfg.notify_on_ip_update):
            if marker != before:
                self.db.set_kv(NOTIFY_USER_CONFIG_MARKER_KV_KEY, marker)
            return False

        # 先记标记再发送：同一应用同一类别只尝试通知一次，避免并发/重试导致重复消息
        for item in pending:
            marker[str(item["app_id"])] = str(item.get("category") or "")
        self.db.set_kv(NOTIFY_USER_CONFIG_MARKER_KV_KEY, marker)
        text = self.format_user_config_required_text(pending)
        try:
            await self.notifier.send_text(cfg, text)
        except NotifyError as exc:
            self.db.add_event(
                "warning", "update", f"可信 IP 配置提醒发送失败：{exc}", ts=self.now()
            )
            return False
        app_ids = "、".join(str(item.get("app_id") or "") for item in pending)
        self.db.add_event(
            "info",
            "update",
            f"已推送可信 IP 配置提醒（需要手动配置）：{app_ids}",
            ts=self.now(),
        )
        return True

    async def _maybe_push_qr(self, pub: dict[str, Any], cfg: NotifyConfig) -> None:
        qr_image = pub.get("qr_image")
        expires_at = pub.get("expires_at")
        if not qr_image or not expires_at:
            return
        if expires_at == self._pushed_expires_at:
            return  # 同一个二维码只推一次
        if self._pushes >= cfg.max_qr_pushes:
            return
        if self._last_push_at is not None and self.now() - self._last_push_at < cfg.min_interval:
            return  # 未到最小间隔，下一轮轮询再试
        self._pushes += 1
        self._last_push_at = self.now()
        self._pushed_expires_at = expires_at
        n, total = self._pushes, cfg.max_qr_pushes

        send_cfg = self._target_cfg(cfg)
        errors: list[str] = []
        textcard_ok = True
        image_ok = True
        try:
            await self.notifier.send_textcard(
                send_cfg,
                title="WeChatIP 登录已失效",
                description=(
                    "企业微信会话已失效或尚未登录。请使用企业微信「扫一扫」扫描下方二维码"
                    f"重新登录（第 {n}/{total} 次），或点击本消息打开网页。"
                ),
                url=self.login_link(),
                btntxt="打开 WeChatIP",
            )
        except NotifyError as exc:
            textcard_ok = False
            errors.append(f"文字提示：{exc}")

        png = decode_qr_data_url(qr_image)
        if png is None:
            image_ok = False
            errors.append("二维码图片数据无效")
        else:
            try:
                media_id = await self.notifier.upload_image(send_cfg, png)
                await self.notifier.send_image(send_cfg, media_id)
            except NotifyError as exc:
                image_ok = False
                errors.append(f"二维码图片：{exc}")

        if textcard_ok and image_ok:
            self.db.add_event(
                "info",
                "login",
                f"检测到登录失效，已通过企业微信推送登录二维码（第 {n}/{total} 次）",
                ts=self.now(),
            )
        elif textcard_ok or image_ok:
            self.db.add_event(
                "warning",
                "login",
                f"登录通知部分发送失败（第 {n}/{total} 次）：{'；'.join(errors)}",
                ts=self.now(),
            )
        else:
            self.db.add_event(
                "error",
                "login",
                f"企业微信登录通知发送失败（第 {n}/{total} 次）：{'；'.join(errors)}",
                ts=self.now(),
            )

    async def _wait_min_interval(self, cfg: NotifyConfig) -> None:
        if self._last_push_at is None or cfg.min_interval <= 0:
            return
        remaining = self._last_push_at + cfg.min_interval - self.now()
        if remaining > 0:
            await asyncio.sleep(min(remaining, cfg.min_interval))

    async def _start_qr_and_push(self) -> None:
        cfg = self.config()
        res = await self.login.start()
        if res.get("state") == "qr_pending" and res.get("qr_image"):
            await self._maybe_push_qr(res, cfg)

    async def _incident_loop(self) -> None:
        self._mode = "notifying"
        self._pushes = 0
        self._last_push_at = None
        self._pushed_expires_at = None
        self._captcha_notified = False
        self._success_notified = False
        self._error_retries = 0
        try:
            if self._reuse_existing_qr:
                # 回调「登录」命令发现已有未过期的二维码：直接重发给目标用户，不重新生成
                self._reuse_existing_qr = False
                pub = self.login.to_public() or {}
                if pub.get("state") == "qr_pending" and pub.get("qr_image"):
                    await self._maybe_push_qr(pub, self.config())
                else:
                    await self._start_qr_and_push()
            else:
                await self._start_qr_and_push()
            while True:
                await asyncio.sleep(self.poll_interval)
                cfg = self.config()
                # 回调命令显式触发时即使用户关闭了自动通知也继续完成本轮（仅需应用配置完整）
                if not cfg.configured or (not cfg.enabled and self._command_target is None):
                    return
                pub = self.login.to_public()
                state = pub.get("state")

                if state == "success":
                    if not self._success_notified:
                        self._success_notified = True
                        await self._push_plain(
                            self._success_text(), event_message="已推送重新登录成功通知"
                        )
                    return

                if state == "need_captcha":
                    if not self._captcha_notified:
                        self._captcha_notified = True
                        await self._push_plain(
                            self._captcha_text(), event_message="已推送需要短信验证码提示"
                        )
                    continue

                if state == "qr_pending":
                    self._captcha_notified = False
                    if pub.get("qr_image") and pub.get("expires_at") != self._pushed_expires_at:
                        await self._maybe_push_qr(pub, cfg)
                    continue

                if state == "expired":
                    self._captcha_notified = False
                    if self._pushes >= cfg.max_qr_pushes:
                        self._exhausted = True
                        self.db.add_event(
                            "warning", "login", self._exhausted_message(cfg), ts=self.now()
                        )
                        return
                    # 过期：等最小间隔后自动重新生成二维码（下一轮循环推送新二维码）
                    await self._wait_min_interval(cfg)
                    await self.login.refresh()
                    continue

                if state == "error":
                    self._error_retries += 1
                    if self._error_retries > cfg.max_qr_pushes:
                        self._exhausted = True
                        self.db.add_event(
                            "error",
                            "login",
                            "生成登录二维码多次失败，已停止自动推送，请手动打开 "
                            f"{self.site_base_url()} 扫码登录",
                            ts=self.now(),
                        )
                        return
                    self.db.add_event(
                        "warning",
                        "login",
                        "生成登录二维码失败，稍后重试："
                        + scrub_message(str(pub.get("message") or ""), 120),
                        ts=self.now(),
                    )
                    await self._wait_min_interval(cfg)
                    await self.login.refresh()
                    continue

                if state in ("idle", None):
                    # 登录流程被取消/重置（例如用户关闭了网页上的登录弹窗）：结束本轮通知
                    return
                # 其它未知状态：等待下一轮
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 通知流程异常不能拖垮服务
            logger.warning("登录通知流程异常: %s", scrub_message(str(exc), 150))
            self.db.add_event(
                "error",
                "login",
                "登录通知流程异常：" + scrub_message(str(exc), 150),
                ts=self.now(),
            )
        finally:
            self._mode = "idle"
            self._target_touser = None
            self._command_target = None
            self._reuse_existing_qr = False
