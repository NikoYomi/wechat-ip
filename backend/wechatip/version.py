"""应用版本号与"检查更新"（GitHub Releases）。

- 版本号单一来源：pyproject.toml 的 version（通过安装后的包元数据读取），
  可被环境变量 WECHATIP_VERSION 覆盖（构建时由 Docker build-arg 注入）。
- 检查更新请求 GitHub `releases/latest`，成功缓存 5 分钟、失败缓存 1 分钟；
  所有失败都以中文 error 字段返回（HTTP 200），不会让接口 500。
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable

DEFAULT_VERSION = "0.1.0"
DEFAULT_UPDATE_URL = "https://api.github.com/repos/NikoYomi/wechat-ip/releases/latest"
RELEASES_PAGE_URL = "https://github.com/NikoYomi/wechat-ip/releases"

VERSION_SUCCESS_TTL = 300.0  # 成功缓存 5 分钟
VERSION_ERROR_TTL = 60.0  # 失败缓存 1 分钟
MAX_RELEASE_NOTES_LEN = 6000
_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class VersionCheckError(Exception):
    """检查更新过程中的可预期失败（消息可直接展示给用户）。"""


def normalize_version(value: Any) -> str:
    text = str(value or "").strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    return text


def get_version() -> str:
    """当前应用版本号：WECHATIP_VERSION 环境变量 > 安装包元数据（pyproject）> 默认值。"""
    import os

    env = normalize_version(os.environ.get("WECHATIP_VERSION"))
    if env:
        return env
    try:
        from importlib.metadata import version as package_version

        installed = normalize_version(package_version("wechatip"))
        if installed:
            return installed
    except Exception:  # noqa: BLE001 - 未安装为包时回退默认值
        pass
    return DEFAULT_VERSION


def version_parts(value: str) -> list[int]:
    """解析 `x.y.z` 数字段；遇到 `-`/`+`/空格 或非数字段即停止（与 Mook 行为一致）。"""
    text = normalize_version(value)
    for sep in ("-", "+", " "):
        index = text.find(sep)
        if index >= 0:
            text = text[:index]
    parts: list[int] = []
    for piece in text.split("."):
        if piece.isdigit():
            parts.append(int(piece))
        else:
            break
    return parts


def compare_versions(a: str, b: str) -> int:
    """比较两个点分数字版本：a>b 返回 1，a<b 返回 -1，相等返回 0。忽略 v 前缀与预发布后缀。"""
    pa, pb = version_parts(a), version_parts(b)
    for index in range(max(len(pa), len(pb))):
        x = pa[index] if index < len(pa) else 0
        y = pb[index] if index < len(pb) else 0
        if x != y:
            return 1 if x > y else -1
    return 0


def resolve_update_url(raw: str | None) -> str:
    """把 WECHATIP_UPDATE_URL 解析为 releases/latest API 地址。

    - 空：默认本仓库 GitHub releases/latest；
    - 完整 URL（含 `://`）：原样使用（便于测试指向本地 mock 服务器）；
    - `owner/repo`：拼成 GitHub API 地址。
    """
    text = (raw or "").strip()
    if not text:
        return DEFAULT_UPDATE_URL
    if "://" in text:
        return text
    if _SLUG_RE.match(text):
        return f"https://api.github.com/repos/{text}/releases/latest"
    return text


def truncate_release_notes(text: str, limit: int = MAX_RELEASE_NOTES_LEN) -> str:
    notes = (text or "").strip()
    if len(notes) > limit:
        return notes[:limit] + "…"
    return notes


@dataclass
class VersionInfo:
    current: str
    latest: str = ""
    has_update: bool = False
    release_url: str = ""
    published_at: str = ""
    release_notes: str = ""
    checked_at: int = 0
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _scrub_error(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    if len(text) > 120:
        text = text[:119] + "…"
    return text


class VersionChecker:
    """检查 GitHub 最新 Release，并在内存中缓存结果。"""

    def __init__(
        self,
        *,
        current_version: str | None = None,
        update_url: str | None = None,
        timeout: float = 6.0,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.current_version = normalize_version(current_version) or get_version()
        self.update_url = resolve_update_url(update_url)
        self.timeout = timeout
        self.now = now
        self._cache: VersionInfo | None = None
        self._checked_at: float = 0.0

    def reset_cache(self) -> None:
        self._cache = None
        self._checked_at = 0.0

    async def check(self, force: bool = False) -> VersionInfo:
        import httpx

        now = self.now()
        if not force and self._cache is not None:
            ttl = VERSION_ERROR_TTL if self._cache.error else VERSION_SUCCESS_TTL
            if now - self._checked_at < ttl:
                return VersionInfo(**self._cache.to_dict())

        info = VersionInfo(current=self.current_version, checked_at=int(now))
        try:
            headers = {
                "Accept": "application/vnd.github+json",
                "User-Agent": f"wechatip/{self.current_version}",
                "X-GitHub-Api-Version": "2022-11-28",
            }
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout, follow_redirects=True
                ) as client:
                    response = await client.get(self.update_url, headers=headers)
            except httpx.TimeoutException as exc:
                raise VersionCheckError("检查更新超时，请稍后重试") from exc
            except httpx.HTTPError as exc:
                raise VersionCheckError("无法连接 GitHub，请检查服务器网络") from exc

            if response.status_code == 404:
                raise VersionCheckError("仓库尚未发布任何 Release（HTTP 404）")
            if response.status_code == 403:
                body = response.text.lower()
                if "rate limit" in body:
                    raise VersionCheckError("GitHub API 触发访问频率限制（HTTP 403），请稍后再试")
                raise VersionCheckError("GitHub API 拒绝访问（HTTP 403）")
            if response.status_code != 200:
                raise VersionCheckError(f"GitHub API 返回 HTTP {response.status_code}")
            try:
                data = response.json()
            except ValueError as exc:
                raise VersionCheckError("GitHub API 返回了无法解析的内容") from exc
            if not isinstance(data, dict):
                raise VersionCheckError("GitHub API 返回了无法解析的内容")

            latest = normalize_version(data.get("tag_name"))
            if not latest:
                raise VersionCheckError("未找到最新版本标签")
            info.latest = latest
            info.release_url = str(data.get("html_url") or "")
            info.published_at = str(data.get("published_at") or "")
            info.release_notes = truncate_release_notes(str(data.get("body") or ""))
            info.has_update = compare_versions(latest, self.current_version) > 0
        except VersionCheckError as exc:
            info.error = str(exc)
        except Exception as exc:  # noqa: BLE001 - 任何异常都转成中文错误，不让接口 500
            info.error = "检查更新失败：" + _scrub_error(exc)

        self._cache = VersionInfo(**info.to_dict())
        self._checked_at = now
        return info
