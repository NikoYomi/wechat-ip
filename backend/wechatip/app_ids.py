"""企业微信应用地址/ID 的规范化（单个与批量输入）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_MODAPI_RE = re.compile(r"modApiApp/(\d{4,20})(?!\d)")
_APPS_RE = re.compile(r"(?:#|/)apps/(\d{4,20})(?!\d)")
# 批量输入分隔符：英文/中文逗号、英文/中文分号、顿号、任意空白（空格/Tab/换行）
_BATCH_SPLIT_RE = re.compile(r"[,，;；、\s]+")

# 一次批量添加的最大数量（防止误粘贴超长文本一次建太多应用）
MAX_BATCH_APPS = 50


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


def scrub_token(token: str, limit: int = 80) -> str:
    """把输入片段压缩成可展示的短文本（用于无效项提示，不含多余空白）。"""
    text = " ".join(str(token).split())
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def split_app_input(raw: str | None) -> list[str]:
    """把批量输入按 , ， ; ； 、 与空白（空格/Tab/换行）切分为去空的片段列表。"""
    if raw is None:
        return []
    return [part for part in _BATCH_SPLIT_RE.split(str(raw).strip()) if part]


@dataclass
class ParsedApps:
    """批量输入解析结果。"""

    app_ids: list[str] = field(default_factory=list)  # 合法且输入内去重（保序）的应用 ID
    duplicates: list[str] = field(default_factory=list)  # 输入内重复出现（首次之后）的应用 ID
    invalid: list[tuple[str, str]] = field(default_factory=list)  # (原始片段, 中文原因)


def parse_app_inputs(raw: str | None) -> ParsedApps:
    """解析可能包含多个 ID/应用地址的批量输入；无效项单独报告而不是整体失败。"""
    parsed = ParsedApps()
    seen: set[str] = set()
    for token in split_app_input(raw):
        try:
            app_id = normalize_app_input(token)
        except ValueError as exc:
            parsed.invalid.append((scrub_token(token), str(exc)))
            continue
        if app_id in seen:
            if app_id not in parsed.duplicates:
                parsed.duplicates.append(app_id)
            continue
        seen.add(app_id)
        parsed.app_ids.append(app_id)
    return parsed
