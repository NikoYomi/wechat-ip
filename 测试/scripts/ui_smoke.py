"""界面冒烟测试 + 截图（真实浏览器驱动真实前端 + 本地演示服务，不访问真实企业微信）。

用法（项目根目录）：
    uv run python 测试/scripts/ui_smoke.py

浏览器优先使用 WECHATIP_BROWSER_EXECUTABLE 指定的可执行文件，其次本机 Chrome，
再次 Playwright 自带的 Chromium。截图输出到 测试/screenshots/。
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parent
SHOTS = ROOT / "测试" / "screenshots"
SHOTS.mkdir(parents=True, exist_ok=True)

QR_ALT = "企业微信管理后台登录二维码，请使用企业微信扫码"


def find_browser() -> str | None:
    candidates = [
        os.environ.get("WECHATIP_BROWSER_EXECUTABLE"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


@asynccontextmanager
async def demo_server(scene: str, port: int, session: str = "valid"):
    env = {
        **os.environ,
        "DEMO_SCENE": scene,
        "DEMO_PORT": str(port),
        "DEMO_SESSION": session,
    }
    proc = subprocess.Popen(
        [sys.executable, str(SCRIPTS / "demo_server.py")],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    origin = f"http://127.0.0.1:{port}"
    try:
        async with httpx.AsyncClient() as client:
            deadline = time.monotonic() + 30
            while True:
                if proc.poll() is not None:
                    out = proc.stdout.read().decode(errors="replace") if proc.stdout else ""
                    raise RuntimeError(f"演示服务提前退出：\n{out[-2000:]}")
                try:
                    response = await client.get(origin + "/api/health", timeout=2)
                    if response.status_code == 200:
                        break
                except Exception:
                    pass
                if time.monotonic() > deadline:
                    raise RuntimeError("演示服务启动超时")
                await asyncio.sleep(0.2)
        # 等调度器完成启动后的首轮检测
        async with httpx.AsyncClient(base_url=origin) as client:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                status = (await client.get("/api/status")).json()
                if (
                    status["ip"]["current"] == "203.0.113.25"
                    and not status["scheduler"]["busy"]
                    and status["ip"]["next_check_at"] is not None
                ):
                    break
                await asyncio.sleep(0.15)
        yield origin
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()


def attach_error_collectors(page) -> list[str]:
    errors: list[str] = []

    def is_expected_bad_input(url: str, status: int = 400) -> bool:
        # 冒烟流程中会故意提交一次非法应用地址，预期得到 400
        return status == 400 and url.endswith("/api/apps")

    def on_console(message):
        if message.type != "error":
            return
        url = (message.location or {}).get("url", "")
        if "status of 400" in message.text and url.endswith("/api/apps"):
            return
        errors.append(f"console.error: {message.text}")

    def on_response(response):
        if response.status >= 400 and not is_expected_bad_input(response.url, response.status):
            errors.append(f"HTTP {response.status} {response.url}")

    page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
    page.on("console", on_console)
    page.on("response", on_response)
    return errors


async def wait_until(check, *, timeout: float = 10.0, message: str = "条件"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await check():
            return
        await asyncio.sleep(0.1)
    raise AssertionError(f"等待超时：{message}")


async def settle(page, ms: int = 350) -> None:
    await page.evaluate("() => document.fonts.ready.then(() => true)")
    await page.wait_for_timeout(ms)


async def shot(page, name: str, *, full_page: bool = True) -> None:
    await page.screenshot(path=str(SHOTS / name), full_page=full_page)
    print(f"  ✓ 截图 测试/screenshots/{name}")


async def no_horizontal_scroll(page, label: str) -> None:
    overflow = await page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow <= 1, f"{label} 出现横向溢出 {overflow}px"


async def run_main_flow(browser, origin: str) -> None:
    print("场景：主流程（桌面 1440×1000）")
    ctx = await browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    page = await ctx.new_page()
    errors = attach_error_collectors(page)

    await page.goto(origin + "/", wait_until="networkidle")
    await page.get_by_role("heading", name="总览").wait_for()
    await page.get_by_text("203.0.113.25").first.wait_for()
    await settle(page, 600)
    await no_horizontal_scroll(page, "桌面总览")
    await shot(page, "01-dashboard-dark.png")

    # 主题切换
    await page.locator("aside").get_by_role("button", name="切换为亮色主题").click()
    await page.wait_for_timeout(450)
    await shot(page, "02-dashboard-light.png")
    await page.locator("aside").get_by_role("button", name="切换为暗色主题").click()
    await page.wait_for_timeout(300)

    # 应用管理：添加（完整 URL）→ 停用 → 启用 → 非法输入 → 删除
    await page.locator("aside").get_by_role("button", name="应用管理").click()
    await page.get_by_role("heading", name="应用管理").wait_for()
    await settle(page)
    await shot(page, "03-apps.png")

    app_input = page.get_by_label("应用地址或应用 ID")
    await app_input.fill(
        "https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/3000004"
    )
    await page.get_by_text("将添加应用 ID").wait_for()
    await page.get_by_role("button", name="添加应用").click()
    await page.get_by_text("已添加应用 3000004").wait_for()
    await page.locator("li", has_text="3000004").first.wait_for()

    await page.get_by_role("switch", name="停用应用 3000004").click()
    await page.get_by_role("switch", name="启用应用 3000004").wait_for()
    await page.get_by_role("switch", name="启用应用 3000004").click()
    await page.get_by_role("switch", name="停用应用 3000004").wait_for()

    await app_input.fill("not-an-app")
    await page.get_by_role("button", name="添加应用").click()
    await page.get_by_role("alert").filter(has_text="无法识别的应用地址").wait_for()
    await app_input.fill("")
    await wait_until(
        lambda: page.get_by_role("button", name="添加应用").is_disabled(),
        message="清空输入后添加按钮禁用",
    )

    await page.get_by_role("button", name="删除应用 3000004").click()
    await page.get_by_role("button", name="确认删除").click()
    await page.get_by_text("已删除应用 3000004").wait_for()
    await wait_until(
        lambda: _count_is_zero(page.locator("li", has_text="3000004")),
        message="应用 3000004 已从列表移除",
    )

    # 事件日志与级别筛选
    await page.locator("aside").get_by_role("button", name="事件日志").click()
    await page.get_by_role("heading", name="事件日志").wait_for()
    await settle(page)
    await shot(page, "04-events.png")
    await page.get_by_role("button", name="警告", exact=True).click()
    await page.wait_for_timeout(250)
    labels = await page.locator("main li [role='img']").evaluate_all(
        "els => els.map(e => e.getAttribute('aria-label'))"
    )
    assert labels and all(label == "级别：警告" for label in labels), labels
    await page.get_by_role("button", name="全部", exact=True).click()

    # 设置：调整 IP 检测间隔并保存
    await page.locator("aside").get_by_role("button", name="设置").click()
    await page.get_by_role("heading", name="设置").wait_for()
    await settle(page)
    await shot(page, "05-settings.png")
    await page.get_by_label("IP 检测间隔").select_option("300")
    await page.get_by_role("button", name="保存设置").click()
    await page.get_by_text("设置已保存").wait_for()
    await wait_until(
        lambda: page.get_by_role("button", name="保存设置").is_disabled(),
        message="保存设置按钮已禁用",
    )
    async with httpx.AsyncClient(base_url=origin) as client:
        settings = (await client.get("/api/settings")).json()
    assert settings["ip_check_interval"] == 300, settings

    # 总览：手动立即更新可信 IP
    await page.locator("aside").get_by_role("button", name="总览").click()
    await page.get_by_role("heading", name="总览").wait_for()
    await page.get_by_role("button", name="立即更新可信 IP").click()
    await page.get_by_text("可信 IP 已同步到").first.wait_for(timeout=20000)
    await page.wait_for_timeout(500)
    await shot(page, "06-dashboard-after-update.png")

    # 扫码登录弹窗（展示二维码 → 关闭）
    await page.get_by_role("button", name="重新扫码").click()
    dialog = page.get_by_role("dialog")
    await dialog.wait_for()
    qr = page.get_by_alt_text(QR_ALT)
    await qr.wait_for()
    await wait_until(lambda: _qr_loaded(qr), message="二维码图片加载完成")
    await settle(page, 400)
    await shot(page, "07-login-qr.png", full_page=False)
    await page.get_by_role("button", name="关闭登录窗口").click()
    await dialog.wait_for(state="detached")

    # 退出登录的二次确认（只确认出现后取消）
    await page.get_by_role("button", name="退出登录").click()
    await page.get_by_role("button", name="确认退出").wait_for()
    await page.get_by_role("button", name="取消").click()

    async def confirm_exit_gone() -> bool:
        return await page.get_by_role("button", name="确认退出").count() == 0

    await wait_until(confirm_exit_gone, message="取消退出后恢复")

    assert not errors, f"桌面主流程出现浏览器错误：{errors}"
    await ctx.close()


async def _count_is_zero(locator) -> bool:
    return await locator.count() == 0


async def _qr_loaded(locator) -> bool:
    return await locator.evaluate("img => img.complete && img.naturalWidth > 0")


async def run_mobile_flow(browser, origin: str) -> None:
    print("场景：移动端（390×844）")
    ctx = await browser.new_context(
        viewport={"width": 390, "height": 844},
        device_scale_factor=2,
        is_mobile=True,
        has_touch=True,
        locale="zh-CN",
    )
    page = await ctx.new_page()
    errors = attach_error_collectors(page)

    await page.goto(origin + "/#/dashboard", wait_until="networkidle")
    await page.get_by_role("heading", name="总览").wait_for()
    await page.get_by_text("203.0.113.25").first.wait_for()
    await settle(page, 500)
    await no_horizontal_scroll(page, "移动端总览")
    await shot(page, "08-mobile-dashboard.png")

    await page.get_by_role("button", name="重新扫码").click()
    await page.get_by_role("dialog").wait_for()
    await page.get_by_alt_text(QR_ALT).wait_for()
    await settle(page, 400)
    await shot(page, "09-mobile-login.png", full_page=False)
    await page.get_by_role("button", name="关闭登录窗口").click()
    await page.get_by_role("dialog").wait_for(state="detached")

    bottom_nav = page.locator("nav").last
    await bottom_nav.get_by_role("button", name="应用管理").click()
    await page.get_by_role("heading", name="应用管理").wait_for()
    await settle(page)
    await no_horizontal_scroll(page, "移动端应用管理")
    await shot(page, "10-mobile-apps.png")

    await bottom_nav.get_by_role("button", name="事件日志").click()
    await page.get_by_role("heading", name="事件日志").wait_for()
    await settle(page)
    await no_horizontal_scroll(page, "移动端事件日志")
    await shot(page, "11-mobile-events.png")

    assert not errors, f"移动端出现浏览器错误：{errors}"
    await ctx.close()


async def run_captcha_scene(browser, origin: str) -> None:
    print("场景：扫码后需要短信验证码")
    ctx = await browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-CN")
    page = await ctx.new_page()
    errors = attach_error_collectors(page)

    await page.goto(origin + "/#/dashboard", wait_until="networkidle")
    await page.get_by_role("heading", name="总览").wait_for()
    await page.get_by_role("button", name="重新扫码").click()
    await page.get_by_role("dialog").wait_for()
    code_input = page.locator("#captcha-code")
    await code_input.wait_for()

    # 输入过滤：非数字被剔除
    await code_input.fill("12ab34")
    assert await code_input.input_value() == "1234"
    await page.get_by_role("button", name="提交验证码").wait_for()
    await settle(page, 300)
    await shot(page, "12-login-captcha.png", full_page=False)

    await code_input.fill("000000")
    await page.get_by_role("button", name="提交验证码").click()
    await page.get_by_role("alert").filter(has_text="验证码未通过").wait_for()
    await shot(page, "13-login-captcha-error.png", full_page=False)

    await code_input.fill("123456")
    await page.get_by_role("button", name="提交验证码").click()
    await page.get_by_text("会话已保存并开始保活，正在自动检测并同步可信 IP。").wait_for()
    await shot(page, "14-login-success.png", full_page=False)
    await page.get_by_role("dialog").wait_for(state="detached", timeout=8000)

    assert not errors, f"验证码场景出现浏览器错误：{errors}"
    await ctx.close()


async def run_expired_scene(browser, origin: str) -> None:
    print("场景：二维码过期与刷新")
    ctx = await browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-CN")
    page = await ctx.new_page()
    errors = attach_error_collectors(page)

    await page.goto(origin + "/#/dashboard", wait_until="networkidle")
    await page.get_by_role("heading", name="总览").wait_for()
    await page.get_by_role("button", name="重新扫码").click()
    await page.get_by_role("dialog").wait_for()
    await page.get_by_text("二维码已过期").wait_for()
    await settle(page, 300)
    await shot(page, "15-login-expired.png", full_page=False)

    await page.get_by_role("button", name="刷新二维码").click()
    await page.get_by_alt_text(QR_ALT).wait_for()
    await page.get_by_role("button", name="关闭登录窗口").click()
    await page.get_by_role("dialog").wait_for(state="detached")

    assert not errors, f"过期场景出现浏览器错误：{errors}"
    await ctx.close()


async def run_expired_session_scene(browser, origin: str) -> None:
    print("场景：登录已过期告警")
    ctx = await browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    page = await ctx.new_page()
    errors = attach_error_collectors(page)

    await page.goto(origin + "/", wait_until="networkidle")
    await page.get_by_role("heading", name="总览").wait_for()
    banner = page.get_by_role("alert").filter(has_text="登录已失效，请重新扫码")
    await banner.wait_for()
    await settle(page, 500)
    await shot(page, "16-dashboard-session-expired.png")

    # 其它页面同样显示过期告警
    await page.locator("aside").get_by_role("button", name="应用管理").click()
    await page.get_by_role("heading", name="应用管理").wait_for()
    await banner.wait_for()
    # 从告警条直接打开登录弹窗
    await banner.get_by_role("button", name="重新扫码登录").click()
    await page.get_by_role("dialog").wait_for()
    await page.get_by_role("button", name="关闭登录窗口").click()
    await page.get_by_role("dialog").wait_for(state="detached")

    assert not errors, f"过期告警场景出现浏览器错误：{errors}"
    await ctx.close()


async def main() -> int:
    executable = find_browser()
    print(f"浏览器：{executable or 'Playwright 自带 Chromium'}")
    async with async_playwright() as p:
        launch_kwargs = {"headless": True, "args": ["--no-sandbox"]}
        if executable:
            launch_kwargs["executable_path"] = executable
        browser = await p.chromium.launch(**launch_kwargs)
        try:
            async with demo_server("qr", 8799) as origin:
                await run_main_flow(browser, origin)
                await run_mobile_flow(browser, origin)
            async with demo_server("captcha", 8798) as origin:
                await run_captcha_scene(browser, origin)
            async with demo_server("expired", 8797) as origin:
                await run_expired_scene(browser, origin)
            async with demo_server("qr", 8796, session="expired") as origin:
                await run_expired_session_scene(browser, origin)
        finally:
            await browser.close()
    print("界面冒烟测试全部通过，截图已保存到 测试/screenshots/")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
