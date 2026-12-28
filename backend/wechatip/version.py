"""应用版本号与"检查更新"（GitHub Releases，私有仓库回退 GHCR 镜像标签）。

- 版本号单一来源：pyproject.toml 的 version（通过安装后的包元数据读取），
  可被环境变量 WECHATIP_VERSION 覆盖（构建时由 Docker build-arg 注入）。
- 检查更新请求 GitHub `releases/latest`，成功缓存 5 分钟、失败缓存 1 分钟；
  所有失败都以中文 error 字段返回（HTTP 200），不会让接口 500。
- 可选 `WECHATIP_GITHUB_TOKEN`：带上 `Authorization: Bearer <token>` 访问私有仓库。
- 未配置 token 且 GitHub API 返回 404（私有仓库匿名不可见）时，回退到公开的
  GHCR 镜像标签列表（匿名 token + `/v2/<repo>/tags/list`），取形如 `x.y.z` /
  `vx.y.z` 的最大语义版本作为 latest（无 Release 说明/发布时间）。
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable

DEFAULT_VERSION = "0.1.14"
DEFAULT_UPDATE_URL = "https://api.github.com/repos/NikoYomi/wechat-ip/releases/latest"
RELEASES_PAGE_URL = "https://github.com/NikoYomi/wechat-ip/releases"

DEFAULT_GHCR_API_ORIGIN = "https://ghcr.io"
DEFAULT_GHCR_REPOSITORY = "nikoyomi/wechat-ip"
# 私有仓库无 token 时回退到 GHCR tag 列表，没有 Release notes，链接指向 Releases 页
GHCR_RELEASES_URL = "https://github.com/NikoYomi/wechat-ip/releases"
GHCR_TOKEN_DEFAULT_TTL = 300.0

VERSION_SUCCESS_TTL = 300.0  # 成功缓存 5 分钟
VERSION_ERROR_TTL = 60.0  # 失败缓存 1 分钟
MAX_RELEASE_NOTES_LEN = 6000
_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_VERSION_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


class VersionCheckError(Exception):
    """检查更新过程中的可预期失败（消息可直接展示给用户）。"""


class _GitHubNotFound(Exception):
    """匿名访问 GitHub API 返回 404：尝试回退到 GHCR 镜像标签。"""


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


def parse_ghcr_version_tags(tags: Iterable[str]) -> list[str]:
    """从 GHCR 镜像标签里筛出形如 `x.y.z` / `vx.y.z` 的版本号（规范化为无 v 前缀）。"""
    versions: list[str] = []
    for tag in tags:
        match = _VERSION_TAG_RE.fullmatch(str(tag).strip())
        if match:
            normalized = f"{int(match.group(1))}.{int(match.group(2))}.{int(match.group(3))}"
            if normalized not in versions:
                versions.append(normalized)
    return versions


def pick_latest_ghcr_version(tags: Iterable[str]) -> str:
    """返回 GHCR 标签中语义版本最大的版本号（无可用标签时返回空字符串）。"""
    versions = parse_ghcr_version_tags(tags)
    if not versions:
        return ""
    return max(versions, key=lambda value: tuple(version_parts(value)))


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
    """检查 GitHub 最新 Release（私有仓库匿名 404 时回退 GHCR 镜像标签），并在内存中缓存。"""

    def __init__(
        self,
        *,
        current_version: str | None = None,
        update_url: str | None = None,
        timeout: float = 6.0,
        now: Callable[[], float] = time.time,
        github_token: str | None = None,
        ghcr_api_origin: str = DEFAULT_GHCR_API_ORIGIN,
        ghcr_repository: str = DEFAULT_GHCR_REPOSITORY,
    ) -> None:
        self.current_version = normalize_version(current_version) or get_version()
        self.update_url = resolve_update_url(update_url)
        self.timeout = timeout
        self.now = now
        # 只用于请求头；绝不写入日志/错误/响应
        self.github_token = (github_token or "").strip()
        self.ghcr_api_origin = (ghcr_api_origin or DEFAULT_GHCR_API_ORIGIN).rstrip("/")
        self.ghcr_repository = (
            (ghcr_repository or DEFAULT_GHCR_REPOSITORY).strip().strip("/")
        )
        self._cache: VersionInfo | None = None
        self._checked_at: float = 0.0
        self._ghcr_token: str = ""
        self._ghcr_token_expires_at: float = 0.0

    def reset_cache(self) -> None:
        self._cache = None
        self._checked_at = 0.0
        self._ghcr_token = ""
        self._ghcr_token_expires_at = 0.0

    async def check(self, force: bool = False) -> VersionInfo:
        import httpx

        now = self.now()
        if not force and self._cache is not None:
            ttl = VERSION_ERROR_TTL if self._cache.error else VERSION_SUCCESS_TTL
            if now - self._checked_at < ttl:
                return VersionInfo(**self._cache.to_dict())

        info = VersionInfo(current=self.current_version, checked_at=int(now))
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, follow_redirects=True
            ) as client:
                try:
                    await self._check_github(client, info)
                except _GitHubNotFound:
                    # 私有仓库 + 未配置 token：匿名 GitHub API 404 → 用公开的 GHCR 镜像标签
                    await self._check_ghcr_tags(client, info)
        except VersionCheckError as exc:
            info = VersionInfo(
                current=self.current_version, checked_at=int(now), error=str(exc)
            )
        except Exception as exc:  # noqa: BLE001 - 任何异常都转成中文错误，不让接口 500
            info = VersionInfo(
                current=self.current_version,
                checked_at=int(now),
                error="检查更新失败：" + _scrub_error(exc),
            )

        self._cache = VersionInfo(**info.to_dict())
        self._checked_at = now
        return info

    # ---------- GitHub Releases ----------
    async def _check_github(self, client: Any, info: VersionInfo) -> None:
        import httpx

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"wechatip/{self.current_version}",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.github_token:
            headers["Authorization"] = f"Bearer {self.github_token}"
        try:
            response = await client.get(self.update_url, headers=headers)
        except httpx.TimeoutException as exc:
            raise VersionCheckError("检查更新超时，请稍后重试") from exc
        except httpx.HTTPError as exc:
            raise VersionCheckError("无法连接 GitHub，请检查服务器网络") from exc

        if response.status_code == 401:
            raise VersionCheckError("GitHub Token 无效或无权限（HTTP 401）")
        if response.status_code == 404:
            if self.github_token:
                raise VersionCheckError(
                    "仓库尚未发布任何 Release 或 Token 无权限访问（HTTP 404）"
                )
            raise _GitHubNotFound()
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

    # ---------- GHCR 镜像标签回退 ----------
    async def _get_ghcr_token(self, client: Any, *, force: bool = False) -> str:
        import httpx

        now = self.now()
        if not force and self._ghcr_token and now < self._ghcr_token_expires_at:
            return self._ghcr_token
        self._ghcr_token = ""
        self._ghcr_token_expires_at = 0.0
        scope = f"repository:{self.ghcr_repository}:pull"
        try:
            response = await client.get(
                f"{self.ghcr_api_origin}/token",
                params={"service": "ghcr.io", "scope": scope},
            )
        except httpx.TimeoutException as exc:
            raise VersionCheckError("获取 GHCR 匿名令牌超时，请稍后重试") from exc
        except httpx.HTTPError as exc:
            raise VersionCheckError("无法连接 GHCR，请检查服务器网络") from exc
        if response.status_code != 200:
            raise VersionCheckError(f"GHCR 令牌接口返回 HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise VersionCheckError("GHCR 令牌接口返回了无法解析的内容") from exc
        if not isinstance(data, dict):
            raise VersionCheckError("GHCR 令牌接口返回了无法解析的内容")
        token = str(data.get("token") or data.get("access_token") or "").strip()
        if not token:
            raise VersionCheckError("GHCR 令牌接口未返回 token")
        expires_in = data.get("expires_in")
        ttl = (
            float(expires_in)
            if isinstance(expires_in, (int, float)) and expires_in > 0
            else GHCR_TOKEN_DEFAULT_TTL
        )
        # 提前刷新：留出最多 30 秒（短 TTL 时留 1/4）缓冲
        self._ghcr_token = token
        self._ghcr_token_expires_at = now + max(1.0, ttl - min(30.0, ttl / 4.0))
        return token

    async def _fetch_ghcr_tags(self, client: Any) -> list[str]:
        import httpx

        url = f"{self.ghcr_api_origin}/v2/{self.ghcr_repository}/tags/list"
        for attempt in range(2):
            token = await self._get_ghcr_token(client, force=(attempt > 0))
            try:
                response = await client.get(
                    url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/json",
                    },
                )
            except httpx.TimeoutException as exc:
                raise VersionCheckError("获取 GHCR 镜像标签超时，请稍后重试") from exc
            except httpx.HTTPError as exc:
                raise VersionCheckError("无法连接 GHCR，请检查服务器网络") from exc
            if response.status_code == 401 and attempt == 0:
                # 令牌失效/过期：清缓存后重取一次
                self._ghcr_token = ""
                self._ghcr_token_expires_at = 0.0
                continue
            if response.status_code == 404:
                raise VersionCheckError(
                    f"GHCR 镜像仓库 {self.ghcr_repository} 不存在或未公开（HTTP 404）"
                )
            if response.status_code != 200:
                raise VersionCheckError(
                    f"GHCR 镜像标签接口返回 HTTP {response.status_code}"
                )
            try:
                data = response.json()
            except ValueError as exc:
                raise VersionCheckError("GHCR 镜像标签接口返回了无法解析的内容") from exc
            if not isinstance(data, dict):
                raise VersionCheckError("GHCR 镜像标签接口返回了无法解析的内容")
            tags = data.get("tags")
            if tags is None:
                return []
            if not isinstance(tags, list):
                raise VersionCheckError("GHCR 镜像标签接口返回了无法解析的内容")
            return [str(tag) for tag in tags]
        raise VersionCheckError("GHCR 令牌失效，无法获取镜像标签（HTTP 401）")

    async def _check_ghcr_tags(self, client: Any, info: VersionInfo) -> None:
        tags = await self._fetch_ghcr_tags(client)
        latest = pick_latest_ghcr_version(tags)
        if not latest:
            raise VersionCheckError(
                "GHCR 镜像中没有形如 x.y.z 的版本标签（GitHub API 返回 404）"
            )
        info.latest = latest
        info.release_url = GHCR_RELEASES_URL
        info.published_at = ""
        info.release_notes = ""
        info.has_update = compare_versions(latest, self.current_version) > 0
