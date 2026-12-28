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

from wechatip.wecom_crypto import WeComCrypto

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parent
SHOTS = ROOT / "测试" / "screenshots"
SHOTS.mkdir(parents=True, exist_ok=True)

QR_ALT = "企业微信管理后台登录二维码，请使用企业微信扫码"
DEFAULT_PASSWORD = "admin123456"
# 主流程在设置页把密码改成它，随后同进程的移动端流程要用新密码登录
SMOKE_NEW_PASSWORD = "SmokePass#2026"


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
async def demo_server(
    scene: str,
    port: int,
    session: str = "valid",
    notify: bool = False,
    update: "bool | str" = False,
):
    env = {
        **os.environ,
        "DEMO_SCENE": scene,
        "DEMO_PORT": str(port),
        "DEMO_SESSION": session,
        "DEMO_NOTIFY": "1" if notify else "0",
        "DEMO_UPDATE": "1" if update is True else (str(update) if update else "0"),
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
        # 等调度器完成启动后的首轮检测（/api/status 需要登录：先用默认账号登录一次）
        async with httpx.AsyncClient(base_url=origin) as client:
            login = await client.post(
                "/api/auth/login", json={"username": "admin", "password": DEFAULT_PASSWORD}
            )
            assert login.status_code == 200, f"演示服务默认账号登录失败：{login.text}"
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

    expected_401 = (
        "/api/auth/login",  # 故意输错密码/旧密码
        "/api/status",  # 「会话被踢 → 401 自动回登录页」场景中轮询/加载触发的 401
        "/api/apps",
        "/api/events",
        "/api/events/cleanup",
        "/api/version",
        "/api/settings",
    )

    def url_path(url: str) -> str:
        return url.split("?", 1)[0]

    def is_expected_bad_input(url: str, status: int = 400) -> bool:
        # 预期内的错误：非法应用地址（400）、改密码故意输错当前密码（400）；
        # 登录流程故意用错密码/旧密码、会话被踢后的 401
        if status == 400 and url_path(url).endswith(("/api/apps", "/api/auth/password")):
            return True
        if status == 401 and any(url_path(url).endswith(path) for path in expected_401):
            return True
        return False

    def on_console(message):
        if message.type != "error":
            return
        url = url_path((message.location or {}).get("url", ""))
        if "status of 400" in message.text and url.endswith(("/api/apps", "/api/auth/password")):
            return
        if "status of 401" in message.text and any(url.endswith(path) for path in expected_401):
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


async def login_ui(
    page,
    origin: str,
    username: str = "admin",
    password: str = DEFAULT_PASSWORD,
    *,
    goto_path: str = "/",
    expect_heading: str = "总览",
) -> None:
    """打开页面 → 在登录页输入账号密码 → 登录成功进入应用（默认等总览标题）。"""
    await page.goto(origin + goto_path, wait_until="networkidle")
    await page.get_by_role("heading", name="登录管理面板").wait_for()
    await page.get_by_label("用户名", exact=True).fill(username)
    await page.get_by_label("密码", exact=True).fill(password)
    await page.get_by_role("button", name="登录", exact=True).click()
    if expect_heading:
        await page.get_by_role("heading", name=expect_heading).wait_for()


async def assert_right_aligned(locator, label: str) -> None:
    """按钮所在的操作行应右对齐（justify-end）。"""
    classes = await locator.evaluate(
        "el => (el.parentElement ? el.parentElement.className : '')"
    )
    assert "justify-end" in str(classes), f"{label} 应右对齐（justify-end），实际父级 class={classes}"


async def no_horizontal_scroll(page, label: str) -> None:
    overflow = await page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow <= 1, f"{label} 出现横向溢出 {overflow}px"


async def run_main_flow(browser, origin: str) -> None:
    print("场景：主流程（桌面 1440×1000）")
    ctx = await browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    await ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    page = await ctx.new_page()
    errors = attach_error_collectors(page)

    # 登录页：未登录访问任何页面都会显示登录页（暗色 / 错误提示 / 亮色 / 回车提交）
    await page.goto(origin + "/", wait_until="networkidle")
    await page.get_by_role("heading", name="登录管理面板").wait_for()

    # favicon / logo：链接存在且静态资源 200；登录页使用统一品牌 logo
    link_rels = await page.locator(
        'link[rel="icon"], link[rel="apple-touch-icon"]'
    ).evaluate_all("els => els.map(e => [e.getAttribute('rel'), e.getAttribute('href'), e.getAttribute('type')])")
    assert ["icon", "/logo.svg", "image/svg+xml"] in link_rels, link_rels
    assert any(rel == "icon" and href == "/favicon-32.png" for rel, href, _ in link_rels), link_rels
    assert any(rel == "apple-touch-icon" and href == "/apple-touch-icon.png" for rel, href, _ in link_rels), link_rels
    async with httpx.AsyncClient(base_url=origin) as asset_client:
        for path, ctype in (
            ("/logo.svg", "image/svg+xml"),
            ("/favicon-32.png", "image/png"),
            ("/apple-touch-icon.png", "image/png"),
        ):
            asset = await asset_client.get(path)
            assert asset.status_code == 200 and len(asset.content) > 50, path
            assert ctype in asset.headers.get("content-type", ""), (path, asset.headers.get("content-type"))
        # /favicon.ico 必须是真实 ICO（image/x-icon），不能是 SPA 的 index.html
        ico = await asset_client.get("/favicon.ico")
        assert ico.status_code == 200, ico.status_code
        assert ico.headers.get("content-type", "").split(";")[0].strip() == "image/x-icon", ico.headers.get("content-type")
        assert ico.content[:4] == b"\x00\x00\x01\x00", ico.content[:8]
        assert b"<html" not in ico.content.lower()
        ico_head = await asset_client.head("/favicon.ico")
        assert ico_head.status_code == 200
        assert ico_head.headers.get("content-type", "").split(";")[0].strip() == "image/x-icon"
        # 不存在的常见图标路径返回 404，不落到 SPA 兜底返回 HTML
        for missing in ("/favicon.svg", "/robots.txt"):
            res = await asset_client.get(missing)
            assert res.status_code == 404, (missing, res.status_code)
            assert "<html" not in res.text.lower(), missing
    assert any(href == "/favicon.ico" for _, href, _ in link_rels), link_rels
    await page.locator('img[alt="WeChatIP Logo"]').wait_for()
    await settle(page, 400)
    await no_horizontal_scroll(page, "桌面登录页")
    await shot(page, "00a-login-dark.png", full_page=False)

    await page.get_by_label("用户名", exact=True).fill("admin")
    await page.get_by_label("密码", exact=True).fill("wrong-password")
    await page.get_by_role("button", name="登录", exact=True).click()
    await page.get_by_role("alert").filter(has_text="用户名或密码错误").wait_for()
    await settle(page, 200)
    await shot(page, "00b-login-error.png", full_page=False)

    await page.get_by_role("button", name="切换为亮色主题").click()
    await page.wait_for_timeout(400)
    await shot(page, "00c-login-light.png", full_page=False)
    await page.get_by_role("button", name="切换为暗色主题").click()
    await page.wait_for_timeout(250)

    # 正确密码 + 回车提交
    await page.get_by_label("密码", exact=True).fill(DEFAULT_PASSWORD)
    await page.get_by_label("密码", exact=True).press("Enter")
    await page.get_by_role("heading", name="总览").wait_for()
    await page.get_by_text("203.0.113.25").first.wait_for()
    await page.locator('aside img[src="/logo.svg"]').wait_for()
    await page.get_by_text("影视插件").first.wait_for()
    await page.locator('section[aria-labelledby="apps-section-title"] ul li').first.wait_for()
    dash_rows = await page.locator(
        'section[aria-labelledby="apps-section-title"] ul > li'
    ).count()
    assert dash_rows == 2, f"总览应用列表应为行式布局（2 行），实际 {dash_rows}"
    await settle(page, 600)
    await no_horizontal_scroll(page, "桌面总览")
    await shot(page, "01-dashboard-dark.png")

    # 主题切换
    await page.locator("aside").get_by_role("button", name="切换为亮色主题").click()
    await page.wait_for_timeout(450)
    await shot(page, "02-dashboard-light.png")
    await page.locator("aside").get_by_role("button", name="切换为暗色主题").click()
    await page.wait_for_timeout(300)

    # 应用管理：单个地址添加（完整 URL）→ 停用 → 启用 → 批量添加（混合分隔符/URL/重复/无效）→ 删除
    await page.locator("aside").get_by_role("button", name="应用管理").click()
    await page.get_by_role("heading", name="应用管理").wait_for()
    await settle(page)
    # 新设计：不放大段解释文字（页面顶部 / 输入框下方 / 页面底部说明均已删除）
    apps_html = await page.content()
    for removed in (
        "添加多个企业微信自建应用；IP 变化时会把新 IP 合并进每个已启用应用的企业可信 IP。",
        "支持一次输入多个",
        "停用或删除应用不会修改企业微信后台中已配置的可信 IP",
    ):
        assert removed not in apps_html, f"应用管理页仍出现已删除文案：{removed}"
    await shot(page, "03-apps.png")

    def app_card(app_id: str):
        return page.locator('section[aria-labelledby="apps-list-title"] li', has_text=app_id)

    app_input = page.get_by_label("应用管理页地址或应用 ID")
    await page.get_by_text("影视插件").first.wait_for()
    await page.get_by_text("消息通知助手").first.wait_for()
    await app_card("1000002").get_by_text("应用编号：1000002").wait_for()
    app_grid = page.locator('section[aria-labelledby="apps-list-title"] ul')
    app_cols = await app_grid.evaluate(
        "el => getComputedStyle(el).gridTemplateColumns.split(' ').length"
    )
    assert app_cols == 2, f"应用卡片应为两列网格，实际 {app_cols}"
    # 卡片是新设计语言的扁平单层面板（不是嵌套边框卡片）
    card_radius = await app_card("1000002").evaluate("el => getComputedStyle(el).borderRadius")
    assert card_radius != "0px", card_radius

    await app_input.fill(
        "https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/3000004"
    )
    await page.get_by_text("将添加 1 个应用：").wait_for()
    await page.get_by_role("button", name="添加应用").click()
    await page.get_by_text("成功添加 1 个应用").first.wait_for()
    await app_card("3000004").first.wait_for()
    # 后台自动获取应用名称（演示替身为「演示应用」），前端稍后自动刷新出现
    await app_card("3000004").get_by_text("演示应用").first.wait_for(timeout=12000)

    await page.get_by_role("switch", name="停用应用 3000004").click()
    await page.get_by_role("switch", name="启用应用 3000004").wait_for()
    await page.get_by_role("switch", name="启用应用 3000004").click()
    await page.get_by_role("switch", name="停用应用 3000004").wait_for()

    # 批量添加：中文/英文逗号、顿号、换行、分号、空格混合；含完整 URL、输入内重复、已存在与无效项
    await app_input.fill(
        "3000005, 3000006，3000005、\n"
        "https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/3000007; "
        "3000004 bad-id-xyz"
    )
    # 预览按「规范化后的输入」计数（含已存在但格式合法的 3000004）：4 个候选、1 项重复输入被合并、1 项无效
    await page.get_by_text("将添加 4 个应用：").wait_for()
    await page.get_by_text("3000005、3000006、3000007、3000004").wait_for()
    await page.get_by_text("已合并 1 项重复输入").wait_for()
    await page.get_by_text("另有 1 项无法识别").wait_for()
    await page.get_by_role("button", name="添加应用").click()
    await page.get_by_text("成功添加 3 个应用，跳过 2 个重复，1 个无效").first.wait_for()
    await app_card("3000005").first.wait_for()
    await app_card("3000006").first.wait_for()
    await app_card("3000007").first.wait_for()
    await page.get_by_text("输入中重复，已合并").wait_for()
    await page.get_by_text("已在列表中").wait_for()
    await page.get_by_text("bad-id-xyz").wait_for()
    await page.get_by_text("无法识别的应用地址").wait_for()
    await settle(page, 350)
    await shot(page, "03b-apps-batch-add.png")

    # 取不到名称的应用显示占位，可手动编辑名称
    await app_card("3000005").get_by_text("未命名应用").wait_for()
    await page.get_by_role("button", name="编辑应用名称 3000005").click()
    await page.get_by_label("应用 3000005 名称").fill("批量应用")
    await page.get_by_role("button", name="保存名称").click()
    await app_card("3000005").get_by_text("批量应用").first.wait_for()
    await no_horizontal_scroll(page, "桌面应用管理")

    # 仅无效输入：不新增应用，逐条报告原因
    await app_input.fill("not-an-app")
    await page.get_by_role("button", name="添加应用").click()
    await page.get_by_text("没有新增应用，1 个无效").first.wait_for()
    await page.get_by_text("not-an-app").first.wait_for()

    await app_input.fill("")
    await wait_until(
        lambda: page.get_by_role("button", name="添加应用").is_disabled(),
        message="清空输入后添加按钮禁用",
    )

    for app_id in ("3000004", "3000005", "3000006", "3000007"):
        await page.get_by_role("button", name=f"删除应用 {app_id}").click()
        await page.get_by_role("button", name="确认删除").click()
        await page.get_by_text(f"已删除应用 {app_id}").first.wait_for()
        await wait_until(
            lambda aid=app_id: _count_is_zero(app_card(aid)),
            message=f"应用 {app_id} 已从列表移除",
        )

    # 事件日志与级别筛选
    await page.locator("aside").get_by_role("button", name="事件日志").click()
    await page.get_by_role("heading", name="事件日志").wait_for()
    await settle(page)
    events_html = await page.content()
    assert (
        "登录、IP 检测与可信 IP 更新记录（最多保留最近 500 条，不记录 Cookie 等敏感信息）"
        not in events_html
    ), "事件日志页仍出现已删除说明文字"
    await shot(page, "04-events.png")
    await page.get_by_role("button", name="警告", exact=True).click()
    await page.wait_for_timeout(250)
    labels = await page.locator("main li [role='img']").evaluate_all(
        "els => els.map(e => e.getAttribute('aria-label'))"
    )
    assert labels and all(label == "级别：警告" for label in labels), labels
    await page.get_by_role("button", name="全部", exact=True).click()

    # 事件日志：自动清理设置（弹窗保存 → API 持久化）与手动清理（二次确认、显示条数）
    await page.get_by_role("button", name="自动清理").click()
    auto_dialog = page.get_by_role("dialog")
    await auto_dialog.wait_for()
    await auto_dialog.get_by_role("switch", name="开启自动清理").wait_for()
    await auto_dialog.get_by_role("switch", name="开启自动清理").click()
    await auto_dialog.get_by_label("清理间隔").select_option("3")
    await auto_dialog.get_by_label("全部日志").check()
    await settle(page, 200)
    await shot(page, "04a-events-auto-cleanup.png", full_page=False)
    await auto_dialog.get_by_role("button", name="保存设置").click()
    await page.get_by_text("自动清理设置已保存").first.wait_for()
    await auto_dialog.wait_for(state="detached")
    async with httpx.AsyncClient(base_url=origin) as client:
        await client.post("/api/auth/login", json={"username": "admin", "password": DEFAULT_PASSWORD})
        cleanup_info = (await client.get("/api/events/cleanup")).json()
    assert cleanup_info["settings"] == {"enabled": True, "interval_days": 3, "scope": "all"}, cleanup_info
    assert cleanup_info["counts"]["all"] >= 1 and cleanup_info["counts"]["done"] >= 1, cleanup_info

    # 手动清理：选择「已完成」→ 显示将清理条数 → 确认清理 → 记录清理事件并保留警告
    await page.get_by_role("button", name="清理日志").click()
    cleanup_dialog = page.get_by_role("dialog")
    await cleanup_dialog.wait_for()
    await cleanup_dialog.get_by_label("已完成").check()
    await page.get_by_text("将清理").wait_for()
    await settle(page, 200)
    await shot(page, "04c-events-cleanup-confirm.png", full_page=False)
    await cleanup_dialog.get_by_role("button", name="确认清理").click()
    await page.get_by_text("已清理", exact=False).first.wait_for()
    await cleanup_dialog.wait_for(state="detached")
    async with httpx.AsyncClient(base_url=origin) as client:
        await client.post("/api/auth/login", json={"username": "admin", "password": DEFAULT_PASSWORD})
        after_cleanup = (await client.get("/api/events/cleanup")).json()
        events_after = (await client.get("/api/events?limit=100")).json()
    assert any("已清理" in e["message"] and "已完成" in e["message"] for e in events_after), events_after[:5]
    assert any(e["level"] == "warning" for e in events_after), "已完成清理应保留警告/错误日志"
    assert 1 <= after_cleanup["counts"]["done"] <= 2, after_cleanup  # 清理事件 + 本次测试登录事件
    assert after_cleanup["counts"]["all"] > after_cleanup["counts"]["done"], after_cleanup
    # 还原自动清理为默认（关闭 / 每 7 天 / 已完成），避免影响后续流程
    await page.get_by_role("button", name="自动清理").click()
    auto_dialog = page.get_by_role("dialog")
    await auto_dialog.wait_for()
    await auto_dialog.get_by_role("switch", name="开启自动清理").click()
    await auto_dialog.get_by_label("清理间隔").select_option("7")
    await auto_dialog.get_by_label("已完成").check()
    await auto_dialog.get_by_role("button", name="保存设置").click()
    await auto_dialog.wait_for(state="detached")
    await shot(page, "04b-events-cleanup.png")

    # 设置：横向 tab（账号与安全在第一个）+ IP 合并卡片 + 通知折叠/展开 + 回调 + 关于
    await page.locator("aside").get_by_role("button", name="设置").click()
    await page.get_by_role("heading", name="设置").wait_for()
    tabs = page.get_by_role("tab")
    assert await tabs.all_inner_texts() == [
        "账号与安全",
        "IP 检测与更新",
        "企业微信通知",
        "关于与版本",
    ]
    assert await tabs.nth(0).get_attribute("aria-selected") == "true"
    await page.get_by_text("v0.1.12 · 会话仅保存在本机").wait_for()

    # 账号与安全：默认只显示当前用户名 / 修改密码 / 退出当前登录；改密码表单默认收起
    await page.get_by_text("当前用户名").wait_for()
    await page.get_by_role("button", name="编辑", exact=True).wait_for()
    await page.get_by_role("button", name="修改密码", exact=True).wait_for()
    await page.get_by_role("button", name="退出当前登录", exact=True).wait_for()
    assert await page.locator("#pw-current").count() == 0
    page_text = await page.content()
    for removed in (
        "部署提示",
        "密码只在服务端保存加盐哈希",
        "用户名由环境变量",
        "退出后需要重新输入",
        "可信 IP 上限",
    ):
        assert removed not in page_text, f"设置页仍出现已删除文案：{removed}"
    await settle(page)
    await shot(page, "05-settings.png")

    # 用户名可编辑：客户端校验非法字符；改为 boss 热生效；再改回 admin
    await page.get_by_role("button", name="编辑", exact=True).click()
    username_input = page.locator("#account-username")
    assert await username_input.input_value() == "admin"
    await assert_right_aligned(page.get_by_role("button", name="保存用户名"), "保存用户名")
    await username_input.fill("bad name")
    await page.get_by_role("button", name="保存用户名").click()
    await page.get_by_role("alert").filter(has_text="用户名只能包含字母、数字").first.wait_for()
    await username_input.fill("boss")
    await page.get_by_role("button", name="保存用户名").click()
    await page.locator("aside").get_by_text("boss", exact=True).wait_for()
    await page.get_by_text("用户名已修改").first.wait_for()
    async with httpx.AsyncClient(base_url=origin) as client:
        boss_login = await client.post(
            "/api/auth/login", json={"username": "boss", "password": DEFAULT_PASSWORD}
        )
        assert boss_login.status_code == 200 and boss_login.json()["username"] == "boss"
        me = (await client.get("/api/auth/me")).json()
        assert me["authenticated"] is True and me["username"] == "boss", me
    await page.get_by_role("button", name="编辑", exact=True).click()
    await page.locator("#account-username").fill("admin")
    await page.get_by_role("button", name="保存用户名").click()
    await page.locator("aside").get_by_text("admin", exact=True).wait_for()

    # IP 检测与更新：行式设置项（左侧标签、右侧控件），无解释段落
    await page.get_by_role("tab", name="IP 检测与更新").click()
    await page.get_by_label("IP 检测间隔").wait_for()
    await page.get_by_label("Cookie 保活间隔").wait_for()
    await page.get_by_role("switch", name="自动更新可信 IP").wait_for()
    ip_text = await page.content()
    assert "可信 IP 上限" not in ip_text and "会话保活" not in ip_text
    assert "检测到 IP 变化后自动更新可信 IP" not in ip_text
    assert "定期用已保存的会话访问管理后台" not in ip_text
    assert "定期查询本机公网出口 IP 并交叉验证。" not in ip_text
    await page.get_by_label("IP 检测间隔").select_option("300")
    await assert_right_aligned(page.get_by_role("button", name="保存设置"), "IP 保存设置")
    await settle(page)
    await shot(page, "05a-settings-ip.png")

    # 企业微信通知（未配置 → 直接展开表单；无站点地址输入框；两个开关含更新IP通知）
    await page.get_by_role("tab", name="企业微信通知").click()
    await page.get_by_text("回调未配置").wait_for()
    assert await page.locator("#notify-base-url").count() == 0
    assert await page.get_by_label("站点地址（可选）").count() == 0
    await page.get_by_role("switch", name="启用/关闭微信通知").wait_for()
    await page.get_by_role("switch", name="开启更新IP通知").wait_for()
    assert await page.get_by_role("button", name="修改配置").count() == 0

    # 回调地址按当前访问地址拼接
    callback_url_input = page.locator("#notify-callback-url")
    assert await callback_url_input.input_value() == origin + "/api/wecom/callback"

    # 输入框外不再有解释段落；精简后的提示放进 placeholder
    notify_html = await page.content()
    for removed in (
        "企业微信管理后台「我的企业」页面底部可查看。",
        "用于发送通知的企业微信自建应用 ID。",
        "Secret 只写不读：保存后不会在任何页面或接口回显",
        "多个成员用 | 分隔；@all 表示应用可见范围内的全部成员。",
        "Token 只写不读：保存后不会在任何页面或接口回显",
        "必须是 43 位 Base64 字符（A–Z、a–z、0–9、+、/），同样只写不读",
        "配置企业微信「接收消息」回调后，登录需要短信验证码时可直接在企业微信里回复",
        "登录需要短信验证码时，请直接回复「#123456」",
        "登录二维码过期（约 115 秒）后会自动重新生成并再次推送",
        "检测到未登录或 Cookie 失效时，自动通过企业微信自建应用消息把登录二维码推送给你",
    ):
        assert removed not in notify_html, f"通知设置仍出现已删除的解释文字：{removed}"
    assert await page.locator("#notify-corpid").get_attribute("placeholder") == "ww…，在「我的企业」页面底部查看"
    assert await page.locator("#notify-agent-id").get_attribute("placeholder") == "用于发送通知的自建应用 ID，如 1000002"
    assert await page.locator("#notify-secret").get_attribute("placeholder") == "只写不读，填入应用 Secret"
    assert (
        await page.locator("#notify-touser").get_attribute("placeholder")
        == "多个成员用 | 分隔；@all 表示全部可见成员"
    )
    assert (
        await page.locator("#notify-callback-token").get_attribute("placeholder")
        == "只写不读，企业微信后台设置的 Token（字母数字）"
    )
    assert (
        await page.locator("#notify-callback-aes-key").get_attribute("placeholder")
        == "43 位 Base64 字符（只写不读）"
    )

    notify_secret = "demo-secret-value-123"
    callback_token = "DemoCallbackToken123"
    callback_aes_key = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/abcde"  # 43 位
    await page.get_by_label("企业ID（corpid）").fill("wwdemocorp")
    await page.get_by_label("应用 AgentId").fill("1000002")
    await page.get_by_label("应用 Secret").fill(notify_secret)
    await page.get_by_label("接收人（touser）").fill("@all")
    await page.get_by_role("switch", name="启用/关闭微信通知").click()

    # Secret 显示/隐藏
    secret_input = page.locator("#notify-secret")
    assert await secret_input.get_attribute("type") == "password"
    await page.get_by_role("button", name="显示 Secret").click()
    assert await secret_input.get_attribute("type") == "text"
    await page.get_by_role("button", name="隐藏 Secret").click()
    assert await secret_input.get_attribute("type") == "password"

    # 发送测试消息按钮右对齐
    await assert_right_aligned(page.get_by_role("button", name="发送测试消息"), "发送测试消息")
    # 有未保存修改时点测试发送 → 提示先保存
    await page.get_by_role("button", name="发送测试消息").click()
    await page.get_by_text("请先保存通知设置，再发送测试消息").first.wait_for()

    # 回调配置客户端校验（不会发出保存请求）
    callback_token_input = page.locator("#notify-callback-token")
    callback_aes_input = page.locator("#notify-callback-aes-key")
    assert await callback_token_input.get_attribute("type") == "password"
    assert await callback_aes_input.get_attribute("type") == "password"
    await page.get_by_label("回调 Token").fill("bad token!")
    await page.get_by_label("回调 EncodingAESKey").fill("short")
    await page.get_by_role("button", name="保存设置").click()
    await page.get_by_role("alert").filter(has_text="回调 Token 只能包含字母和数字").first.wait_for()
    await page.get_by_label("回调 Token").fill(callback_token)
    await page.get_by_role("button", name="保存设置").click()
    await page.get_by_role("alert").filter(has_text="EncodingAESKey 必须为 43 位").first.wait_for()
    await page.get_by_role("button", name="显示回调密钥").click()
    assert await callback_token_input.get_attribute("type") == "text"
    assert await callback_aes_input.get_attribute("type") == "text"
    await page.get_by_role("button", name="隐藏回调密钥").click()
    assert await callback_token_input.get_attribute("type") == "password"
    assert await callback_aes_input.get_attribute("type") == "password"
    await page.get_by_label("回调 EncodingAESKey").fill(callback_aes_key)

    # 复制回调地址
    await page.get_by_role("button", name="复制回调地址").click()
    await page.get_by_text("回调地址已复制").first.wait_for()
    copied_text = await page.evaluate("navigator.clipboard.readText()")
    assert copied_text == origin + "/api/wecom/callback", copied_text

    await page.get_by_role("button", name="保存设置").click()
    await page.get_by_text("设置已保存").first.wait_for()
    await wait_until(
        lambda: page.get_by_role("button", name="修改配置").is_visible(),
        message="已配置且启用后通知表单折叠，显示修改配置按钮",
    )
    # 折叠态：只显示两个开关 + 修改配置 + 状态小标；表单字段隐藏
    await page.get_by_role("switch", name="启用/关闭微信通知").wait_for()
    await page.get_by_role("switch", name="开启更新IP通知").wait_for()
    await page.get_by_text("已启用", exact=True).wait_for()
    await page.get_by_text("回调已配置").first.wait_for()
    assert await page.locator("#notify-secret").count() == 0
    assert await page.locator("#notify-callback-token").count() == 0
    assert await page.locator("#notify-callback-url").count() == 0
    page_html = await page.content()
    assert notify_secret not in page_html, "页面上出现了 Secret 明文"
    assert callback_token not in page_html, "页面上出现了回调 Token 明文"
    assert callback_aes_key not in page_html, "页面上出现了 EncodingAESKey 明文"
    await settle(page, 300)
    await shot(page, "05b-settings-notify.png")

    # 折叠态切换「开启更新IP通知」：关闭保存 → API 生效；再开启保存
    await page.get_by_role("switch", name="开启更新IP通知").click()
    await page.get_by_role("button", name="保存设置").click()
    await page.get_by_text("设置已保存").first.wait_for()
    await wait_until(
        lambda: page.get_by_role("button", name="保存设置").is_disabled(),
        message="更新IP通知关闭已保存",
    )
    async with httpx.AsyncClient(base_url=origin) as client:
        await client.post("/api/auth/login", json={"username": "admin", "password": DEFAULT_PASSWORD})
        settings = (await client.get("/api/settings")).json()
    assert settings["notify"]["notify_on_ip_update"] is False, settings["notify"]
    await page.get_by_role("switch", name="开启更新IP通知").click()
    await page.get_by_role("button", name="保存设置").click()
    await page.get_by_text("设置已保存").first.wait_for()
    await wait_until(
        lambda: page.get_by_role("button", name="保存设置").is_disabled(),
        message="更新IP通知开启已保存",
    )

    # 展开配置：占位符提示已配置、输入框清空；截图后发送测试消息
    await page.get_by_role("button", name="修改配置").click()
    await page.locator("#notify-secret").wait_for()
    secret_input = page.locator("#notify-secret")
    callback_token_input = page.locator("#notify-callback-token")
    callback_aes_input = page.locator("#notify-callback-aes-key")
    await wait_until(
        lambda: secret_input.evaluate(
            "el => el.placeholder === '已配置，留空保持不变（只写不读）' && el.value === ''"
        ),
        message="Secret 输入框已清空并提示已配置",
    )
    await wait_until(
        lambda: callback_token_input.evaluate(
            "el => el.placeholder === '已配置，留空保持不变（只写不读）' && el.value === ''"
        ),
        message="回调 Token 输入框已清空并提示已配置",
    )
    await wait_until(
        lambda: callback_aes_input.evaluate(
            "el => el.placeholder === '已配置，留空保持不变（只写不读）' && el.value === ''"
        ),
        message="回调 EncodingAESKey 输入框已清空并提示已配置",
    )
    assert await page.locator("#notify-base-url").count() == 0
    await settle(page, 250)
    await shot(page, "05e-settings-callback.png")

    async with httpx.AsyncClient(base_url=origin) as client:
        login_res = await client.post(
            "/api/auth/login", json={"username": "admin", "password": DEFAULT_PASSWORD}
        )
        assert login_res.status_code == 200
        settings_res = await client.get("/api/settings")
        settings = settings_res.json()
        assert notify_secret not in settings_res.text, "设置接口回显了 Secret"
        assert callback_token not in settings_res.text, "设置接口回显了回调 Token"
        assert callback_aes_key not in settings_res.text, "设置接口回显了 EncodingAESKey"
        events_text = (await client.get("/api/events?limit=50")).text
        assert notify_secret not in events_text, "事件日志泄漏了 Secret"
        assert callback_token not in events_text, "事件日志泄漏了回调 Token"
        assert callback_aes_key not in events_text, "事件日志泄漏了 EncodingAESKey"
    assert settings["ip_check_interval"] == 300, settings
    notify_info = settings["notify"]
    assert notify_info["enabled"] is True and notify_info["configured"] is True
    assert notify_info["has_secret"] is True
    assert notify_info["corpid"] == "wwdemocorp"
    assert notify_info["agent_id"] == 1000002
    assert notify_info["base_url"] == ""
    assert notify_info["notify_on_ip_update"] is True
    assert notify_info["has_callback_token"] is True
    assert notify_info["has_callback_aes_key"] is True
    assert notify_info["callback_configured"] is True
    assert "secret" not in notify_info
    assert "callback_token" not in notify_info and "callback_aes_key" not in notify_info

    # 真实服务端到端：未登录也能访问回调（GET 验证），其他 API 仍 401
    crypto = WeComCrypto(callback_token, callback_aes_key, "wwdemocorp")
    echo_plain = "1616140317555161061"
    echostr = crypto.encrypt(echo_plain)
    cb_params = {
        "msg_signature": crypto.signature("1700000000", "smoke-nonce", echostr),
        "timestamp": "1700000000",
        "nonce": "smoke-nonce",
        "echostr": echostr,
    }
    async with httpx.AsyncClient(base_url=origin) as anon:
        assert (await anon.get("/api/status")).status_code == 401
        cb_res = await anon.get("/api/wecom/callback", params=cb_params)
        assert cb_res.status_code == 200 and cb_res.text == echo_plain, cb_res.text
        bad = await anon.get(
            "/api/wecom/callback", params={**cb_params, "msg_signature": "0" * 40}
        )
        assert bad.status_code == 403

    # 发送测试消息（走本地假企业微信 API，展开态下）
    await page.get_by_role("button", name="发送测试消息").click()
    await page.get_by_text("测试消息已发送，请在企业微信中查看。").wait_for()
    async with httpx.AsyncClient(base_url=origin) as client:
        login_res = await client.post(
            "/api/auth/login", json={"username": "admin", "password": DEFAULT_PASSWORD}
        )
        assert login_res.status_code == 200
        events_text = (await client.get("/api/events?limit=50")).text
    assert "企业微信通知测试：测试消息已发送" in events_text
    assert notify_secret not in events_text

    # 关于与版本 tab：手动「检查更新」仍为最新（操作按钮右对齐）
    await page.get_by_role("tab", name="关于与版本").click()
    await assert_right_aligned(page.get_by_role("button", name="检查更新"), "检查更新")
    await page.get_by_text("已是最新版本").first.wait_for(timeout=10000)
    await page.get_by_role("button", name="检查更新").click()
    await page.get_by_text("已是最新版本").first.wait_for()
    await page.wait_for_timeout(300)
    await shot(page, "05c-settings-about.png")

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

    # 退出企业微信托管会话的二次确认（只确认出现后取消；与网页登录退出是两件事）
    await page.get_by_role("button", name="退出企业微信登录").click()
    await page.get_by_role("button", name="确认退出").wait_for()
    await page.get_by_role("button", name="取消").click()

    async def confirm_exit_gone() -> bool:
        return await page.get_by_role("button", name="确认退出").count() == 0

    await wait_until(confirm_exit_gone, message="取消退出后恢复")

    # ---------- 网页登录鉴权：设置页改密码 → 侧边栏退出 → 旧密码失效/新密码登录并回到原页面 ----------
    await page.locator("aside").get_by_role("button", name="设置").click()
    await page.get_by_role("heading", name="设置").wait_for()
    await page.get_by_role("tab", name="账号与安全").wait_for()
    await page.get_by_text("当前用户名").wait_for()

    # 修改密码表单默认收起，点击「修改密码」才展开
    assert await page.locator("#pw-current").count() == 0
    await page.get_by_role("button", name="修改密码", exact=True).click()
    await page.locator("#pw-current").wait_for()
    await assert_right_aligned(page.get_by_role("button", name="保存新密码"), "保存新密码")

    # 客户端校验：新密码太短
    await page.get_by_label("当前密码", exact=True).fill(DEFAULT_PASSWORD)
    await page.get_by_label("新密码", exact=True).fill("short7")
    await page.get_by_label("确认新密码", exact=True).fill("short7")
    await page.get_by_role("button", name="保存新密码").click()
    await page.get_by_role("alert").filter(has_text="新密码长度至少 8 位").wait_for()

    # 服务端校验：当前密码错误
    await page.get_by_label("当前密码", exact=True).fill("wrong-current")
    await page.get_by_label("新密码", exact=True).fill(SMOKE_NEW_PASSWORD)
    await page.get_by_label("确认新密码", exact=True).fill(SMOKE_NEW_PASSWORD)
    await page.get_by_role("button", name="保存新密码").click()
    await page.get_by_role("alert").filter(has_text="当前密码不正确").wait_for()

    # 正确修改密码：当前会话保持登录
    await page.get_by_label("当前密码", exact=True).fill(DEFAULT_PASSWORD)
    await page.get_by_role("button", name="保存新密码").click()
    await page.get_by_role("status").filter(has_text="密码已修改，当前会话保持登录").wait_for()
    await settle(page, 300)
    await shot(page, "05d-settings-password.png")

    # 侧边栏退出登录 → 回到登录页
    await page.locator("aside").get_by_role("button", name="退出登录").click()
    await page.get_by_role("heading", name="登录管理面板").wait_for()
    await page.get_by_text("已退出登录").wait_for()

    # 未登录直接访问 #/apps 仍显示登录页；登录后回到原来想访问的页面
    await page.goto(origin + "/#/apps", wait_until="networkidle")
    await page.get_by_role("heading", name="登录管理面板").wait_for()
    await page.get_by_label("用户名", exact=True).fill("admin")
    await page.get_by_label("密码", exact=True).fill(DEFAULT_PASSWORD)
    await page.get_by_role("button", name="登录", exact=True).click()
    await page.get_by_role("alert").filter(has_text="用户名或密码错误").wait_for()
    await page.get_by_label("密码", exact=True).fill(SMOKE_NEW_PASSWORD)
    await page.get_by_role("button", name="登录", exact=True).click()
    await page.get_by_role("heading", name="应用管理").wait_for()

    # 会话被踢（Cookie 清掉后继续操作触发 401）→ 自动回到登录页并提示
    await ctx.clear_cookies()
    await page.locator("aside").get_by_role("button", name="事件日志").click()
    await page.get_by_role("heading", name="登录管理面板").wait_for()
    await page.get_by_text("登录已过期，请重新登录").wait_for()
    await shot(page, "00e-login-session-expired.png", full_page=False)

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

    # 移动端登录页（主流程已把密码改为 SMOKE_NEW_PASSWORD，同一演示服务进程）
    await page.goto(origin + "/#/dashboard", wait_until="networkidle")
    await page.get_by_role("heading", name="登录管理面板").wait_for()
    await settle(page, 400)
    await no_horizontal_scroll(page, "移动端登录页")
    await shot(page, "00d-mobile-login.png", full_page=False)
    await page.get_by_label("用户名", exact=True).fill("admin")
    await page.get_by_label("密码", exact=True).fill(SMOKE_NEW_PASSWORD)
    await page.get_by_role("button", name="登录", exact=True).click()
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

    await bottom_nav.get_by_role("button", name="设置").click()
    await page.get_by_role("heading", name="设置").wait_for()
    await page.get_by_role("tablist").wait_for()
    await page.get_by_role("tab", name="账号与安全").wait_for()
    await no_horizontal_scroll(page, "移动端设置页")
    await settle(page)
    await shot(page, "11b-mobile-settings.png")

    assert not errors, f"移动端出现浏览器错误：{errors}"
    await ctx.close()


async def run_captcha_scene(browser, origin: str) -> None:
    print("场景：扫码后需要短信验证码")
    ctx = await browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-CN")
    page = await ctx.new_page()
    errors = attach_error_collectors(page)

    await login_ui(page, origin, goto_path="/#/dashboard")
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

    await login_ui(page, origin, goto_path="/#/dashboard")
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
    print("场景：登录已过期告警（已启用企业微信通知 → 自动推送登录二维码）")
    ctx = await browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    page = await ctx.new_page()
    errors = attach_error_collectors(page)

    await login_ui(page, origin)
    banner = page.get_by_role("alert").filter(has_text="登录已失效，请重新扫码")
    await banner.wait_for()
    # 启用通知时告警条说明二维码已通过企业微信推送
    await page.get_by_text("已通过企业微信应用消息推送登录二维码").first.wait_for()
    # 通知流程自动启动并推送二维码后，会话卡片显示推送进度
    await page.get_by_text("正在推送登录二维码", exact=False).first.wait_for(timeout=10000)
    await settle(page, 500)
    await shot(page, "16-dashboard-session-expired.png")

    # 其它页面同样显示过期告警
    await page.locator("aside").get_by_role("button", name="应用管理").click()
    await page.get_by_role("heading", name="应用管理").wait_for()
    await banner.wait_for()
    # 从告警条打开登录弹窗：应复用通知流程里正在进行的二维码，而不是重新生成
    await banner.get_by_role("button", name="重新扫码登录").click()
    await page.get_by_role("dialog").wait_for()
    await page.get_by_alt_text(QR_ALT).wait_for()
    await page.get_by_role("button", name="关闭登录窗口").click()
    await page.get_by_role("dialog").wait_for(state="detached")

    assert not errors, f"过期告警场景出现浏览器错误：{errors}"
    await ctx.close()


async def _no_update_banner(page) -> bool:
    return await page.get_by_text("发现新版本 v9.9.9").count() == 0


async def run_update_scene(browser, origin: str) -> None:
    print("场景：发现新版本提示（前往 Release / 本次不再提醒 / 忽略此版本 / 关于页检查更新）")
    ctx = await browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    page = await ctx.new_page()
    errors = attach_error_collectors(page)

    await login_ui(page, origin)
    await page.get_by_text("发现新版本 v9.9.9").first.wait_for(timeout=10000)
    await page.get_by_text("v0.1.12").first.wait_for()
    await settle(page, 500)
    await shot(page, "17-update-banner.png")

    # 设置 → 关于与版本：显示更新信息与 Release 链接
    await page.locator("aside").get_by_role("button", name="设置").click()
    await page.get_by_role("heading", name="设置").wait_for()
    await page.get_by_role("tab", name="关于与版本").click()
    await page.get_by_text("发现新版本 v9.9.9（当前 v0.1.12）").wait_for()
    release_link = page.get_by_role("link", name="查看 Release", exact=True)
    assert (
        await release_link.get_attribute("href")
        == "https://github.com/NikoYomi/wechat-ip/releases/tag/v9.9.9"
    )
    await page.get_by_role("button", name="检查更新").click()
    await page.wait_for_timeout(500)
    await page.get_by_text("发现新版本 v9.9.9（当前 v0.1.12）").wait_for()
    await settle(page, 200)
    await shot(page, "18-settings-about-update.png")

    # 回到总览：本次不再提醒（sessionStorage 生效，刷新后本次会话内仍不显示）
    await page.locator("aside").get_by_role("button", name="总览").click()
    await page.get_by_role("heading", name="总览").wait_for()
    await page.get_by_role("button", name="本次不再提醒").click()
    await wait_until(lambda: _no_update_banner(page), message="本次不再提醒后横幅消失")
    await page.reload(wait_until="networkidle")
    await page.get_by_role("heading", name="总览").wait_for()
    await page.wait_for_timeout(900)
    assert await page.get_by_text("发现新版本 v9.9.9").count() == 0
    snoozed = await page.evaluate("() => sessionStorage.getItem('wechatip-update-snoozed')")
    assert snoozed == "9.9.9", snoozed
    assert not errors, f"更新提示场景出现浏览器错误：{errors}"
    await ctx.close()

    # 新浏览器上下文：忽略此版本（localStorage 持久生效，刷新后仍不显示）
    ctx2 = await browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    page2 = await ctx2.new_page()
    errors2 = attach_error_collectors(page2)
    await login_ui(page2, origin)
    await page2.get_by_text("发现新版本 v9.9.9").first.wait_for(timeout=10000)
    await page2.get_by_role("button", name="忽略此版本").click()
    await wait_until(lambda: _no_update_banner(page2), message="忽略此版本后横幅消失")
    await page2.reload(wait_until="networkidle")
    await page2.get_by_role("heading", name="总览").wait_for()
    await page2.wait_for_timeout(900)
    assert await page2.get_by_text("发现新版本 v9.9.9").count() == 0
    ignored = await page2.evaluate("() => localStorage.getItem('wechatip-update-ignored')")
    assert ignored == "9.9.9", ignored
    assert not errors2, f"忽略版本场景出现浏览器错误：{errors2}"
    await ctx2.close()


async def run_update_ghcr_scene(browser, origin: str) -> None:
    print("场景：私有仓库回退 GHCR 版本标签（新版本提示无 Release 说明/发布时间）")
    ctx = await browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    page = await ctx.new_page()
    errors = attach_error_collectors(page)

    await login_ui(page, origin)
    await page.get_by_text("发现新版本 v0.2.0").first.wait_for(timeout=10000)
    await page.get_by_text("v0.1.12").first.wait_for()
    # 回退模式下没有 Release 说明与发布时间，前端仍要正常展示且不报错
    assert await page.get_by_text("Release 说明").count() == 0
    assert await page.get_by_text("发布于").count() == 0
    link = page.get_by_role("link", name="前往 GitHub 查看 Release")
    assert (
        await link.get_attribute("href")
        == "https://github.com/NikoYomi/wechat-ip/releases"
    )
    await settle(page, 500)
    await shot(page, "19-update-ghcr-no-notes.png")

    # 设置 → 关于与版本：无备注也正常显示
    await page.locator("aside").get_by_role("button", name="设置").click()
    await page.get_by_role("heading", name="设置").wait_for()
    await page.get_by_role("tab", name="关于与版本").click()
    await page.get_by_text("发现新版本 v0.2.0（当前 v0.1.12）").wait_for()
    about_link = page.get_by_role("link", name="查看 Release", exact=True)
    assert (
        await about_link.get_attribute("href")
        == "https://github.com/NikoYomi/wechat-ip/releases"
    )
    await settle(page, 300)
    await shot(page, "20-settings-about-ghcr.png")

    # 忽略此版本同样生效
    await page.locator("aside").get_by_role("button", name="总览").click()
    await page.get_by_role("heading", name="总览").wait_for()
    await page.get_by_role("button", name="忽略此版本").click()

    async def gone() -> bool:
        return await page.get_by_text("发现新版本 v0.2.0").count() == 0

    await wait_until(gone, message="忽略后横幅消失")
    assert not errors, f"GHCR 回退更新提示场景出现浏览器错误：{errors}"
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
            async with demo_server("qr", 8796, session="expired", notify=True) as origin:
                await run_expired_session_scene(browser, origin)
            async with demo_server("qr", 8795, update=True) as origin:
                await run_update_scene(browser, origin)
            async with demo_server("qr", 8794, update="ghcr") as origin:
                await run_update_ghcr_scene(browser, origin)
        finally:
            await browser.close()
    print("界面冒烟测试全部通过，截图已保存到 测试/screenshots/")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
