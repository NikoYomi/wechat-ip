"""企业微信「接收消息」回调处理：URL 验证 + 文本命令交互。

支持的命令（仅限配置接收人列表或 @all 发来的文本消息）：

- ``登录`` / ``微信登录`` / ``重新登录`` / 以「登录/登陆」开头的短句：
  后台立即检查一次 Cookie 有效性（复用保活校验逻辑）。有效则回复登录正常；
  无效/过期/未登录则启动登录流程，把登录二维码图片 + 提示直接发给发消息的用户
  （复用 NotifyCoordinator 的推送与二维码过期重发逻辑；有频控，不刷屏/不重复生成）。
- ``IP`` / ``查看IP`` / ``当前IP`` / ``我的IP`` / ``IP地址`` 等：
  回复当前公网 IP、上次检测时间、是否已同步（与 last_synced_ip 比较）及启用应用概况。
- ``更新IP`` / ``更新`` / ``更新可信IP`` / ``立即更新`` / ``刷新IP`` / ``更新ip`` 等：
  立即检测公网 IP 并对所有已启用应用执行可信 IP 更新（等效网页「立即更新可信 IP」；
  与定时任务共用互斥锁，忙时回复「正在更新中，请稍候」）。完成后把结果回复给发消息的
  用户（当前 IP、已更新/已是最新应用、失败项及原因）；IP 与上次一致也会逐应用检查并回复。
- ``#123456``（必须带 # 前缀；兼容全角 ＃、``# 123456``、``#123456?``）：
  仅当登录状态机处于 ``need_captcha`` 时提交给共享的 LoginManager；
  等待验证码时发送不带 # 的数字会提示加上 #；不在等待验证码时发送 # 验证码会友好提示无需验证码。
- 其它文本：回复带 emoji 的引导（登录 / 查看IP / 更新IP / #验证码）。

流程（POST）：
1. 从外层 XML 取 ``<Encrypt>`` → 验签（sha1 常量时间比较）→ AES-256-CBC 解密（校验 receiveid=corpid）；
2. 按 ``MsgId`` 去重（企业微信未及时收到 200 会重试同一条消息）；
3. 只处理文本消息；校验发送者是否在通知接收人列表里（``@all`` 或 ``|`` 分隔列表包含
   FromUserName），消息里带 AgentID 时必须与配置的 AgentId 一致，否则 200 忽略；
4. 命令/验证码提交与回复都在后台任务里完成，回调响应始终尽快返回 200（企业微信 5 秒超时）。

安全：任何日志/事件都不包含 Token、EncodingAESKey 或验证码明文；错误响应不回显细节。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from fastapi.responses import PlainTextResponse

from .db import Database
from .login import LoginFlowError
from .notify import NotifyCoordinator, NotifyError
from .scheduler import BusyError
from .wecom import is_user_config_failure, scrub_message
from .wecom_crypto import (
    ERR_ILLEGAL_AES_KEY,
    ERR_PARSE_XML,
    ERR_VALIDATE_CORPID,
    ERR_VALIDATE_SIGNATURE,
    WeComCrypto,
    WeComCryptoError,
    parse_message_xml,
)

logger = logging.getLogger(__name__)

# # 验证码：必须 #（或全角 ＃）开头，4–8 位数字，允许 # 后空格与结尾问号/标点
_HASH_CAPTCHA_RE = re.compile(r"^#\s*(\d{4,8})\s*[?？!！。.\s]*$")
_DIGIT_MASK_RE = re.compile(r"\d{4,8}")
_COMMAND_STRIP_CHARS = " \t\r\n　，。！？、,.!?:：;；~～·…-_=+()（）[]【】\"'“”‘’"

SEEN_MSG_TTL = 600.0  # 10 分钟内重复的 MsgId 视为重试
SEEN_MSG_MAX = 500
ERROR_EVENT_INTERVAL = 60.0  # 同类失败事件节流，避免公网扫描刷爆事件列表
LOGIN_COMMAND_COOLDOWN = 10.0  # 同一时间窗口内重复发送「登录」命令不重复检查/推送

# 回复文案（带 emoji/排版；不含验证码明文）
REPLY_ACK = "✅ 已收到验证码，正在完成登录啦，请稍候…"
REPLY_WRONG = "❌ 验证码不正确或已过期，请重新输入验证码后再试（记得带 # 哦，例如 #123456）。"
REPLY_WRONG_RESCAN = "❌ 验证码不正确或已过期，请重新扫码后再试。"
REPLY_NOT_NEEDED = "ℹ️ 当前无需输入短信验证码哦～"
REPLY_CAPTCHA_FORMAT = "⚠️ 验证码格式不对哦，请发送「#验证码」，例如 #123456。"
REPLY_BARE_DIGITS = "🔐 验证码请在前面加 # 哦，例如 #123456。"
REPLY_FLOW_ENDED = "⌛ 登录流程已结束或已过期，请重新扫码后再试。"
REPLY_ERROR = "⚠️ 提交验证码时出错，请重新扫码或稍后再试。"
REPLY_LOGIN_WAIT_CAPTCHA = (
    "⏳ 当前登录流程正在等待短信验证码，请直接回复 #验证码（例如 #123456）完成登录哦～"
)
REPLY_LOGIN_BUSY = "⏳ 小的正在忙其它任务，请稍等几秒后再发送「登录」试试～"
REPLY_LOGIN_TIMEOUT = (
    "⚠️ 检查登录状态超时（页面加载可能较慢），暂未判定失效，请稍后再发送「登录」试试～"
)
REPLY_LOGIN_VALID = "✅ 登录状态正常，Cookie 有效，无需重新登录。"
REPLY_LOGIN_QR_RESENT = (
    "🔐 当前已有待扫码的登录二维码，已重新发送给您，请查收并用企业微信扫码～"
)
REPLY_LOGIN_QR_SENDING = (
    "🔐 检测到登录已失效，正在重新生成登录二维码并发送给您，请稍候扫码登录～"
)
REPLY_LOGIN_FAILED = "⚠️ 启动登录流程失败，请稍后再试或打开网页登录～"
REPLY_LOGIN_NOT_CONFIGURED = (
    "⚠️ 检测到登录已失效，但企业微信通知应用尚未配置完整，无法发送登录二维码～\n"
    "请打开网页重新登录：\n"
)
REPLY_IP_EMPTY = (
    "🌐 还没有检测到公网 IP 哦～\n"
    "🕒 上次检测：尚未检测\n"
    "💡 请稍等定时检测，或打开 WeChatIP 网页查看～"
)
REPLY_UPDATE_BUSY = "⏳ 正在更新中，请稍候～"
REPLY_UPDATE_NO_APPS = (
    "📦 还没有启用任何应用，无法更新可信 IP。\n"
    "💡 请先在 WeChatIP 网页添加并启用应用～"
)
REPLY_UPDATE_FAILED = "⚠️ 更新可信 IP 时出错，请稍后再试或打开 WeChatIP 网页查看～"
REPLY_UNKNOWN = (
    "🤖 小的不太明白您的意思呢～\n"
    "您可以发送下面的指令试试：\n"
    "🔐 「登录」— 检查登录状态 / 重新登录\n"
    "🌐 「查看IP」— 查看当前公网 IP 与同步情况\n"
    "🔄 「更新IP」— 立即检测公网 IP 并更新所有应用的可信 IP\n"
    "#️⃣ 登录短信验证码请发送「#123456」这种格式哦"
)

LOGIN_COMMANDS = {
    "登录",
    "登",
    "微信登录",
    "重新登录",
    "登录检查",
    "检查登录",
    "登录状态",
    "检查登录状态",
    "查看登录状态",
}
UPDATE_IP_COMMANDS = {
    "更新",
    "更新ip",
    "更新可信ip",
    "更新可信ip地址",
    "更新ip地址",
    "更新一下",
    "更新一下ip",
    "立即更新",
    "立即更新ip",
    "立即更新可信ip",
    "立即刷新ip",
    "刷新",
    "刷新ip",
    "刷新可信ip",
    "同步ip",
    "同步可信ip",
    "重新更新",
    "重新更新ip",
    "强制更新",
    "强制更新ip",
    "update",
    "updateip",
    "refresh",
    "refreship",
    "syncip",
}
IP_COMMANDS = {
    "ip",
    "查看ip",
    "当前ip",
    "查ip",
    "我的ip",
    "ip地址",
    "查看ip地址",
    "查询ip",
    "看ip",
    "本机ip",
    "公网ip",
    "我的ip地址",
}


def mask_digits(text: str) -> str:
    """把 4–8 位连续数字替换成星号（验证码等敏感数字不落日志/事件）。"""
    return _DIGIT_MASK_RE.sub("******", str(text))


def scrub_for_log(text: str, limit: int = 160) -> str:
    return mask_digits(scrub_message(str(text), limit))


def parse_hash_captcha(content: str) -> tuple[bool, str | None]:
    """解析 ``#验证码``：返回 (是否以 # 开头, 验证码或 None)。

    支持全角 ``＃``、``# 123456``（# 后空格）、``#123456?`` / ``#123456？``；
    必须以 # 开头才视为验证码命令。
    """
    text = str(content or "").strip()
    if not text:
        return False, None
    text = text.replace("＃", "#")
    if not text.startswith("#"):
        return False, None
    match = _HASH_CAPTCHA_RE.fullmatch(text)
    return True, (match.group(1) if match else None)


def extract_captcha_code(content: str) -> str | None:
    """从 # 验证码文本中取出数字验证码（非 # 格式返回 None）。"""
    is_hash, code = parse_hash_captcha(content)
    return code if is_hash else None


