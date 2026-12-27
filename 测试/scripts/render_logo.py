"""把 web/public/logo.svg 渲染为 favicon PNG 与预览图（用系统 Chrome/Playwright，不引入新依赖）。

输出：
- web/public/favicon-32.png（32×32，透明底）
- web/public/apple-touch-icon.png（180×180，透明底）
- 测试/screenshots/logo.svg（副本，给主人预览）
- 测试/screenshots/logo-preview.png（浅色 + 深色背景拼图，含大图与 64/32/16 小尺寸）

用法（项目根目录）：
    uv run python 测试/scripts/render_logo.py
"""

from __future__ import annotations

import asyncio
import base64
import os
import shutil
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
LOGO = ROOT / "web" / "public" / "logo.svg"
PUBLIC = ROOT / "web" / "public"
SHOTS = ROOT / "测试" / "screenshots"


def find_browser() -> str | None:
    for candidate in (
        os.environ.get("WECHATIP_BROWSER_EXECUTABLE"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    return None


def logo_data_url() -> str:
    raw = LOGO.read_bytes()
    return "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii")


async def render() -> None:
    PUBLIC.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    data_url = logo_data_url()
    executable = find_browser()
    async with async_playwright() as p:
        launch_kwargs = {"headless": True}
        if executable:
            launch_kwargs["executable_path"] = executable
        browser = await p.chromium.launch(**launch_kwargs)
        try:
            # 1) favicon PNG（透明背景）
            for name, size in (("favicon-32.png", 32), ("apple-touch-icon.png", 180)):
                ctx = await browser.new_context(
                    viewport={"width": size, "height": size}, device_scale_factor=1
                )
                page = await ctx.new_page()
                await page.set_content(
                    "<!doctype html><html><body style='margin:0;background:transparent'>"
                    f"<img src='{data_url}' width='{size}' height='{size}' "
                    "style='display:block;width:100vw;height:100vh'>"
                    "</body></html>"
                )
                await page.wait_for_timeout(120)
                await page.screenshot(
                    path=str(PUBLIC / name), omit_background=True, clip={"x": 0, "y": 0, "width": size, "height": size}
                )
                await ctx.close()
                print(f"  ✓ web/public/{name}")

            # 2) 预览拼图：深色 + 浅色背景，大图 280px 以及 64 / 32 / 16 小尺寸
            def panel(bg: str, fg: str, label: str, accent: str) -> str:
                sizes = [
                    (280, "280px"),
                    (96, "96px"),
                    (48, "48px"),
                    (32, "32px"),
                    (16, "16px"),
                ]
                imgs_big = "".join(
                    f"<div style='display:flex;flex-direction:column;align-items:center;gap:10px'>"
                    f"<img src='{data_url}' style='width:{px}px;height:{px}px;display:block;border-radius:{max(4, round(px * 0.235))}px;box-shadow:0 18px 48px -18px {accent}'>"
                    f"<span style='font-size:11px;color:{fg};opacity:.7'>{px}px</span></div>"
                    for px, _ in sizes[:1]
                )
                imgs_small = "".join(
                    f"<div style='display:flex;flex-direction:column;align-items:center;gap:8px'>"
                    f"<img src='{data_url}' style='width:{px}px;height:{px}px;display:block'>"
                    f"<span style='font-size:11px;color:{fg};opacity:.7'>{px}px</span></div>"
                    for px, _ in sizes[1:]
                )
                return (
                    f"<section style='flex:1;min-width:0;background:{bg};border-radius:28px;padding:36px 40px;"
                    f"border:1px solid rgba(148,163,184,.22);display:flex;flex-direction:column;gap:26px'>"
                    f"<div style='display:flex;align-items:baseline;justify-content:space-between'>"
                    f"<span style='font-family:-apple-system,\"PingFang SC\",sans-serif;font-size:15px;font-weight:600;color:{fg}'>{label}</span>"
                    f"<span style='font-family:ui-monospace,Menlo,monospace;font-size:12px;color:{fg};opacity:.6'>WeChatIP · 企业可信 IP 守护</span></div>"
                    f"<div style='display:flex;align-items:center;gap:34px'>"
                    f"<div>{imgs_big}</div>"
                    f"<div style='display:flex;align-items:flex-end;gap:22px'>{imgs_small}</div>"
                    f"</div>"
                    f"<div style='display:flex;align-items:center;gap:14px;padding:14px 18px;border-radius:16px;"
                    f"background:{'rgba(255,255,255,.05)' if bg.startswith('#0') else 'rgba(15,23,42,.04)'}'>"
                    f"<img src='{data_url}' style='width:34px;height:34px;display:block'>"
                    f"<div style='font-family:-apple-system,\"PingFang SC\",sans-serif;line-height:1.2'>"
                    f"<div style='font-size:15px;font-weight:600;color:{fg}'>WeChatIP</div>"
                    f"<div style='font-size:12px;color:{fg};opacity:.62'>企业可信 IP 守护</div></div></div>"
                    f"</section>"
                )

            html = (
                "<!doctype html><html><body style='margin:0;padding:40px;background:#0b1220'>"
                "<div style='display:flex;gap:28px;width:1180px'>"
                + panel("#0b1220", "#f1f5f9", "深色背景（默认主题）", "rgba(34,197,94,0.35)")
                + panel("#f3f5f9", "#0f172a", "浅色背景", "rgba(15,23,42,0.3)")
                + "</div></body></html>"
            )
            ctx = await browser.new_context(viewport={"width": 1260, "height": 620}, device_scale_factor=1)
            page = await ctx.new_page()
            await page.set_content(html)
            await page.wait_for_timeout(200)
            await page.screenshot(path=str(SHOTS / "logo-preview.png"), full_page=True)
            await ctx.close()
            print("  ✓ 测试/screenshots/logo-preview.png")
        finally:
            await browser.close()
    shutil.copyfile(LOGO, SHOTS / "logo.svg")
    print("  ✓ 测试/screenshots/logo.svg")


if __name__ == "__main__":
    asyncio.run(render())
