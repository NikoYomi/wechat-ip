"""API / 调度器测试用的轻量替身（不启动浏览器、不访问网络）。"""

from __future__ import annotations

import re

from wechatip.ip_service import IpDetection
from wechatip.login import LoginFlowError
from wechatip.wecom import UpdateResult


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
        self.results: dict = {}
        self.update_calls: list[tuple[str, list[str]]] = []
        self.mark_expired_calls = 0
        self.clear_session_calls = 0

    async def keepalive(self) -> bool:
        self.keepalive_calls += 1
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
