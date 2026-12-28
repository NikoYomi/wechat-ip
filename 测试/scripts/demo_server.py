"""本地演示 / 界面冒烟用服务（绝不访问真实企业微信与真实 IP 源）。

用内存替身替换 WeComAutomation、LoginManager、IpDetector：
- 公网 IP 固定为文档保留地址 203.0.113.25；
- 「更新可信 IP」只做 0.6s 模拟延时并返回成功；
- 登录弹窗的状态由 DEMO_SCENE 控制（qr / captcha / expired）。

用法（在项目根目录）：
    DEMO_PORT=8799 DEMO_SCENE=qr uv run python 测试/scripts/demo_server.py
数据目录：测试/tmp/demo-data/<scene>（每次启动重置，已被 .gitignore 忽略）。
"""

from __future__ import annotations

import asyncio
import base64
import os
import random
import re
import shutil
import struct
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "测试" / "backend"))

import uvicorn  # noqa: E402

from fakes import FakeAutomation, FakeDetector, ok_detection  # noqa: E402
from mock_ghcr_server import MockGhcrServer, MockGhcrState  # noqa: E402
from mock_github_server import MockGitHubServer, MockGitHubState  # noqa: E402
from mock_wecom_api import MockWecomApiServer, MockWecomApiState  # noqa: E402
from wechatip.config import Settings  # noqa: E402
from wechatip.db import Database  # noqa: E402
from wechatip.main import create_app  # noqa: E402
from wechatip.session import SessionStore  # noqa: E402
from wechatip.wecom import AppNameOutcome, UpdateResult  # noqa: E402

DEMO_IP = "203.0.113.25"
DEMO_APPS = ("1000002", "2000003")


def make_pseudo_qr_png() -> bytes:
    """生成一张看起来像二维码的灰度 PNG（不可扫码，仅用于界面演示/截图）。"""
    size = 25
    rng = random.Random(20261226)
    grid = [[1 if rng.random() < 0.45 else 0 for _ in range(size)] for _ in range(size)]

    def finder(ox: int, oy: int) -> None:
        for y in range(7):
            for x in range(7):
                border = x in (0, 6) or y in (0, 6) or (2 <= x <= 4 and 2 <= y <= 4)
                grid[oy + y][ox + x] = 1 if border else 0

    finder(0, 0)
    finder(size - 7, 0)
    finder(0, size - 7)

    scale = 8
    margin = 2
    width = (size + margin * 2) * scale
    raw = bytearray()
    for py in range(width):
        raw.append(0)  # PNG 行过滤类型 0
        gy = py // scale - margin
        for px in range(width):
            gx = px // scale - margin
            dark = 0 <= gy < size and 0 <= gx < size and grid[gy][gx] == 1
            raw.append(0 if dark else 255)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, width, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


QR_DATA_URL = "data:image/png;base64," + base64.b64encode(make_pseudo_qr_png()).decode("ascii")


DEMO_APP_NAMES = {
    "1000002": "影视插件",
    "2000003": "消息通知助手",
    "3000004": "演示应用",
}


class DemoAutomation(FakeAutomation):
    async def fetch_app_names(
        self, app_ids: list[str], *, timeout_ms: int | None = None
    ) -> dict[str, AppNameOutcome]:
        await asyncio.sleep(0.15)
        self.fetch_app_names_calls.append(list(app_ids))
        outcomes: dict[str, AppNameOutcome] = {}
        for app_id in app_ids:
            self.fetch_app_name_calls.append(app_id)
            name = DEMO_APP_NAMES.get(app_id)
            if name:
                outcomes[app_id] = AppNameOutcome(name=name)
            else:
                outcomes[app_id] = AppNameOutcome(
                    status="not_found",
                    reason="页面已改版，未找到应用名称（可在卡片上手动填写）",
                )
        return outcomes

    async def fetch_app_name(self, app_id: str, *, timeout_ms: int | None = None) -> str | None:
        await asyncio.sleep(0.15)
        self.fetch_app_name_calls.append(app_id)
        return DEMO_APP_NAMES.get(app_id)

    async def keepalive(self) -> bool:
        await asyncio.sleep(0.05)
        self.keepalive_calls += 1
        ts = time.time()
        self.db.set_kv("session_status", "valid")
        self.db.set_kv("session_keepalive_at", ts)
        self.db.set_kv("session_checked_at", ts)
        return True

    async def update_app(self, app_id: str, ips: list[str]) -> UpdateResult:
        await asyncio.sleep(0.6)
        self.update_calls.append((app_id, list(ips)))
        return UpdateResult(True, f"可信 IP 已更新：{';'.join(ips)}（共 {len(ips)} 个）", True)


