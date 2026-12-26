"""应用地址/ID 规范化测试。"""

import pytest

from wechatip.app_ids import normalize_app_input


class TestNormalizeAppInput:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("1000002", "1000002"),
            ("  1000002  ", "1000002"),
            (
                "https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002",
                "1000002",
            ),
            ("https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002/", "1000002"),
            ("https://work.weixin.qq.com/wework_admin/frame?x=1#apps/modApiApp/1000002", "1000002"),
            ("https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002?from=nav", "1000002"),
            ("work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002", "1000002"),
            ("#apps/modApiApp/1000002", "1000002"),
            ("modApiApp/1000002", "1000002"),
            ("https://work.weixin.qq.com/wework_admin/frame#apps/1000002", "1000002"),
            ("1000002/", "1000002"),
            ("12345678901234567890", "12345678901234567890"),  # 20 位上限
        ],
    )
    def test_valid_inputs(self, raw, expected):
        assert normalize_app_input(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "   ",
            "abc",
            "123",  # 太短
            "123456789012345678901",  # 21 位太长
            "https://example.com/foo",
            "modApiApp/",
            "modApiApp/abc",
            "https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/12ab34",
            "1000002 1000003",
            None,
        ],
    )
    def test_invalid_inputs_raise(self, raw):
        with pytest.raises(ValueError):
            normalize_app_input(raw)

    def test_error_message_is_chinese_and_actionable(self):
        with pytest.raises(ValueError) as excinfo:
            normalize_app_input("https://example.com/foo")
        msg = str(excinfo.value)
        assert "应用ID" in msg or "应用地址" in msg
        assert "modApiApp" in msg
