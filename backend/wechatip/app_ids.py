"""企业微信应用地址/ID 的规范化。"""

from __future__ import annotations

import re

_MODAPI_RE = re.compile(r"modApiApp/(\d{4,20})(?!\d)")
_APPS_RE = re.compile(r"(?:#|/)apps/(\d{4,20})(?!\d)")


def normalize_app_input(raw: str | None) -> str:
    """把用户输入规范化为企业微信应用 ID。

    接受：纯应用 ID（4–20 位数字）、应用管理页完整地址
    （如 ``https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002``）
    或其中的片段（``#apps/modApiApp/1000002``、``modApiApp/1000002``）。
    """
    if raw is None:
        raise ValueError("请输入应用ID或应用管理页地址")
    text = str(raw).strip()
    if not text:
        raise ValueError("请输入应用ID或应用管理页地址")

    if text.isdigit():
        digits = text
    else:
        match = _MODAPI_RE.search(text) or _APPS_RE.search(text)
        if match:
            digits = match.group(1)
        else:
            stripped = text.rstrip("/")
            if stripped.isdigit():
                digits = stripped
            else:
                raise ValueError(
                    "无法识别的应用地址：请输入纯数字应用ID，或应用管理页地址"
                    "（形如 https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002）"
                )

    if not 4 <= len(digits) <= 20:
        raise ValueError("应用ID 应为 4–20 位数字，请检查输入")
    return digits