class DemoLogin:
    def __init__(self, scene: str = "qr") -> None:
        self.scene = scene
        self._state = "idle"
        self._qr: str | None = None
        self._expires_at: float | None = None
        self._message = ""

    def to_public(self) -> dict:
        return {
            "state": self._state,
            "qr_image": self._qr,
            "expires_at": self._expires_at,
            "ttl": 115,
            "message": self._message,
        }

    def _qr_state(self) -> dict:
        self._state = "qr_pending"
        self._qr = QR_DATA_URL
        self._expires_at = time.time() + 115
        self._message = "请使用企业微信 App 扫码登录"
        return self.to_public()

    async def start(self) -> dict:
        if self.scene == "captcha":
            self._state = "need_captcha"
            self._qr = None
            self._expires_at = None
            self._message = "需要短信验证：请输入企业微信发送的验证码"
            return self.to_public()
        if self.scene == "expired":
            self._state = "expired"
            self._qr = None
            self._expires_at = None
            self._message = "二维码已过期，请点击刷新"
            return self.to_public()
        return self._qr_state()

    async def refresh(self) -> dict:
        if self._state == "need_captcha":
            return self.to_public()
        if self.scene == "expired":
            self.scene = "qr"
        return self._qr_state()

    async def submit_captcha(self, code: str) -> dict:
        from wechatip.login import LoginFlowError

        if not re.fullmatch(r"\d{4,8}", (code or "").strip()):
            raise LoginFlowError("验证码应为 4–8 位数字")
        if self._state != "need_captcha":
            raise LoginFlowError("当前没有等待短信验证码的登录流程")
        if code.strip() == "000000":
            self._message = "验证码未通过：验证码错误，请重新输入"
            return self.to_public()
        self._state = "success"
        self._qr = None
        self._message = "登录成功，会话已保存并开始保活"
        return self.to_public()

    async def cancel(self) -> dict:
        self._state = "idle"
        self._qr = None
        self._expires_at = None
        self._message = ""
        return self.to_public()

    async def shutdown(self) -> None:
        return None


def seed(settings: Settings, session_expired: bool = False, notify_enabled: bool = False) -> None:
    now = time.time()
    db = Database(settings.db_path)
    session = SessionStore(settings.session_path)
    session.save(
        {
            "cookies": [
                {"name": "sid", "value": "demo-only-not-a-real-cookie", "domain": "127.0.0.1", "path": "/"}
            ],
            "origins": [],
        }
    )
    for app_id in DEMO_APPS:
        db.add_app(app_id)
        db.set_app_name(app_id, DEMO_APP_NAMES.get(app_id, ""))
    for app_id in DEMO_APPS:
        db.record_app_result(app_id, True, f"可信 IP 已更新：{DEMO_IP}（共 1 个）", ts=now - 42)
    session_status = "expired" if session_expired else "valid"
    for key, value in {
        "last_ip": DEMO_IP,
        "last_ip_source": "https://myip.ipip.net",
        "last_ip_agreement": 2,
        "last_check_at": now - 47,
        "last_check_ok": True,
        "last_check_error": None,
        "last_synced_ip": DEMO_IP,
        "last_update_at": now - 42,
        "last_update_ok": True,
        "session_status": session_status,
        "session_updated_at": now - 3600,
        "session_checked_at": now - 47,
        "session_keepalive_at": now - 47 if not session_expired else now - 320,
    }.items():
        db.set_kv(key, value)

    db.add_event("warning", "ip", "公网 IP 检测失败：所有查询源均不可用（已保留上次结果）", ts=now - 7200)
    db.add_event("info", "system", "已添加应用 1000002", ts=now - 5400)
    db.add_event("info", "system", "已添加应用 2000003", ts=now - 5350)
    db.add_event("success", "login", "扫码登录成功，会话已保存并开始保活", ts=now - 3600)
    if session_expired:
        db.add_event("error", "login", "登录已失效，请重新扫码登录", ts=now - 30)
    if notify_enabled:
        db.set_kv(
            "notify_settings",
            {
                "enabled": True,
                "corpid": "wwdemo",
                "agent_id": 1000002,
                "secret": "demo-secret-123",
                "touser": "@all",
                "base_url": "http://192.0.2.99:8723",
            },
        )
    db.add_event(
        "info",
        "ip",
        f"检测到公网 IP：{DEMO_IP}（来源 myip.ipip.net，2 个来源一致）",
        ts=now - 3540,
    )
    for app_id in DEMO_APPS:
        db.add_event(
            "success", "update", f"应用 {app_id}：可信 IP 已更新：{DEMO_IP}（共 1 个）", ts=now - 3480
        )
    db.close()


