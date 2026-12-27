"""API / 调度器测试用的轻量替身（不启动浏览器、不访问网络）。"""

from __future__ import annotations

import asyncio
import re
import time

from wechatip.ip_service import IpDetection
from wechatip.login import LoginFlowError
from wechatip.wecom import AppNameOutcome, UpdateResult


class FakeDetector:
    def __init__(self, result=None):
        self.result = result or IpDetection(
            ok=True,
            ips=["203.0.113.5"],
            source="https://myip.ipip.net",
            agreement=2,
            attempts=[("https://myip.ipip.net", "203.0.113.5")],
        )
        self.calls = 0

    async def detect(self):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        if callable(self.result):
            return self.result()
        return self.result


def ok_detection(*ips: str, source: str = "https://myip.ipip.net", agreement: int = 2) -> IpDetection:
    ip_list = list(ips) or ["203.0.113.5"]
    return IpDetection(
        ok=True,
        ips=ip_list,
        source=source,
        agreement=agreement,
        attempts=[(source, ";".join(ip_list))],
    )


def failed_detection() -> IpDetection:
    return IpDetection(
        ok=False,
        attempts=[("https://myip.ipip.net", "TimeoutError"), ("https://ip.3322.net", "响应中未找到 IPv4")],
    )


class FakeAutomation:
    """内存版 WeComAutomation，记录调用并按配置返回结果。"""

    def __init__(self, session, db):
        self.session = session
        self.db = db
        self.keepalive_ok = True
        self.keepalive_calls = 0
        self.keepalive_exception: Exception | None = None
        self.results: dict = {}
        self.update_calls: list[tuple[str, list[str]]] = []
        self.mark_expired_calls = 0
        self.clear_session_calls = 0
        # 应用名称自动获取替身：app_id -> 名称；未配置的返回失败结果（模拟取不到）
        self.app_names: dict[str, str] = {}
        self.app_name_reasons: dict[str, str] = {}
        self.app_name_statuses: dict[str, str] = {}
        self.fetch_app_name_calls: list[str] = []
        self.fetch_app_names_calls: list[list[str]] = []
        self.fetch_app_names_delay: float = 0.0
        self.max_concurrent_fetches: int = 0
        self._fetch_active: int = 0

    async def fetch_app_name(self, app_id: str, *, timeout_ms: int | None = None) -> str | None:
        self.fetch_app_name_calls.append(app_id)
        name = self.app_names.get(app_id)
        return str(name) if name else None

    async def fetch_app_names(
        self, app_ids: list[str], *, timeout_ms: int | None = None
    ) -> dict[str, AppNameOutcome]:
        self.fetch_app_names_calls.append(list(app_ids))
        self._fetch_active += 1
        self.max_concurrent_fetches = max(self.max_concurrent_fetches, self._fetch_active)
        try:
            if self.fetch_app_names_delay:
                await asyncio.sleep(self.fetch_app_names_delay)
            outcomes: dict[str, AppNameOutcome] = {}
            for app_id in app_ids:
                self.fetch_app_name_calls.append(app_id)
                name = self.app_names.get(app_id)
                if name:
                    outcomes[app_id] = AppNameOutcome(name=str(name))
                else:
                    outcomes[app_id] = AppNameOutcome(
                        status=self.app_name_statuses.get(app_id, "not_found"),
                        reason=self.app_name_reasons.get(
                            app_id, "页面已改版，未找到应用名称（可在卡片上手动填写）"
                        ),
                    )
            return outcomes
        finally:
            self._fetch_active -= 1

    async def keepalive(self) -> bool:
        self.keepalive_calls += 1
        if self.keepalive_exception is not None:
            raise self.keepalive_exception
        if self.keepalive_ok:
            self.db.set_kv("session_status", "valid")
            return True
        self.mark_expired()
        return False

    async def update_app(self, app_id: str, ips: list[str]) -> UpdateResult:
        self.update_calls.append((app_id, list(ips)))
        result = self.results.get(app_id, "default")
        if result == "default":
            return UpdateResult(True, "可信 IP 已更新：" + ";".join(ips), changed=True)
        if isinstance(result, Exception):
            raise result
        if callable(result):
            return result(app_id, ips)
        return result

    def mark_expired(self) -> None:
        self.mark_expired_calls += 1
        self.db.set_kv("session_status", "expired")

    def clear_session(self) -> None:
        self.clear_session_calls += 1
        self.session.delete()
        self.db.set_kv("session_status", "none")
        self.db.add_event("info", "login", "已退出登录，本地会话已清除")


