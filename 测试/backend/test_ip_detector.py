"""多源公网 IP 检测器测试（注入假 fetcher，不访问外网）。"""

import asyncio

from wechatip.ip_service import IpDetector, parse_ipv4s


def make_fetcher(responses):
    """responses: dict[url, str | Exception | list]；list 表示逐次调用返回。"""
    calls = []

    async def fetch(url: str) -> str:
        calls.append(url)
        value = responses[url]
        if isinstance(value, list):
            value = value.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


async def test_two_sources_agree_beats_outlier():
    fetcher = make_fetcher(
        {
            "https://a": "当前 IP：203.0.113.5 来自中国",
            "https://b": "203.0.113.5",
            "https://c": "198.51.100.9",
        }
    )
    detector = IpDetector(["https://a", "https://b", "https://c"], fetcher=fetcher)
    result = await detector.detect()
    assert result.ok is True
    assert result.ips == ["203.0.113.5"]
    assert result.source == "https://a"
    assert result.agreement == 2
    assert len(result.attempts) == 3


async def test_failing_source_is_skipped():
    fetcher = make_fetcher(
        {
            "https://a": ConnectionError("unreachable"),
            "https://b": "203.0.113.5",
        }
    )
    detector = IpDetector(["https://a", "https://b"], fetcher=fetcher)
    result = await detector.detect()
    assert result.ok is True
    assert result.ips == ["203.0.113.5"]
    assert result.source == "https://b"
    assert result.agreement == 1
    assert result.attempts[0][0] == "https://a"
    assert "unreachable" in result.attempts[0][1]


async def test_non_ip_response_is_ignored():
    fetcher = make_fetcher(
        {
            "https://a": "<html>blocked</html>",
            "https://b": "203.0.113.5",
        }
    )
    detector = IpDetector(["https://a", "https://b"], fetcher=fetcher)
    result = await detector.detect()
    assert result.ok is True
    assert result.source == "https://b"
    assert result.attempts[0][1] == "响应中未找到 IPv4"


async def test_multiple_ips_from_one_source_become_list():
    fetcher = make_fetcher({"https://a": "203.0.113.5;198.51.100.7;203.0.113.5"})
    detector = IpDetector(["https://a"], fetcher=fetcher)
    result = await detector.detect()
    assert result.ips == ["203.0.113.5", "198.51.100.7"]
    assert result.ips_text == "203.0.113.5;198.51.100.7"


async def test_agreement_requires_same_ip_set():
    fetcher = make_fetcher(
        {
            "https://a": "203.0.113.5;198.51.100.7",
            "https://b": "203.0.113.5",
        }
    )
    detector = IpDetector(["https://a", "https://b"], fetcher=fetcher)
    result = await detector.detect()
    # 两组各 1 票，按配置顺序取第一个
    assert result.ips == ["203.0.113.5", "198.51.100.7"]
    assert result.source == "https://a"
    assert result.agreement == 1


async def test_tie_goes_to_earlier_configured_source():
    fetcher = make_fetcher({"https://a": "203.0.113.5", "https://b": "198.51.100.9"})
    detector = IpDetector(["https://a", "https://b"], fetcher=fetcher)
    result = await detector.detect()
    assert result.ips == ["203.0.113.5"]
    assert result.source == "https://a"
    assert result.agreement == 1


async def test_majority_wins_even_if_not_first_source():
    fetcher = make_fetcher(
        {
            "https://a": "198.51.100.9",
            "https://b": "203.0.113.5",
            "https://c": "203.0.113.5",
        }
    )
    detector = IpDetector(["https://a", "https://b", "https://c"], fetcher=fetcher)
    result = await detector.detect()
    assert result.ips == ["203.0.113.5"]
    assert result.agreement == 2


async def test_all_sources_fail():
    fetcher = make_fetcher(
        {
            "https://a": ConnectionError("down"),
            "https://b": "garbage",
        }
    )
    detector = IpDetector(["https://a", "https://b"], fetcher=fetcher)
    result = await detector.detect()
    assert result.ok is False
    assert result.ips == []
    assert result.source is None
    assert result.agreement == 0
    assert len(result.attempts) == 2


async def test_empty_source_list_fails_without_calls():
    fetcher = make_fetcher({})
    detector = IpDetector([], fetcher=fetcher)
    result = await detector.detect()
    assert result.ok is False
    assert fetcher.calls == []


async def test_timeout_source_is_skipped_quickly():
    async def slow(url: str) -> str:
        if "slow" in url:
            await asyncio.sleep(5)
        return "203.0.113.5"

    detector = IpDetector(["https://slow", "https://fast"], timeout=0.05, fetcher=slow)
    result = await detector.detect()
    assert result.ok is True
    assert result.source == "https://fast"
    assert result.attempts[0][1].startswith("Timeout")


async def test_ipv6_only_response_is_ignored():
    fetcher = make_fetcher({"https://a": "2001:db8::1"})
    detector = IpDetector(["https://a"], fetcher=fetcher)
    result = await detector.detect()
    assert result.ok is False


def test_default_sources_include_legacy_ones():
    from wechatip.ip_service import DEFAULT_IP_SOURCES

    for url in (
        "https://myip.ipip.net",
        "https://ddns.oray.com/checkip",
        "https://ip.3322.net",
        "https://4.ipw.cn",
    ):
        assert url in DEFAULT_IP_SOURCES


def test_parse_ipv4s_from_realistic_source_bodies():
    assert parse_ipv4s("Current IP: 203.0.113.5\n") == ["203.0.113.5"]
    # ddns.oray.com/checkip 风格：纯文本 IP
    assert parse_ipv4s("203.0.113.5") == ["203.0.113.5"]
    # myip.ipip.net 风格
    assert parse_ipv4s("当前 IP：203.0.113.5  来自于：中国 浙江 杭州  电信") == ["203.0.113.5"]
