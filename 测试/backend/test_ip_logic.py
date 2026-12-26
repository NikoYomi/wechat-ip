"""IP 解析与可信 IP 合并的纯逻辑测试。"""

import pytest

from wechatip.ip_service import (
    ips_changed,
    join_trusted_ips,
    merge_trusted_ips,
    normalize_ips,
    parse_ipv4s,
)


class TestParseIpv4s:
    def test_extracts_single_ip_from_text(self):
        assert parse_ipv4s("当前 IP：203.0.113.25（来源 ipip.net）") == ["203.0.113.25"]

    def test_extracts_multiple_ips_in_order_and_dedupes(self):
        text = "ip: 198.51.100.7; 203.0.113.9\n198.51.100.7"
        assert parse_ipv4s(text) == ["198.51.100.7", "203.0.113.9"]

    def test_rejects_out_of_range_octets(self):
        assert parse_ipv4s("256.1.1.1 1.1.1.256 203.0.113.300") == []

    def test_rejects_leading_zeros(self):
        assert parse_ipv4s("203.0.113.01 010.0.0.1") == []

    def test_rejects_version_string_and_five_groups(self):
        assert parse_ipv4s("v1.2.3 and 1.2.3.4.5") == []

    def test_accepts_zero_and_255_boundaries(self):
        assert parse_ipv4s("0.0.0.0 255.255.255.255") == ["0.0.0.0", "255.255.255.255"]

    def test_empty_or_non_ip_text(self):
        assert parse_ipv4s("") == []
        assert parse_ipv4s("no ip here") == []

    def test_mixed_separators_common_in_textarea(self):
        text = "198.51.100.1\n203.0.113.2; 192.0.2.3, 192.0.2.3	198.51.100.4"
        assert parse_ipv4s(text) == [
            "198.51.100.1",
            "203.0.113.2",
            "192.0.2.3",
            "198.51.100.4",
        ]


class TestNormalizeIps:
    def test_dedupes_and_filters_invalid(self):
        assert normalize_ips(["198.51.100.1", "bad", "198.51.100.1", "203.0.113.2"]) == [
            "198.51.100.1",
            "203.0.113.2",
        ]

    def test_parses_multi_ip_strings(self):
        assert normalize_ips(["198.51.100.1;203.0.113.2", " 192.0.2.3 "]) == [
            "198.51.100.1",
            "203.0.113.2",
            "192.0.2.3",
        ]


class TestJoinTrustedIps:
    def test_default_semicolon(self):
        assert join_trusted_ips(["198.51.100.1", "203.0.113.2"]) == "198.51.100.1;203.0.113.2"

    def test_custom_separator(self):
        assert join_trusted_ips(["198.51.100.1", "203.0.113.2"], "\n") == "198.51.100.1\n203.0.113.2"


class TestMergeTrustedIps:
    def test_appends_new_ip_preserving_existing(self):
        assert merge_trusted_ips("198.51.100.1;203.0.113.2", ["192.0.2.9"], 3) == [
            "198.51.100.1",
            "203.0.113.2",
            "192.0.2.9",
        ]

    def test_evicts_oldest_when_over_limit(self):
        existing = "198.51.100.1;203.0.113.2;192.0.2.3"
        assert merge_trusted_ips(existing, ["192.0.2.9"], 3) == [
            "203.0.113.2",
            "192.0.2.3",
            "192.0.2.9",
        ]

    def test_evicting_multiple_old_when_several_new_ips(self):
        existing = "198.51.100.1;203.0.113.2;192.0.2.3"
        result = merge_trusted_ips(existing, ["192.0.2.9", "192.0.2.10"], 3)
        assert result == ["192.0.2.3", "192.0.2.9", "192.0.2.10"]

    def test_existing_ip_unchanged(self):
        existing = "198.51.100.1;203.0.113.2"
        assert merge_trusted_ips(existing, ["203.0.113.2"], 3) == [
            "198.51.100.1",
            "203.0.113.2",
        ]

    def test_no_duplicate_when_new_ips_repeat(self):
        assert merge_trusted_ips("", ["192.0.2.9", "192.0.2.9"], 3) == ["192.0.2.9"]

    def test_empty_existing(self):
        assert merge_trusted_ips("", ["192.0.2.9"], 3) == ["192.0.2.9"]

    def test_existing_with_junk_text_is_sanitized(self):
        existing = "旧配置：\n192.0.2.3\n不是IP\n"
        assert merge_trusted_ips(existing, ["192.0.2.9"], 3) == ["192.0.2.3", "192.0.2.9"]

    def test_empty_new_ips_keeps_existing_within_limit(self):
        assert merge_trusted_ips("198.51.100.1\n203.0.113.2", [], 3) == [
            "198.51.100.1",
            "203.0.113.2",
        ]

    def test_invalid_new_ip_is_ignored(self):
        assert merge_trusted_ips("198.51.100.1", ["999.1.1.1", "not-an-ip"], 3) == [
            "198.51.100.1",
        ]

    def test_limit_one_keeps_only_newest(self):
        assert merge_trusted_ips("198.51.100.1", ["192.0.2.9"], 1) == ["192.0.2.9"]

    def test_existing_longer_than_limit_is_trimmed_from_front(self):
        existing = "198.51.100.1;203.0.113.2;192.0.2.3"
        assert merge_trusted_ips(existing, [], 2) == ["203.0.113.2", "192.0.2.3"]

    def test_non_positive_limit_raises(self):
        with pytest.raises(ValueError):
            merge_trusted_ips("", ["192.0.2.9"], 0)
        with pytest.raises(ValueError):
            merge_trusted_ips("", ["192.0.2.9"], -1)

    def test_new_ips_given_as_semicolon_string(self):
        assert merge_trusted_ips("", ["192.0.2.9;192.0.2.10"], 3) == [
            "192.0.2.9",
            "192.0.2.10",
        ]


class TestIpsChanged:
    def test_first_detection_counts_as_changed(self):
        assert ips_changed(None, ["192.0.2.9"]) is True
        assert ips_changed("", ["192.0.2.9"]) is True

    def test_same_ip_not_changed(self):
        assert ips_changed("192.0.2.9", ["192.0.2.9"]) is False

    def test_different_ip_changed(self):
        assert ips_changed("192.0.2.9", ["192.0.2.10"]) is True

    def test_multi_ip_order_matters(self):
        assert ips_changed("192.0.2.9;192.0.2.10", ["192.0.2.10", "192.0.2.9"]) is True
        assert ips_changed("192.0.2.9;192.0.2.10", ["192.0.2.9", "192.0.2.10"]) is False

    def test_empty_current_is_not_a_change(self):
        assert ips_changed("192.0.2.9", []) is False
        assert ips_changed(None, []) is False