def main() -> None:
    scene = os.environ.get("DEMO_SCENE", "qr")
    session_expired = os.environ.get("DEMO_SESSION", "valid") == "expired"
    notify_enabled = os.environ.get("DEMO_NOTIFY", "0") == "1"
    update_mode = os.environ.get("DEMO_UPDATE", "0")  # "0" | "1"(GitHub 有新版本) | "ghcr"(私有仓库回退 GHCR)
    port = int(os.environ.get("DEMO_PORT", "8799"))
    host = os.environ.get("DEMO_HOST", "127.0.0.1")
    data_dir = ROOT / "测试" / "tmp" / "demo-data" / f"{scene}-{'expired' if session_expired else 'valid'}"
    if data_dir.exists():
        shutil.rmtree(data_dir)

    # 假的企业微信应用消息 API：演示/冒烟里的通知推送与「发送测试消息」都走它，不访问真实企业微信
    api_state = MockWecomApiState()
    api_server = MockWecomApiServer(api_state).start()

    # 假的 GitHub Releases API + 假的 GHCR API：版本检查走本地 mock，不访问外网
    if update_mode == "1":
        github_state = MockGitHubState(
            release={
                "tag_name": "v9.9.9",
                "html_url": "https://github.com/NikoYomi/wechat-ip/releases/tag/v9.9.9",
                "published_at": "2026-12-26T10:00:00Z",
                "body": "## 更新内容\n- 新增企业微信通知\n- 新增版本检查\n- 其他问题修复",
            }
        )
        ghcr_state = MockGhcrState(tags=["latest", "sha-abc1234", "0.1.11"])
    elif update_mode == "ghcr":
        # 私有仓库：匿名 GitHub API 404 → 回退到公开 GHCR 标签（无 Release 说明/发布时间）
        github_state = MockGitHubState(status=404)
        ghcr_state = MockGhcrState(tags=["latest", "sha-abc1234", "0.1.11", "v0.2.0"])
    else:
        github_state = MockGitHubState(
            release={
                "tag_name": "v0.1.11",
                "html_url": "https://github.com/NikoYomi/wechat-ip/releases/tag/v0.1.11",
                "published_at": "2026-12-26T10:00:00Z",
                "body": "当前版本",
            }
        )
        ghcr_state = MockGhcrState(tags=["latest", "sha-abc1234", "0.1.11"])
    github_server = MockGitHubServer(github_state).start()
    ghcr_server = MockGhcrServer(ghcr_state).start()

    settings = Settings(
        data_dir=data_dir,
        host=host,
        port=port,
        scheduler_enabled=True,
        static_dir=ROOT / "web" / "dist",
        ip_check_interval=180,
        keepalive_interval=300,
        wecom_api_origin=api_server.origin,
        update_url=github_server.release_url,
        ghcr_api_origin=ghcr_server.origin,
        pbkdf2_iterations=50_000,  # 演示/冒烟用较低迭代，登录更快（正式默认 300000）
    )
    seed(settings, session_expired=session_expired, notify_enabled=notify_enabled)

    db = Database(settings.db_path)
    session = SessionStore(settings.session_path)
    detector = FakeDetector(ok_detection(DEMO_IP))
    automation = DemoAutomation(session, db)
    login = DemoLogin(scene)
    app = create_app(
        settings,
        detector=detector,
        automation=automation,
        login_manager=login,
        start_scheduler=True,
        notify_poll_interval=0.05,
    )
    try:
        uvicorn.run(app, host=host, port=port, log_level="warning")
    finally:
        api_server.close()
        github_server.close()
        ghcr_server.close()


if __name__ == "__main__":
    main()