class FakeLogin:
    """内存版 LoginManager。"""

    def __init__(self):
        self._state = "idle"
        self._qr: str | None = None
        self._expires: float | None = None
        self._message = ""
        self.calls: list = []

    def to_public(self) -> dict:
        return {
            "state": self._state,
            "qr_image": self._qr,
            "expires_at": self._expires,
            "ttl": 115,
            "message": self._message,
        }

    async def start(self) -> dict:
        self.calls.append("start")
        self._state = "qr_pending"
        self._qr = "data:image/png;base64,iVBORw0KGgo="
        self._expires = 9999999999.0
        self._message = "请使用企业微信 App 扫码登录"
        return self.to_public()

    async def refresh(self) -> dict:
        self.calls.append("refresh")
        return await self.start()

    async def submit_captcha(self, code: str) -> dict:
        self.calls.append(("captcha", code))
        if not isinstance(code, str) or not re.fullmatch(r"\d{4,8}", code.strip()):
            raise LoginFlowError("验证码应为 4–8 位数字")
        if self._state != "need_captcha":
            raise LoginFlowError("当前没有等待短信验证码的登录流程")
        if code.strip() == "000000":
            self._message = "验证码未通过：验证码错误"
            return self.to_public()
        self._state = "success"
        self._qr = None
        self._message = "登录成功"
        return self.to_public()

    async def cancel(self) -> dict:
        self.calls.append("cancel")
        self._state = "idle"
        self._qr = None
        self._message = ""
        return self.to_public()

    async def shutdown(self) -> None:
        return None

    def set_need_captcha(self) -> None:
        self._state = "need_captcha"
        self._qr = None
        self._message = "需要短信验证"


class FakeNotifyLogin:
    """供通知流程测试使用的假 LoginManager：状态机由测试手动推进。"""

    def __init__(self, qr_data_url: str, now=time.time):
        self.qr_data_url = qr_data_url
        self.now = now
        self._state = "idle"
        self._qr: str | None = None
        self._expires: float | None = None
        self._seq = 0
        self._message = ""
        self.start_calls = 0
        self.refresh_calls = 0
        self.cancel_calls = 0
        self.fail_next_start = False

    def to_public(self) -> dict:
        return {
            "state": self._state,
            "qr_image": self._qr,
            "expires_at": self._expires,
            "ttl": 115,
            "message": self._message,
        }

    async def start(self) -> dict:
        self.start_calls += 1
        if self.fail_next_start:
            self.fail_next_start = False
            self._state = "error"
            self._qr = None
            self._expires = None
            self._message = "获取登录二维码失败：模拟失败"
            return self.to_public()
        self._seq += 1
        self._state = "qr_pending"
        self._qr = self.qr_data_url
        self._expires = self.now() + 115 + self._seq * 0.001
        self._message = "请使用企业微信 App 扫码登录"
        return self.to_public()

    async def refresh(self) -> dict:
        self.refresh_calls += 1
        if self._state == "need_captcha":
            return self.to_public()
        return await self.start()

    async def cancel(self) -> dict:
        self.cancel_calls += 1
        self._state = "idle"
        self._qr = None
        self._expires = None
        self._message = ""
        return self.to_public()

    async def shutdown(self) -> None:
        return None

    # ---- 测试推进状态 ----
    def expire(self) -> None:
        self._state = "expired"
        self._qr = None
        self._expires = None
        self._message = "二维码已过期，请点击刷新"

    def set_need_captcha(self) -> None:
        self._state = "need_captcha"
        self._qr = None
        self._message = "需要短信验证"

    def succeed(self) -> None:
        self._state = "success"
        self._qr = None
        self._expires = None
        self._message = "登录成功"
