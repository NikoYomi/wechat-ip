"""企业微信「接收消息」回调处理：URL 验证 + 文本消息交互（回复短信验证码）。

流程（POST）：
1. 从外层 XML 取 ``<Encrypt>`` → 验签（sha1 常量时间比较）→ AES-256-CBC 解密（校验 receiveid=corpid）；
2. 按 ``MsgId`` 去重（企业微信未及时收到 200 会重试同一条消息）；
3. 只处理文本消息；校验发送者是否在通知接收人列表里（``@all`` 或 ``|`` 分隔列表包含
   FromUserName），消息里带 AgentID 时必须与配置的 AgentId 一致，否则 200 忽略；
4. 仅当登录状态机正处于 ``need_captcha`` 时，从文本里提取验证码（4–8 位数字，优先 6 位）
   提交给共享的 LoginManager；提交完成前先回复「已收到验证码…」，提交失败/验证码错误
   再回复提示。其它消息只给提示或忽略，不会触发登录或改变状态；
5. 回调响应始终尽快返回 200（企业微信 5 秒超时），回复消息通过后台任务发送
   （企业微信 message/send 文本消息，发给 FromUserName）。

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
from .wecom import scrub_message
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

# 4–8 位连续数字；前后不能再有数字（避免从更长的数字串中截取）
_CAPTCHA_RE = re.compile(r"(?<!\d)(\d{4,8})(?!\d)")
_DIGIT_MASK_RE = re.compile(r"\d{4,8}")

SEEN_MSG_TTL = 600.0  # 10 分钟内重复的 MsgId 视为重试
SEEN_MSG_MAX = 500
ERROR_EVENT_INTERVAL = 60.0  # 同类失败事件节流，避免公网扫描刷爆事件列表

# 回复文案（不含验证码明文）
REPLY_ACK = "已收到验证码，正在完成登录…"
REPLY_WRONG = "验证码不正确或已过期，请重新输入验证码后再试。"
REPLY_WRONG_RESCAN = "验证码不正确或已过期，请重新扫码后再试。"
REPLY_NOT_NEEDED = "当前无需输入短信验证码。"
REPLY_NO_CODE = "未识别到验证码，请回复 4–8 位数字短信验证码（例如 123456）。"
REPLY_FLOW_ENDED = "登录流程已结束或已过期，请重新扫码后再试。"
REPLY_ERROR = "提交验证码时出错，请重新扫码或稍后再试。"


def mask_digits(text: str) -> str:
    """把 4–8 位连续数字替换成星号（验证码等敏感数字不落日志/事件）。"""
    return _DIGIT_MASK_RE.sub("******", str(text))


def scrub_for_log(text: str, limit: int = 160) -> str:
    return mask_digits(scrub_message(str(text), limit))


def extract_captcha_code(content: str) -> str | None:
    """从消息文本中提取验证码：支持 ``123456`` / ``123456?`` / ``123456？``。

    文本里可能有多个 4–8 位数字时优先选择 6 位；没有则取第一个匹配。
    """
    if not isinstance(content, str) or not content.strip():
        return None
    candidates = _CAPTCHA_RE.findall(content)
    if not candidates:
        return None
    for candidate in candidates:
        if len(candidate) == 6:
            return candidate
    return candidates[0]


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


class WeComCallbackService:
    """处理 ``/api/wecom/callback`` 的 GET 验证与 POST 消息。"""

    def __init__(
        self,
        db: Database,
        coordinator: NotifyCoordinator,
        login: Any,
        *,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.db = db
        self.coordinator = coordinator
        self.login = login
        self.now = now
        self._seen_msg_ids: dict[str, float] = {}
        self._error_event_at: dict[str, float] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._captcha_lock = asyncio.Lock()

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
        state = (self.login.to_public() or {}).get("state")
        if state != "need_captcha":
            logger.info("企业微信回调收到文本消息，但当前不在等待短信验证码（state=%s）", state)
            self._spawn_reply(from_user, REPLY_NOT_NEEDED)
            return PlainTextResponse("success", status_code=200)

        code = extract_captcha_code(content)
        if code is None:
            logger.info("企业微信回调文本消息未识别到验证码")
            self._spawn_reply(from_user, REPLY_NO_CODE)
            return PlainTextResponse("success", status_code=200)

        # 验证码明文不落日志/事件；提交与回复放到后台任务，回调立即 200
        self._spawn(self._process_captcha(code, from_user))
        return PlainTextResponse("success", status_code=200)

    # ---------- 验证码提交（后台） ----------
    async def _process_captcha(self, code: str, from_user: str) -> None:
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
