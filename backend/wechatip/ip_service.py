"""公网 IP 检测与可信 IP 合并逻辑。

本模块中的解析/合并函数是纯函数；IpDetector 通过可注入的 fetcher 访问网络，
便于在测试中完全离线验证。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field

# 合法 IPv4：四段十进制，每段 0-255，不允许前导零；前后不能紧邻数字或点，
# 以免从 "1.2.3.4.5" 或 "v1.2.3.4" 这样的串里误提取。
_IPV4_RE = re.compile(
    r"(?<![\d.])"
    r"(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
    r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
    r"(?![\d.])"
)

DEFAULT_IP_SOURCES: tuple[str, ...] = (
    "https://myip.ipip.net",
    "https://ddns.oray.com/checkip",
    "https://ip.3322.net",
    "https://4.ipw.cn",
    "https://api.ipify.org",
    "https://icanhazip.com",
)

# 单个查询源最多认可的 IP 数（多出口场景）。
MAX_IPS_PER_SOURCE = 8


def parse_ipv4s(text: str) -> list[str]:
    """按出现顺序提取文本中所有合法 IPv4，去重保序。"""
    if not text:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for match in _IPV4_RE.finditer(text):
        ip = match.group(0)
        if ip not in seen:
            seen.add(ip)
            result.append(ip)
    return result


def normalize_ips(ips: Iterable[str]) -> list[str]:
    """把任意字符串列表规范化为去重保序的合法 IPv4 列表。"""
    result: list[str] = []
    seen: set[str] = set()
    for item in ips:
        for ip in parse_ipv4s(str(item)):
            if ip not in seen:
                seen.add(ip)
                result.append(ip)
    return result


def join_trusted_ips(ips: Iterable[str], separator: str = ";") -> str:
    """把 IP 列表连接为写入企业微信文本框的字符串。"""
    return separator.join(ips)


def merge_trusted_ips(existing_text: str, new_ips: Iterable[str], limit: int) -> list[str]:
    """把新 IP 合并进已有可信 IP 列表。

    - 已有列表按原顺序解析去重，去掉无法识别的脏字符；
    - 新 IP 追加到末尾（已存在则不重复添加）；
    - 超过 ``limit`` 时从列表最前（最旧）开始淘汰，保留最新加入的 IP；
    - ``limit`` 必须为正数。
    """
    if limit <= 0:
        raise ValueError("trusted IP limit must be a positive integer")

    merged = parse_ipv4s(existing_text)
    for ip in normalize_ips(new_ips):
        if ip not in merged:
            merged.append(ip)
    if len(merged) > limit:
        merged = merged[-limit:]
    return merged


def ips_changed(last_synced: str | None, current: Iterable[str]) -> bool:
    """当前（规范化后的）IP 集合是否与上次成功同步的 IP 字符串不同。"""
    current_list = list(current)
    if not current_list:
        return False
    return ";".join(current_list) != (last_synced or "")


@dataclass(frozen=True)
class IpDetection:
    """一次公网 IP 检测的结果。"""

    ok: bool
    ips: list[str] = field(default_factory=list)
    source: str | None = None
    agreement: int = 0
    attempts: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ips_text(self) -> str:
        return ";".join(self.ips)


Fetcher = Callable[[str], Awaitable[str]]


async def _default_fetch(url: str) -> str:
    import httpx

    async with httpx.AsyncClient(
        timeout=8.0,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) WeChatIP/0.1"},
    ) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.text


class IpDetector:
    """并发查询多个公网 IP 源并做交叉验证。"""

    def __init__(
        self,
        sources: Iterable[str] = DEFAULT_IP_SOURCES,
        timeout: float = 6.0,
        fetcher: Fetcher | None = None,
    ) -> None:
        self.sources = [s for s in sources if s.strip()]
        self.timeout = timeout
        self._fetch: Fetcher = fetcher or _default_fetch

    async def _query(self, source: str) -> tuple[list[str] | None, str]:
        import asyncio

        try:
            text = await asyncio.wait_for(self._fetch(source), timeout=self.timeout)
        except Exception as exc:  # noqa: BLE001 - 任何网络/解析错误都视为该源失败
            detail = str(exc) or exc.__class__.__name__
            return None, detail[:120]
        ips = parse_ipv4s(text)[:MAX_IPS_PER_SOURCE]
        if not ips:
            return None, "响应中未找到 IPv4"
        return ips, ";".join(ips)

    async def detect(self) -> IpDetection:
        import asyncio

        if not self.sources:
            return IpDetection(ok=False, attempts=[])

        results = await asyncio.gather(*(self._query(s) for s in self.sources))
        attempts: list[tuple[str, str]] = []
        successful: list[tuple[int, str, list[str]]] = []  # (源顺序, url, ips)
        for index, (source, (ips, detail)) in enumerate(zip(self.sources, results)):
            attempts.append((source, detail))
            if ips is not None:
                successful.append((index, source, ips))

        if not successful:
            return IpDetection(ok=False, attempts=attempts)

        # 按 IP 集合分组投票
        groups: dict[tuple[str, ...], list[tuple[int, str, list[str]]]] = {}
        for item in successful:
            key = tuple(item[2])
            groups.setdefault(key, []).append(item)

        best_key, members = max(
            groups.items(),
            key=lambda kv: (len(kv[1]), -kv[1][0][0]),  # 票数优先；并列取最靠前的源
        )
        winner = min(members, key=lambda item: item[0])
        return IpDetection(
            ok=True,
            ips=list(best_key),
            source=winner[1],
            agreement=len(members),
            attempts=attempts,
        )