def looks_like_bare_captcha(content: str) -> bool:
    """是否是「忘了加 # 的裸验证码」（纯 4–8 位数字，可带首尾空白/问号）。"""
    text = str(content or "").strip().strip("?？!！。. \t\r\n")
    return bool(re.fullmatch(r"\d{4,8}", text))


def normalize_command_text(content: str) -> str:
    """命令匹配用规范化：去首尾空白、全角大写转小写、去标点、统一「登陆」→「登录」。"""
    text = str(content or "").strip().lower().replace("＃", "#")
    text = text.translate({ord(ch): None for ch in _COMMAND_STRIP_CHARS})
    return text.replace("登陆", "登录")


def app_reply_label(app_id: str, name: str | None = None) -> str:
    """命令回复里的应用显示名：只显示应用名称；名称为空时回退「未命名应用（<ID>）」。"""
    text = str(name or "").strip()
    if text:
        return text
    app_id_text = str(app_id or "").strip()
    return f"未命名应用（{app_id_text}）" if app_id_text else "未命名应用"


def classify_command(content: str) -> str | None:
    """识别文本命令：返回 "login" / "update_ip" / "ip" / None（未知文本）。"""
    norm = normalize_command_text(content)
    if not norm:
        return None
    if norm in LOGIN_COMMANDS or ("登录" in norm and len(norm) <= 8):
        return "login"
    # 更新命令必须排在 IP 命令之前（「更新ip」包含 "ip"）
    if norm in UPDATE_IP_COMMANDS or (
        any(key in norm for key in ("更新", "刷新", "同步"))
        and any(key in norm for key in ("ip", "可信"))
        and len(norm) <= 10
    ):
        return "update_ip"
    if norm in IP_COMMANDS or ("ip" in norm and len(norm) <= 8):
        return "ip"
    return None


def parse_touser_list(touser: str) -> list[str]:
    return [item.strip() for item in str(touser or "").split("|") if item.strip()]


def sender_allowed(touser: str, from_user: str) -> bool:
    """接收人过滤：``@all`` 允许任何人；否则 FromUserName 必须在 ``|`` 列表里。"""
    sender = (from_user or "").strip()
    if not sender:
        return False
    recipients = parse_touser_list(touser)
    if "@all" in recipients:
        return True
    sender_cf = sender.casefold()
    return any(item.casefold() == sender_cf for item in recipients)


def _format_local_time(ts: Any) -> str:
    try:
        value = float(ts)
    except (TypeError, ValueError):
        return "—"
    if value <= 0:
        return "—"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))


class WeComCallbackService:
    """处理 ``/api/wecom/callback`` 的 GET 验证与 POST 消息。"""

    def __init__(
        self,
        db: Database,
        coordinator: NotifyCoordinator,
        login: Any,
        *,
        scheduler: Any = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.db = db
        self.coordinator = coordinator
        self.login = login
        self.scheduler = scheduler
        self.now = now
        self.login_command_cooldown = LOGIN_COMMAND_COOLDOWN
        self._seen_msg_ids: dict[str, float] = {}
        self._error_event_at: dict[str, float] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._captcha_lock = asyncio.Lock()
        self._login_inflight = False
        self._last_login_command_at: float | None = None

    # ---------- 基础设施 ----------
    def _event_throttled(
        self, key: str, level: str, category: str, message: str, *, interval: float = ERROR_EVENT_INTERVAL
    ) -> None:
        current = self.now()
        last = self._error_event_at.get(key)
        if last is not None and current - last < interval:
            return
        self._error_event_at[key] = current
        self.db.add_event(level, category, message, ts=current)

    def _prune_seen(self) -> None:
        current = self.now()
        expired = [mid for mid, seen in self._seen_msg_ids.items() if current - seen > SEEN_MSG_TTL]
        for mid in expired:
            self._seen_msg_ids.pop(mid, None)
        while len(self._seen_msg_ids) > SEEN_MSG_MAX:
            oldest = min(self._seen_msg_ids, key=self._seen_msg_ids.get)
            self._seen_msg_ids.pop(oldest, None)

    def _crypto(self, cfg) -> WeComCrypto:
        return WeComCrypto(cfg.callback_token, cfg.callback_aes_key, cfg.corpid)

    def _spawn(self, coro) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def wait_idle(self) -> None:
        """等待所有后台回复/提交任务结束（测试与关停用）。"""
        while self._tasks:
            pending = list(self._tasks)
            await asyncio.gather(*pending, return_exceptions=True)

    async def shutdown(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._tasks.clear()

    # ---------- 回复 ----------
    async def _send_reply(self, to_user: str, content: str) -> bool:
        if not to_user:
            return False
        cfg = self.coordinator.config()
        if not cfg.configured:
            self._event_throttled(
                "reply_not_configured",
                "warning",
                "system",
                "企业微信回调回复失败：通知应用配置不完整（缺少 Secret、AgentId 或接收人）",
            )
            return False
        reply_cfg = replace(cfg, touser=to_user)
        try:
            await self.coordinator.notifier.send_text(reply_cfg, content)
            return True
        except NotifyError as exc:
            self._event_throttled(
                f"reply_fail:{exc.errcode or 'x'}",
                "warning",
                "system",
                "企业微信回调回复消息发送失败：" + scrub_for_log(str(exc), 140),
            )
            return False
        except Exception as exc:  # noqa: BLE001 - 回复失败不能影响回调 200
            logger.warning("企业微信回调回复异常: %s", scrub_for_log(str(exc), 140))
            self._event_throttled(
                "reply_fail:exc",
                "warning",
                "system",
                "企业微信回调回复消息发送异常：" + scrub_for_log(str(exc), 140),
            )
            return False

    def _spawn_reply(self, to_user: str, content: str) -> None:
        self._spawn(self._send_reply(to_user, content))

    # ---------- GET：回调 URL 验证 ----------
    async def handle_verify(self, params: Mapping[str, str]) -> PlainTextResponse:
        msg_signature = str(params.get("msg_signature") or "")
        timestamp = str(params.get("timestamp") or "")
        nonce = str(params.get("nonce") or "")
        echostr = str(params.get("echostr") or "")
        if not msg_signature or not timestamp or not nonce or not echostr:
            return PlainTextResponse("bad request", status_code=400)

        cfg = self.coordinator.config()
        if not cfg.callback_configured:
            logger.warning("企业微信回调 URL 验证被拒绝：回调未配置")
            self._event_throttled(
                "verify:not_configured",
                "warning",
                "system",
                "企业微信回调 URL 验证被拒绝：尚未配置回调 Token / EncodingAESKey / 企业ID",
            )
            return PlainTextResponse("forbidden", status_code=403)

        try:
            crypto = self._crypto(cfg)
            plain = crypto.verify_url(msg_signature, timestamp, nonce, echostr)
        except WeComCryptoError as exc:
            reason = self._crypto_error_reason(exc)
            logger.warning("企业微信回调 URL 验证被拒绝：%s", reason)
            self._event_throttled(
                f"verify:{exc.code}",
                "warning",
                "system",
                f"企业微信回调 URL 验证被拒绝：{reason}",
            )
            return PlainTextResponse("forbidden", status_code=403)

        logger.info("企业微信回调 URL 验证成功")
        self._event_throttled(
            "verify:ok", "success", "system", "企业微信回调 URL 验证成功", interval=30.0
        )
        return PlainTextResponse(plain, status_code=200)

    @staticmethod
    def _crypto_error_reason(exc: WeComCryptoError) -> str:
        if exc.code == ERR_VALIDATE_SIGNATURE:
            return "签名校验失败（Token 或时间戳/随机数/密文不一致）"
        if exc.code == ERR_VALIDATE_CORPID:
            return "ReceiveID 不匹配（消息内企业ID 与配置的企业ID 不一致）"
        if exc.code == ERR_ILLEGAL_AES_KEY:
            return "EncodingAESKey 无效"
        if exc.code == ERR_PARSE_XML:
            return "XML 解析失败或含不允许的 DTD/实体声明"
        return "解密失败（EncodingAESKey 不匹配或密文损坏）"

    # ---------- POST：回调消息 ----------
    async def handle_message(self, params: Mapping[str, str], body: bytes | str) -> PlainTextResponse:
        msg_signature = str(params.get("msg_signature") or "")
        timestamp = str(params.get("timestamp") or "")
        nonce = str(params.get("nonce") or "")
        if not msg_signature or not timestamp or not nonce:
            return PlainTextResponse("bad request", status_code=400)

        cfg = self.coordinator.config()
        if not cfg.callback_configured:
            logger.warning("企业微信回调消息被拒绝：回调未配置")
            self._event_throttled(
                "msg:not_configured",
                "warning",
                "system",
                "企业微信回调消息被拒绝：尚未配置回调 Token / EncodingAESKey / 企业ID",
            )
            return PlainTextResponse("forbidden", status_code=403)

        raw_body = body.encode("utf-8") if isinstance(body, str) else bytes(body)
        try:
            crypto = self._crypto(cfg)
            plain_xml = crypto.decrypt_message(msg_signature, timestamp, nonce, raw_body)
        except WeComCryptoError as exc:
            reason = self._crypto_error_reason(exc)
            logger.warning("企业微信回调消息被拒绝：%s", reason)
            self._event_throttled(
                f"msg:{exc.code}",
                "warning",
                "system",
                f"企业微信回调消息被拒绝：{reason}",
            )
            status = 400 if exc.code == ERR_PARSE_XML else 403
            return PlainTextResponse("bad request" if status == 400 else "forbidden", status_code=status)

        try:
            message = parse_message_xml(plain_xml)
        except WeComCryptoError as exc:
            reason = self._crypto_error_reason(exc)
            logger.warning("企业微信回调消息正文解析失败：%s", reason)
            self._event_throttled(
                "msg:parse", "warning", "system", f"企业微信回调消息正文解析失败：{reason}"
            )
            return PlainTextResponse("bad request", status_code=400)

        # 按 MsgId 去重：企业微信 5 秒内没收到 200 会用同一 MsgId 重试
        msg_id = message.get("MsgId") or ""
        if msg_id:
            self._prune_seen()
            if msg_id in self._seen_msg_ids:
                logger.debug("忽略重复的企业微信回调消息 MsgId=%s", msg_id)
                return PlainTextResponse("success", status_code=200)
            self._seen_msg_ids[msg_id] = self.now()

        # 只处理文本消息；事件/图片等直接忽略
        if message.get("MsgType") != "text":
            return PlainTextResponse("success", status_code=200)

        # AgentID 校验：消息里带了 AgentID 且配置了 AgentId 时必须一致
        agent_raw = (message.get("AgentID") or "").strip()
        if agent_raw and cfg.agent_id:
            try:
                agent_matches = int(agent_raw) == int(cfg.agent_id)
            except ValueError:
                agent_matches = False
            if not agent_matches:
                logger.info("企业微信回调消息 AgentID 与配置不一致，已忽略")
                self._event_throttled(
                    "msg:agent_mismatch",
                    "info",
                    "system",
                    "企业微信回调消息的 AgentID 与配置的应用 AgentId 不一致，已忽略",
                )
                return PlainTextResponse("success", status_code=200)

        from_user = (message.get("FromUserName") or "").strip()
        if not sender_allowed(cfg.touser, from_user):
            logger.info("企业微信回调消息来自未授权的发送者，已忽略")
            self._event_throttled(
                "msg:sender",
                "info",
                "system",
                "企业微信回调收到未授权发送者的消息（不在接收人列表中），已忽略",
            )
            return PlainTextResponse("success", status_code=200)

        content = message.get("Content") or ""
        # 命令/验证码处理与回复都在后台任务里，回调立即 200
        self._spawn(self._handle_text_command(from_user, content))
        return PlainTextResponse("success", status_code=200)

    # ---------- 文本命令调度（后台） ----------
    async def _handle_text_command(self, from_user: str, content: str) -> None:
        state = (self.login.to_public() or {}).get("state")
        is_hash, code = parse_hash_captcha(content)
        if is_hash:
            if state != "need_captcha":
                logger.info("企业微信回调收到 # 验证码，但当前无需验证码（state=%s）", state)
                await self._send_reply(from_user, REPLY_NOT_NEEDED)
                return
            if not code:
                await self._send_reply(from_user, REPLY_CAPTCHA_FORMAT)
                return
            await self._submit_captcha(code, from_user)
            return

        command = classify_command(content)
        if command == "login":
            await self._handle_login_command(from_user)
            return
        if command == "update_ip":
            await self._handle_update_command(from_user)
            return
        if command == "ip":
            await self._send_reply(from_user, self.build_ip_status_text())
            return

        if state == "need_captcha" and looks_like_bare_captcha(content):
            logger.info("企业微信回调收到未带 # 的裸验证码，已提示格式")
            await self._send_reply(from_user, REPLY_BARE_DIGITS)
            return

        logger.info("企业微信回调收到未识别文本，回复引导")
        await self._send_reply(from_user, REPLY_UNKNOWN)

    # ---------- 「登录」命令 ----------
    async def _handle_login_command(self, from_user: str) -> None:
        now = self.now()
        if self._login_inflight or (
            self._last_login_command_at is not None
            and now - self._last_login_command_at < self.login_command_cooldown
        ):
            logger.info("企业微信回调「登录」命令过于频繁，已忽略")
            return
        self._last_login_command_at = now
        self._login_inflight = True
        try:
            state = (self.login.to_public() or {}).get("state")
            if state == "need_captcha":
                await self._send_reply(from_user, REPLY_LOGIN_WAIT_CAPTCHA)
                return
            if self.scheduler is None:
                await self._send_reply(from_user, REPLY_LOGIN_FAILED)
                return
            check = await self.scheduler.check_session_for_command()
            status = str(check.get("status") or "")
            if status == "busy":
                await self._send_reply(from_user, REPLY_LOGIN_BUSY)
                return
            if status == "inconclusive":
                await self._send_reply(from_user, REPLY_LOGIN_TIMEOUT)
                return
            if status == "valid":
                ts = self.db.get_kv("session_keepalive_at") or self.db.get_kv("session_checked_at")
                text = REPLY_LOGIN_VALID
                if ts:
                    text += "\n🕒 最近保活：" + _format_local_time(ts)
                await self._send_reply(from_user, text)
                return
            # 失效 / 未登录：启动登录流程并让通知协调器把二维码发给这个用户
            result = self.coordinator.start_login_for(from_user)
            if not result.get("ok"):
                reason = result.get("reason")
                if reason == "not_configured":
                    await self._send_reply(
                        from_user,
                        REPLY_LOGIN_NOT_CONFIGURED + self.coordinator.login_link(),
                    )
                elif reason == "busy":
                    await self._send_reply(from_user, REPLY_LOGIN_BUSY)
                else:
                    await self._send_reply(from_user, REPLY_LOGIN_FAILED)
                return
            if result.get("reused"):
                await self._send_reply(from_user, REPLY_LOGIN_QR_RESENT)
            else:
                await self._send_reply(from_user, REPLY_LOGIN_QR_SENDING)
        finally:
            self._login_inflight = False

    # ---------- 「更新IP」命令 ----------
    async def _handle_update_command(self, from_user: str) -> None:
        """立即检测公网 IP 并更新所有启用应用（等效网页「立即更新可信 IP」）。"""
        if self.scheduler is None:
            await self._send_reply(from_user, REPLY_UPDATE_FAILED)
            return
        if self.scheduler.busy:
            logger.info("企业微信回调「更新IP」命令：已有任务在执行，回复稍候")
            await self._send_reply(from_user, REPLY_UPDATE_BUSY)
            return
        self.db.add_event(
            "info", "update", "企业微信回调收到「更新IP」命令，开始检测并更新可信 IP", ts=self.now()
        )
        try:
            result = await self.scheduler.run_update_all()
        except BusyError:
            await self._send_reply(from_user, REPLY_UPDATE_BUSY)
            return
        except Exception as exc:  # noqa: BLE001 - 后台任务异常只回复错误，不影响回调 200
            detail = scrub_for_log(str(exc), 140)
            logger.warning("企业微信回调「更新IP」命令执行异常：%s", detail)
            self.db.add_event(
                "warning", "update", "企业微信「更新IP」命令执行异常：" + detail, ts=self.now()
            )
            await self._send_reply(from_user, REPLY_UPDATE_FAILED)
            return
        text = self.build_update_result_text(result)
        await self._send_reply(from_user, text)
        results = [r for r in (result.get("results") or []) if isinstance(r, dict)]
        ok_n = sum(1 for r in results if r.get("ok"))
        fail_n = len(results) - ok_n
        ip = str(result.get("ip_text") or "未知")
        self.db.add_event(
            "success" if result.get("ok") else "warning",
            "update",
            f"企业微信「更新IP」命令完成：当前 IP {ip}，已检查 {len(results)} 个应用"
            f"（成功 {ok_n} / 失败 {fail_n}）",
            ts=self.now(),
        )

    def build_update_result_text(self, result: dict[str, Any]) -> str:
        """把一次「更新IP」的结果整理成发回给用户的简要文本（含 IP 一致、已更新、已是最新、失败）。"""
        ip = str(result.get("ip_text") or "").strip()
        if not ip:
            reason = scrub_message(str(result.get("message") or "公网 IP 检测失败"), 140)
            return f"❌ 公网 IP 检测失败，未能更新可信 IP\n📝 {reason}\n💡 请稍后再发送「更新IP」试试～"

        message = scrub_message(str(result.get("message") or ""), 140)
        results = [r for r in (result.get("results") or []) if isinstance(r, dict)]
        session_expired = bool(result.get("session_expired"))
        if not results:
            if "没有已启用" in message:
                return REPLY_UPDATE_NO_APPS
            if session_expired or "登录" in message:
                return f"⚠️ {message or '登录已失效，请重新扫码登录'}\n💡 登录恢复后再发送「更新IP」试试～"
            return f"⚠️ 未能更新可信 IP：{message or '未知原因'}"

        previous_ip = str(result.get("previous_ip") or "").strip()
        changed = bool(result.get("changed"))
        lines: list[str] = []
        if changed:
            lines.append(f"🌐 公网 IP 已变化：{previous_ip or '未记录'} → {ip}")
        else:
            lines.append(f"🌐 当前公网 IP：{ip}（与上次一致）")

        updated: list[str] = []
        latest: list[str] = []
        failed: list[str] = []
        need_config: list[str] = []
        for item in results:
            app_id = str(item.get("app_id") or "")
            app = self.db.get_app(app_id) if app_id else None
            name = app.name if app is not None else None
            label = app_reply_label(app_id, name)
            if item.get("ok"):
                if item.get("changed"):
                    updated.append(label)
                else:
                    latest.append(label)
                continue
            reason = scrub_message(str(item.get("message") or "更新失败"), 90)
            failed.append(f"{label}：{reason}")
            if is_user_config_failure(item.get("category")):
                need_config.append(label)

        if updated:
            lines.append("✅ 已更新：" + "、".join(updated))
        if not changed and not updated and not failed and not session_expired:
            lines.append(f"✅ 已检查 {len(results)} 个应用，可信 IP 均为最新")
        elif latest:
            lines.append("✅ 已是最新：" + "、".join(latest))
        if failed:
            lines.append("❌ 失败：" + "；".join(failed))
        if need_config:
            lines.append(
                "🛠 请在管理后台为 " + "、".join(need_config) + " 的「接收消息 → 设置 API 接收」"
                "填写 URL / Token / EncodingAESKey，配好后再发送「更新IP」"
            )
        if session_expired:
            lines.append("⚠️ 登录已失效，剩余应用未更新，请重新扫码登录")
        return "\n".join(lines)

    # ---------- 「IP」命令 ----------
    def build_ip_status_text(self) -> str:
        ip = str(self.db.get_kv("last_ip") or "").strip()
        if not ip:
            return REPLY_IP_EMPTY
        check_at = self.db.get_kv("last_check_at")
        check_ok = self.db.get_kv("last_check_ok")
        synced = str(self.db.get_kv("last_synced_ip") or "").strip()
        update_at = self.db.get_kv("last_update_at")
        update_ok = self.db.get_kv("last_update_ok")
        lines = [
            f"🌐 当前公网 IP：{ip}",
            f"🕒 上次检测：{_format_local_time(check_at)}",
        ]
        if check_ok is False:
            lines.append("⚠️ 上次检测失败：已保留上次结果")
        if synced == ip:
            lines.append("✅ 已更新到最新，无需操作")
            if update_at:
                lines.append(f"🕘 上次更新：{_format_local_time(update_at)}")
        else:
            lines.append("⚠️ 当前 IP 尚未同步（与上次更新不一致）")
            lines.append(f"📌 上次已同步 IP：{synced or '暂无记录'}")
            if update_at:
                suffix = "（存在失败）" if update_ok is False else ""
                lines.append(f"🕘 上次更新：{_format_local_time(update_at)}{suffix}")
            else:
                lines.append("🕘 上次更新：尚未更新")
        enabled = [a for a in self.db.list_apps() if a.enabled]
        if not enabled:
            lines.append("📦 还没有启用任何应用")
            return "\n".join(lines)
        ok_n = sum(1 for a in enabled if a.last_status == "success")
        fail_n = sum(1 for a in enabled if a.last_status == "failed")
        pending_n = len(enabled) - ok_n - fail_n
        lines.append(
            f"📦 已启用应用：{len(enabled)} 个（✅ 正常 {ok_n} / ❌ 失败 {fail_n} / ⏳ 待更新 {pending_n}）"
        )
        for app in enabled[:10]:
            label = app_reply_label(app.app_id, app.name)
            icon = "✅" if app.last_status == "success" else ("❌" if app.last_status == "failed" else "⏳")
            lines.append(f"  {icon} {label}")
        if len(enabled) > 10:
            lines.append(f"  …还有 {len(enabled) - 10} 个应用")
        return "\n".join(lines)

    # ---------- 验证码提交（后台） ----------
    async def _submit_captcha(self, code: str, from_user: str) -> None:
        async with self._captcha_lock:
            state = (self.login.to_public() or {}).get("state")
            if state != "need_captcha":
                await self._send_reply(from_user, REPLY_NOT_NEEDED)
                return
            await self._send_reply(from_user, REPLY_ACK)
            try:
                result = await self.login.submit_captcha(code)
            except LoginFlowError as exc:
                detail = scrub_for_log(str(exc), 120)
                if "没有等待" in str(exc) or "当前无需" in str(exc):
                    await self._send_reply(from_user, REPLY_NOT_NEEDED)
                else:
                    await self._send_reply(from_user, REPLY_WRONG_RESCAN)
                logger.info("企业微信回调提交验证码失败：%s", detail)
                self.db.add_event(
                    "warning",
                    "login",
                    "企业微信回调提交短信验证码失败：" + detail,
                    ts=self.now(),
                )
                return
            except Exception as exc:  # noqa: BLE001 - 后台任务不能把异常抛到事件循环
                detail = scrub_for_log(str(exc), 120)
                logger.warning("企业微信回调提交验证码异常：%s", detail)
                await self._send_reply(from_user, REPLY_ERROR)
                self.db.add_event(
                    "warning",
                    "login",
                    "企业微信回调提交短信验证码异常：" + detail,
                    ts=self.now(),
                )
                return

            new_state = result.get("state") if isinstance(result, dict) else None
            if new_state == "success":
                logger.info("企业微信回调提交验证码成功，登录完成")
                self.db.add_event(
                    "success",
                    "login",
                    "已通过企业微信回调提交短信验证码，登录成功",
                    ts=self.now(),
                )
            elif new_state == "need_captcha":
                logger.info("企业微信回调提交验证码未通过")
                await self._send_reply(from_user, REPLY_WRONG)
                self.db.add_event(
                    "warning",
                    "login",
                    "企业微信回调提交短信验证码未通过（验证码错误或已过期）",
                    ts=self.now(),
                )
            elif new_state in ("expired", "error", "idle", None):
                await self._send_reply(from_user, REPLY_FLOW_ENDED)
            # qr_pending（验证通过后继续等待页面跳转/轮询）：不额外回复，后续成功/失败沿用现有通知
