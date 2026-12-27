"""企业微信回调（/api/wecom/callback）测试：加解密、URL 验证、消息交互、配置与安全。"""

from __future__ import annotations

import asyncio
import base64
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from fakes import FakeAutomation, FakeDetector, FakeLogin
from mock_wecom_api import MockWecomApiServer, MockWecomApiState
from wechatip.callback import (
    REPLY_ACK,
    REPLY_FLOW_ENDED,
    REPLY_NO_CODE,
    REPLY_NOT_NEEDED,
    REPLY_WRONG,
    extract_captcha_code,
    mask_digits,
    sender_allowed,
)
from wechatip.config import Settings
from wechatip.db import Database
from wechatip.notify import NOTIFY_KV_KEY, load_notify_config
from wechatip.session import SessionStore
from wechatip.wecom_crypto import (
    ERR_ILLEGAL_AES_KEY,
    ERR_VALIDATE_CORPID,
    ERR_VALIDATE_SIGNATURE,
    WeComCrypto,
    WeComCryptoError,
    aes256_cbc_decrypt,
    aes256_cbc_encrypt,
    aes256_decrypt_block,
    aes256_encrypt_block,
    compute_signature,
    extract_encrypt,
    parse_message_xml,
    pkcs7_pad,
    pkcs7_unpad,
    validate_callback_aes_key,
    validate_callback_token,
)

CORPID = "wwtestcorp"
SECRET = "test-secret-abc123"
AGENT = 1000002
BASE = "https://wechatip.example.test"
CB_TOKEN = "CallbackToken123"
CB_AES = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/abcde"  # 43 位 Base64 字母表字符


def make_crypto(token: str = CB_TOKEN, aes_key: str = CB_AES, corpid: str = CORPID) -> WeComCrypto:
    return WeComCrypto(token, aes_key, corpid)


def text_plain_xml(
    content: str,
    *,
    from_user: str = "zhangsan",
    msg_id: str = "1000000000000000001",
    agent_id: str | int = AGENT,
    msg_type: str = "text",
    corpid: str = CORPID,
    to_user: str = CORPID,
) -> str:
    return (
        "<xml>"
        f"<ToUserName><![CDATA[{to_user}]]></ToUserName>"
        f"<FromUserName><![CDATA[{from_user}]]></FromUserName>"
        "<CreateTime>1700000000</CreateTime>"
        f"<MsgType><![CDATA[{msg_type}]]></MsgType>"
        f"<Content><![CDATA[{content}]]></Content>"
        f"<MsgId>{msg_id}</MsgId>"
        f"<AgentID>{agent_id}</AgentID>"
        "</xml>"
    )


def build_post(
    crypto: WeComCrypto,
    plaintext_xml: str,
    *,
    ts: str = "1700000000",
    nonce: str = "1372623149",
    outer_corpid: str | None = None,
    signature: str | None = None,
    receiveid: str | None = None,
) -> tuple[dict, str]:
    encrypt = crypto.encrypt(plaintext_xml, receiveid=receiveid)
    sig = signature if signature is not None else crypto.signature(ts, nonce, encrypt)
    outer = (
        "<xml>"
        f"<ToUserName><![CDATA[{outer_corpid or CORPID}]]></ToUserName>"
        f"<Encrypt><![CDATA[{encrypt}]]></Encrypt>"
        f"<AgentID><![CDATA[{AGENT}]]></AgentID>"
        "</xml>"
    )
    params = {"msg_signature": sig, "timestamp": ts, "nonce": nonce}
    return params, outer


def captcha_calls(login: FakeLogin) -> list[str]:
    return [call[1] for call in login.calls if isinstance(call, tuple) and call[0] == "captcha"]


@pytest.fixture
def mock_api():
    state = MockWecomApiState(corpid=CORPID, secret=SECRET, agent_id=AGENT)
    server = MockWecomApiServer(state).start()
    try:
        yield state, server.origin
    finally:
        server.close()


@asynccontextmanager
async def callback_env(tmp_path, mock_origin: str, *, login=None, **overrides):
    kwargs = dict(
        data_dir=tmp_path / "data",
        scheduler_enabled=False,
        wecom_api_origin=mock_origin,
        pbkdf2_iterations=1000,
        notify_corpid=CORPID,
        notify_agent_id=AGENT,
        notify_secret=SECRET,
        notify_touser="@all",
        notify_base_url=BASE,
        notify_callback_token=CB_TOKEN,
        notify_callback_aes_key=CB_AES,
    )
    kwargs.update(overrides)
    settings = Settings(**kwargs)
    db = Database(settings.db_path)
    session = SessionStore(settings.session_path)
    session.save(
        {"cookies": [{"name": "sid", "value": "fake", "domain": "127.0.0.1", "path": "/"}], "origins": []}
    )
    automation = FakeAutomation(session, db)
    fake_login = login or FakeLogin()
    from wechatip.main import create_app

    app = create_app(
        settings,
        detector=FakeDetector(),
        automation=automation,
        login_manager=fake_login,
        start_scheduler=False,
        notify_poll_interval=0.02,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as anon:
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                res = await client.post(
                    "/api/auth/login", json={"username": "admin", "password": "admin123456"}
                )
                assert res.status_code == 200, res.text
                yield SimpleNamespace(
                    app=app,
                    anon=anon,
                    client=client,
                    db=db,
                    login=fake_login,
                    callback=app.state.wecom_callback,
                    settings=settings,
                    notify=app.state.notify,
                )
    db.close()


def event_messages(db) -> list[str]:
    return [event["message"] for event in db.list_events(limit=200)]


# ============================ 加解密 / 签名 ============================


class TestAesAndCrypto:
    def test_sbox_known_entries_and_inverse(self):
        from wechatip import wecom_crypto as wc

        assert wc._SBOX[0x00] == 0x63
        assert wc._SBOX[0x01] == 0x7C
        assert wc._SBOX[0x53] == 0xED
        assert wc._SBOX[0xFF] == 0x16
        for i in range(256):
            assert wc._INV_SBOX[wc._SBOX[i]] == i

    def test_aes256_ecb_fips197_vector(self):
        # FIPS-197 Appendix C.3（AES-256）
        key = bytes(range(32))
        plaintext = bytes.fromhex("00112233445566778899aabbccddeeff")
        expected = bytes.fromhex("8ea2b7ca516745bfeafc49904b496089")
        from wechatip import wecom_crypto as wc

        round_keys = wc._expand_key(key)
        encrypted = aes256_encrypt_block(plaintext, round_keys)
        assert encrypted == expected
        assert aes256_decrypt_block(encrypted, round_keys) == plaintext

    def test_aes256_cbc_nist_sp800_38a_vector(self):
        # NIST SP 800-38A F.2.5 CBC-AES256.Encrypt
        key = bytes.fromhex(
            "603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4"
        )
        iv = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
        plaintext = bytes.fromhex(
            "6bc1bee22e409f96e93d7e117393172a"
            "ae2d8a571e03ac9c9eb76fac45af8e51"
            "30c81c46a35ce411e5fbc1191a0a52ef"
            "f69f2445df4f9b17ad2b417be66c3710"
        )
        expected = bytes.fromhex(
            "f58c4c04d6e5f1ba779eabfb5f7bfbd6"
            "9cfc4e967edb808d679f777bc6702c7d"
            "39f23369a9d9bacfa530e26304231461"
            "b2eb05e2c39be9fcda6c19078c6a9d1b"
        )
        ciphertext = aes256_cbc_encrypt(plaintext, key, iv)
        assert ciphertext == expected
        assert aes256_cbc_decrypt(ciphertext, key, iv) == plaintext

    def test_pkcs7_uses_32_byte_block(self):
        for length, pad_len in [(0, 32), (1, 31), (16, 16), (31, 1), (32, 32), (33, 31)]:
            data = b"a" * length
            padded = pkcs7_pad(data)
            assert len(padded) % 32 == 0
            assert len(padded) - length == pad_len
            assert padded[-1] == pad_len
            assert pkcs7_unpad(padded) == data

    def test_pkcs7_rejects_invalid_padding(self):
        with pytest.raises(WeComCryptoError):
            pkcs7_unpad(b"")
        with pytest.raises(WeComCryptoError):
            pkcs7_unpad(b"abc" + bytes([0]))
        bad = b"abc" + bytes([3]) * 2 + bytes([2])
        with pytest.raises(WeComCryptoError):
            pkcs7_unpad(bad)

    @pytest.mark.parametrize(
        "text",
        ["", "a", "123456", "hello 中文", "x" * 31, "x" * 32, "x" * 33, "y" * 100],
    )
    def test_wecom_roundtrip_various_lengths(self, text):
        crypto = make_crypto()
        encrypted = crypto.encrypt(text)
        assert encrypted != text
        assert crypto.decrypt(encrypted) == text

    def test_wecom_roundtrip_with_explicit_random(self):
        crypto = make_crypto()
        enc1 = crypto.encrypt("same", random16=b"\x01" * 16)
        enc2 = crypto.encrypt("same", random16=b"\x01" * 16)
        assert enc1 == enc2  # 固定随机前缀与 IV 时结果确定
        assert crypto.decrypt(enc1) == "same"

    def test_wrong_receiveid_rejected(self):
        crypto = make_crypto()
        cipher = crypto.encrypt("hello", receiveid="wwothercorp")
        with pytest.raises(WeComCryptoError) as exc_info:
            crypto.decrypt(cipher)
        assert exc_info.value.code == ERR_VALIDATE_CORPID
        assert "ReceiveID" not in str(exc_info.value) or "不匹配" in str(exc_info.value)

    def test_tampered_ciphertext_or_bad_base64_rejected(self):
        crypto = make_crypto()
        cipher = crypto.encrypt("hello world")
        raw = bytearray(base64.b64decode(cipher))
        raw[-1] ^= 0xFF
        with pytest.raises(WeComCryptoError):
            crypto.decrypt(base64.b64encode(bytes(raw)).decode("ascii"))
        with pytest.raises(WeComCryptoError):
            crypto.decrypt("not base64 !!!")
        with pytest.raises(WeComCryptoError):
            crypto.decrypt(base64.b64encode(b"short").decode("ascii"))

    def test_invalid_aes_key_or_token_rejected(self):
        with pytest.raises(WeComCryptoError) as exc_info:
            WeComCrypto(CB_TOKEN, "short", CORPID)
        assert exc_info.value.code == ERR_ILLEGAL_AES_KEY
        with pytest.raises(WeComCryptoError):
            WeComCrypto("", CB_AES, CORPID)
        with pytest.raises(WeComCryptoError):
            WeComCrypto(CB_TOKEN, CB_AES, "")

    def test_validate_helpers(self):
        assert validate_callback_token("QDG6eK")
        assert validate_callback_token("A" * 64)
        assert validate_callback_token("a1B2c3D4")
        assert not validate_callback_token("")
        assert not validate_callback_token("bad token")
        assert not validate_callback_token("abc_def")
        assert not validate_callback_token("x" * 65)
        assert validate_callback_aes_key(CB_AES)
        assert not validate_callback_aes_key("")
        assert not validate_callback_aes_key(CB_AES[:-1])
        assert not validate_callback_aes_key(CB_AES + "A")
        assert not validate_callback_aes_key("!" + CB_AES[1:])
        assert not validate_callback_aes_key("A" * 43 + "=")

    def test_signature_matches_sha1_of_sorted_parts(self):
        import hashlib

        token, ts, nonce, encrypt = "QDG6eK", "1409659589", "263014780", "abc+/="
        expected = hashlib.sha1(
            "".join(sorted([token, ts, nonce, encrypt])).encode("utf-8")
        ).hexdigest()
        assert compute_signature(token, ts, nonce, encrypt) == expected
        assert make_crypto(token=token).verify_signature(expected, ts, nonce, encrypt)
        assert not make_crypto(token=token).verify_signature("0" * 40, ts, nonce, encrypt)
        assert not make_crypto(token=token).verify_signature("", ts, nonce, encrypt)

    def test_official_get_verify_sample(self):
        # 企业微信官方示例：GET 验证 URL
        crypto = WeComCrypto(
            "QDG6eK",
            "jWmYm7qr5nMoAUwZRjGtBxmz3KA1tkAj3ykkR6q2B2C",
            "wx5823bf96d3bd56c7",
        )
        plain = crypto.verify_url(
            "5c45ff5e21c57e6ad56bac8758b79b1d9ac89fd3",
            "1409659589",
            "263014780",
            "P9nAzCzyDtyTWESHep1vC5X9xho/qYX3Zpb4yKa9SKld1DsH3Iyt3tP3zNdtp+4RPcs8TgAE7OaBO+FZXvnaqQ==",
        )
        assert plain == "1616140317555161061"

    def test_official_post_sample(self):
        # 企业微信官方示例：POST 加密消息
        crypto = WeComCrypto(
            "QDG6eK",
            "jWmYm7qr5nMoAUwZRjGtBxmz3KA1tkAj3ykkR6q2B2C",
            "wx5823bf96d3bd56c7",
        )
        encrypt = (
            "RypEvHKD8QQKFhvQ6QleEB4J58tiPdvo+rtK1I9qca6aM/wvqnLSV5zEPeusUiX5L5X/0lWfrf0QADHHhGd3Q"
            "czcdCUpj911L3vg3W/sYYvuJTs3TUUkSUXxaccAS0qhxchrRYt66wiSpGLYL42aM6A8dTT+6k4aSknmPj48"
            "kzJs8qLjvd4Xgpue06DOdnLxAUHzM6+kDZ+HMZfJYuR+LtwGc2hgf5gsijff0ekUNXZiqATP7PF5mZxZ3Izou"
            "n1s4zG4LUMnvw2r+KqCKIw+3IQH03v+BCA9nMELNqbSf6tiWSrXJB3LAVGUcallcrw8V2t9EL4EhzJWrQUax"
            "5wLVMNS0+rUPA3k22Ncx4XXZS9o0MBH27Bo6BpNelZpS+/uh9KsNlY6bHCmJU9p8g7m3fVKn28H3KDYA5Pl/"
            "T8Z1ptDAVe0lXdQ2YoyyH2uyPIGHBZZIs2pDBS8R07+qN+E7Q=="
        )
        body = (
            "<xml>"
            "<ToUserName><![CDATA[wx5823bf96d3bd56c7]]></ToUserName>"
            f"<Encrypt><![CDATA[{encrypt}]]></Encrypt>"
            "<AgentID><![CDATA[]]></AgentID>"
            "</xml>"
        )
        plain = crypto.decrypt_message(
            "477715d11cdb4164915debcba66cb864d751f3e6", "1409659813", "1372623149", body
        )
        message = parse_message_xml(plain)
        assert message["ToUserName"] == "wx5823bf96d3bd56c7"
        assert message["FromUserName"] == "mycreate"
        assert message["MsgType"] == "text"
        assert message["Content"] == "hello"
        assert message["MsgId"] == "4561255354251345929"
        assert message["AgentID"] == "218"

    def test_decrypt_message_signature_mismatch(self):
        crypto = make_crypto()
        params, body = build_post(crypto, text_plain_xml("hi"), signature="0" * 40)
        with pytest.raises(WeComCryptoError) as exc_info:
            crypto.decrypt_message(
                params["msg_signature"], params["timestamp"], params["nonce"], body
            )
        assert exc_info.value.code == ERR_VALIDATE_SIGNATURE

    def test_xml_parsing_rejects_doctype_and_entity(self):
        xxe = (
            '<?xml version="1.0"?>'
            '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            "<xml><Encrypt>&xxe;</Encrypt></xml>"
        )
        with pytest.raises(WeComCryptoError):
            extract_encrypt(xxe)
        with pytest.raises(WeComCryptoError):
            parse_message_xml(xxe)
        with pytest.raises(WeComCryptoError):
            extract_encrypt("<xml><ToUserName>a</ToUserName></xml>")
        with pytest.raises(WeComCryptoError):
            parse_message_xml("<xml><unclosed>")

    def test_parse_message_xml_fields_and_cdata(self):
        xml = text_plain_xml("验证码 123456?", from_user="lisi", msg_id="42", agent_id="7")
        message = parse_message_xml(xml)
        assert message["FromUserName"] == "lisi"
        assert message["Content"] == "验证码 123456?"
        assert message["MsgId"] == "42"
        assert message["AgentID"] == "7"

    @pytest.mark.parametrize(
        ("content", "expected"),
        [
            ("123456", "123456"),
            ("123456?", "123456"),
            ("123456？", "123456"),
            (" 123456 \n", "123456"),
            ("验证码是654321，请查收", "654321"),
            ("1234", "1234"),
            ("12345678", "12345678"),
            ("1234 567890", "567890"),  # 多个数字优先 6 位
            ("123456 7890", "123456"),
            ("1234567 890123", "890123"),
            ("510010?", "510010"),
            ("510010？谢谢", "510010"),
            ("123", None),
            ("123456789", None),  # 9 位不是有效验证码
            ("abc1234def123456", "123456"),
            ("没有数字", None),
            ("", None),
            ("123 456", None),
        ],
    )
    def test_extract_captcha_code(self, content, expected):
        assert extract_captcha_code(content) == expected

    def test_sender_allowed(self):
        assert sender_allowed("@all", "anyone")
        assert sender_allowed("alice|bob", "bob")
        assert sender_allowed("alice|bob", "Alice")  # 大小写不敏感
        assert not sender_allowed("alice|bob", "mallory")
        assert not sender_allowed("alice", "")
        assert not sender_allowed("", "alice")
        assert not sender_allowed("alice|@all", "")

    def test_mask_digits_hides_captcha(self):
        assert "123456" not in mask_digits("验证码 123456 错误")
        assert "******" in mask_digits("验证码 123456 错误")
        assert mask_digits("errcode 60020") == "errcode ******"  # 4–8 位数字都会被遮挡
        assert mask_digits("no digits") == "no digits"


# ============================ GET URL 验证 ============================


class TestCallbackVerify:
    pytestmark = pytest.mark.asyncio

    async def test_get_verify_success_is_public_and_returns_plaintext(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            echostr = crypto.encrypt("1616140317555161061")
            ts, nonce = "1700000000", "n1"
            res = await env.anon.get(
                "/api/wecom/callback",
                params={
                    "msg_signature": crypto.signature(ts, nonce, echostr),
                    "timestamp": ts,
                    "nonce": nonce,
                    "echostr": echostr,
                },
            )
            assert res.status_code == 200
            assert res.text == "1616140317555161061"
            assert res.headers["content-type"].startswith("text/plain")
            messages = event_messages(env.db)
            assert any("回调 URL 验证成功" in m for m in messages)
            assert all(CB_TOKEN not in m and CB_AES not in m for m in messages)

    async def test_get_verify_bad_signature_403(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            echostr = crypto.encrypt("hello-echo")
            res = await env.anon.get(
                "/api/wecom/callback",
                params={
                    "msg_signature": "0" * 40,
                    "timestamp": "1700000000",
                    "nonce": "n1",
                    "echostr": echostr,
                },
            )
            assert res.status_code == 403
            assert "hello-echo" not in res.text
            assert CB_TOKEN not in res.text and CB_AES not in res.text
            messages = event_messages(env.db)
            assert any("签名校验失败" in m for m in messages)
            assert all(CB_TOKEN not in m and CB_AES not in m for m in messages)

    async def test_get_verify_wrong_receiveid_403(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            echostr = crypto.encrypt("hello-echo", receiveid="wwothercorp")
            ts, nonce = "1700000000", "n1"
            res = await env.anon.get(
                "/api/wecom/callback",
                params={
                    "msg_signature": crypto.signature(ts, nonce, echostr),
                    "timestamp": ts,
                    "nonce": nonce,
                    "echostr": echostr,
                },
            )
            assert res.status_code == 403
            assert "hello-echo" not in res.text
            messages = event_messages(env.db)
            assert any("ReceiveID 不匹配" in m for m in messages)

    async def test_get_verify_wrong_aes_key_decrypt_failure_403(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            other = make_crypto(aes_key="B" * 42 + "C")
            echostr = other.encrypt("hello-echo")
            ts, nonce = "1700000000", "n1"
            res = await env.anon.get(
                "/api/wecom/callback",
                params={
                    "msg_signature": make_crypto().signature(ts, nonce, echostr),
                    "timestamp": ts,
                    "nonce": nonce,
                    "echostr": echostr,
                },
            )
            assert res.status_code == 403
            assert "hello-echo" not in res.text
            messages = event_messages(env.db)
            assert any("解密失败" in m for m in messages)

    async def test_get_verify_not_configured_403(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(
            tmp_path, origin, notify_callback_token="", notify_callback_aes_key=""
        ) as env:
            crypto = make_crypto()
            echostr = crypto.encrypt("hello-echo")
            ts, nonce = "1700000000", "n1"
            res = await env.anon.get(
                "/api/wecom/callback",
                params={
                    "msg_signature": crypto.signature(ts, nonce, echostr),
                    "timestamp": ts,
                    "nonce": nonce,
                    "echostr": echostr,
                },
            )
            assert res.status_code == 403
            messages = event_messages(env.db)
            assert any("未配置回调" in m for m in messages)

    async def test_get_verify_missing_params_400(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            res = await env.anon.get("/api/wecom/callback")
            assert res.status_code == 400
            res = await env.anon.get(
                "/api/wecom/callback", params={"msg_signature": "x", "timestamp": "1"}
            )
            assert res.status_code == 400

    async def test_callback_exempt_from_auth_but_other_apis_still_401(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            for path in ("/api/status", "/api/settings", "/api/apps", "/api/events", "/api/version"):
                res = await env.anon.get(path)
                assert res.status_code == 401, path
            # 回调接口未登录时不会被 401 拦下：无参数是 400，带有效签名是 200
            res = await env.anon.post("/api/wecom/callback")
            assert res.status_code == 400
            crypto = make_crypto()
            echostr = crypto.encrypt("echo-ok")
            ts, nonce = "1700000000", "n1"
            res = await env.anon.get(
                "/api/wecom/callback",
                params={
                    "msg_signature": crypto.signature(ts, nonce, echostr),
                    "timestamp": ts,
                    "nonce": nonce,
                    "echostr": echostr,
                },
            )
            assert res.status_code == 200 and res.text == "echo-ok"


# ============================ POST 消息交互 ============================


class TestCallbackMessages:
    pytestmark = pytest.mark.asyncio

    async def test_text_captcha_submits_and_sends_ack(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            env.login.set_need_captcha()
            crypto = make_crypto()
            params, body = build_post(
                crypto,
                text_plain_xml("510010?", from_user="zhangsan", msg_id="111"),
            )
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200
            await env.callback.wait_idle()

            assert captcha_calls(env.login) == ["510010"]
            assert env.login.to_public()["state"] == "success"
            assert state.texts() == [REPLY_ACK]
            sent = state.messages[0]
            assert sent["touser"] == "zhangsan"
            assert sent["msgtype"] == "text"
            assert sent["agentid"] == AGENT
            messages = event_messages(env.db)
            assert any("登录成功" in m for m in messages)
            # 验证码/Token/AESKey 不出现在事件里
            all_events = " | ".join(messages)
            assert "510010" not in all_events
            assert CB_TOKEN not in all_events and CB_AES not in all_events

    @pytest.mark.parametrize(
        ("content", "expected"),
        [
            ("123456", "123456"),
            ("123456?", "123456"),
            ("123456？", "123456"),
            ("验证码 654321 谢谢", "654321"),
            ("12 3456 78", "3456"),
        ],
    )
    async def test_supported_captcha_formats(self, tmp_path, mock_api, content, expected):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(
                crypto, text_plain_xml(content, msg_id="9001")
            )
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == [expected]

    async def test_prefers_six_digit_captcha(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(crypto, text_plain_xml("1234 567890", msg_id="9002"))
            await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == ["567890"]

    async def test_wrong_captcha_replies_failure_and_keeps_waiting(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(crypto, text_plain_xml("000000", msg_id="222"))
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200
            await env.callback.wait_idle()

            assert captcha_calls(env.login) == ["000000"]
            assert env.login.to_public()["state"] == "need_captcha"
            assert state.texts() == [REPLY_ACK, REPLY_WRONG]
            assert "不正确" in state.texts()[-1]
            messages = event_messages(env.db)
            assert any("未通过" in m for m in messages)
            assert all("000000" not in m for m in messages)

    async def test_retry_after_wrong_captcha_can_succeed(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(crypto, text_plain_xml("000000", msg_id="301"))
            await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            # 新消息（新 MsgId）里的正确验证码可以再次提交
            params, body = build_post(crypto, text_plain_xml("654321", msg_id="302"))
            await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == ["000000", "654321"]
            assert env.login.to_public()["state"] == "success"
            assert state.texts() == [REPLY_ACK, REPLY_WRONG, REPLY_ACK]

    async def test_no_digits_replies_hint_without_submit(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(crypto, text_plain_xml("你好，我扫完码了", msg_id="401"))
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == []
            assert state.texts() == [REPLY_NO_CODE]
            assert env.login.to_public()["state"] == "need_captcha"

    async def test_not_waiting_for_captcha_replies_hint_without_state_change(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            assert env.login.to_public()["state"] == "idle"
            params, body = build_post(crypto, text_plain_xml("123456", msg_id="501"))
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == []
            assert env.login.to_public()["state"] == "idle"
            assert state.texts() == [REPLY_NOT_NEEDED]

            # 二维码等待中（qr_pending）也不应改变状态
            await env.login.start()
            assert env.login.to_public()["state"] == "qr_pending"
            params, body = build_post(crypto, text_plain_xml("123456", msg_id="502"))
            await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            assert env.login.to_public()["state"] == "qr_pending"
            assert state.texts() == [REPLY_NOT_NEEDED, REPLY_NOT_NEEDED]

    async def test_unauthorized_sender_ignored(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin, notify_touser="alice|bob") as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(
                crypto, text_plain_xml("123456", from_user="mallory", msg_id="601")
            )
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == []
            assert state.messages == []
            assert env.login.to_public()["state"] == "need_captcha"
            assert any("未授权" in m for m in event_messages(env.db))

            # 列表里的接收人可以正常提交
            params, body = build_post(
                crypto, text_plain_xml("123456", from_user="bob", msg_id="602")
            )
            await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == ["123456"]
            assert state.texts() == [REPLY_ACK]
            assert state.messages[0]["touser"] == "bob"

    async def test_at_all_allows_any_sender(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin, notify_touser="@all") as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(
                crypto, text_plain_xml("654321", from_user="anyone123", msg_id="610")
            )
            await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == ["654321"]
            assert state.messages[0]["touser"] == "anyone123"

    async def test_agent_id_mismatch_ignored(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(
                crypto,
                text_plain_xml("123456", msg_id="701", agent_id="999999"),
            )
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == []
            assert state.messages == []
            assert env.login.to_public()["state"] == "need_captcha"
            assert any("AgentID" in m or "AgentId" in m for m in event_messages(env.db))

            # 匹配的 AgentID 正常处理
            params, body = build_post(
                crypto, text_plain_xml("123456", msg_id="702", agent_id=str(AGENT))
            )
            await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == ["123456"]

    async def test_missing_agent_id_in_message_is_allowed(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(
                crypto, text_plain_xml("123456", msg_id="710", agent_id="")
            )
            await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == ["123456"]

    async def test_msg_id_dedupe(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(crypto, text_plain_xml("123456", msg_id="801"))
            res1 = await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            assert res1.status_code == 200
            assert captcha_calls(env.login) == ["123456"]
            assert state.texts() == [REPLY_ACK]

            # 模拟企业微信重试：同一 MsgId 再次到达（即使状态机被重置回 need_captcha）
            env.login.set_need_captcha()
            res2 = await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            assert res2.status_code == 200
            assert captcha_calls(env.login) == ["123456"]
            assert state.texts() == [REPLY_ACK]

            # 不同 MsgId 正常处理
            params, body = build_post(crypto, text_plain_xml("654321", msg_id="802"))
            await env.anon.post("/api/wecom/callback", params=params, content=body)
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == ["123456", "654321"]

    async def test_non_text_messages_ignored(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            for msg_id, msg_type in [("901", "event"), ("902", "image"), ("903", "voice")]:
                params, body = build_post(
                    crypto,
                    text_plain_xml("", msg_id=msg_id, msg_type=msg_type),
                )
                res = await env.anon.post("/api/wecom/callback", params=params, content=body)
                assert res.status_code == 200
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == []
            assert state.messages == []
            assert env.login.to_public()["state"] == "need_captcha"

    async def test_post_bad_signature_403_no_processing(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(
                crypto, text_plain_xml("123456", msg_id="1001"), signature="f" * 40
            )
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 403
            assert "123456" not in res.text
            await env.callback.wait_idle()
            assert captcha_calls(env.login) == []
            assert state.messages == []
            messages = event_messages(env.db)
            assert any("签名校验失败" in m for m in messages)
            assert all(CB_TOKEN not in m and CB_AES not in m for m in messages)

    async def test_post_signature_from_other_token_403(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            other = make_crypto(token="OtherToken456")
            params, body = build_post(other, text_plain_xml("123456", msg_id="1002"))
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 403

    async def test_post_receiveid_mismatch_403(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            params, body = build_post(
                crypto,
                text_plain_xml("123456", msg_id="1003", to_user="wwothercorp"),
                receiveid="wwothercorp",
            )
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 403
            assert any("ReceiveID 不匹配" in m for m in event_messages(env.db))

    async def test_post_malformed_xml_400(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            res = await env.anon.post(
                "/api/wecom/callback",
                params={"msg_signature": "x", "timestamp": "1", "nonce": "n"},
                content="<xml><Encrypt>",
            )
            assert res.status_code == 400
            res = await env.anon.post(
                "/api/wecom/callback",
                params={"msg_signature": "x", "timestamp": "1", "nonce": "n"},
                content="<xml><ToUserName>a</ToUserName></xml>",
            )
            assert res.status_code == 400
            # DOCTYPE / XXE 直接被拒绝
            xxe = (
                '<?xml version="1.0"?>'
                '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
                "<xml><Encrypt>&xxe;</Encrypt></xml>"
            )
            res = await env.anon.post(
                "/api/wecom/callback",
                params={"msg_signature": "x", "timestamp": "1", "nonce": "n"},
                content=xxe,
            )
            assert res.status_code == 400
            assert any("DTD" in m for m in event_messages(env.db))

    async def test_post_missing_query_params_400(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            res = await env.anon.post("/api/wecom/callback", content="<xml/>")
            assert res.status_code == 400

    async def test_post_not_configured_403(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(
            tmp_path, origin, notify_callback_token="", notify_callback_aes_key=""
        ) as env:
            crypto = make_crypto()
            params, body = build_post(crypto, text_plain_xml("123456", msg_id="1101"))
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 403
            assert any("未配置回调" in m for m in event_messages(env.db))

    async def test_reply_send_failure_still_returns_200(self, tmp_path, mock_api):
        state, origin = mock_api
        state.send_error = (60020, "not allow to access from your ip")
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            env.login.set_need_captcha()
            params, body = build_post(crypto, text_plain_xml("123456", msg_id="1201"))
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            assert res.status_code == 200
            await env.callback.wait_idle()
            # 回复发送失败不影响验证码提交
            assert captcha_calls(env.login) == ["123456"]
            assert env.login.to_public()["state"] == "success"
            assert state.texts() == []
            messages = event_messages(env.db)
            assert any("回复消息发送失败" in m for m in messages)
            assert all(SECRET not in m for m in messages)

    async def test_callback_answers_fast_when_submit_is_slow(self, tmp_path, mock_api):
        state, origin = mock_api

        class SlowLogin(FakeLogin):
            async def submit_captcha(self, code: str) -> dict:
                await asyncio.sleep(1.2)
                return await super().submit_captcha(code)

        slow_login = SlowLogin()
        slow_login.set_need_captcha()
        async with callback_env(tmp_path, origin, login=slow_login) as env:
            crypto = make_crypto()
            params, body = build_post(crypto, text_plain_xml("123456", msg_id="1301"))
            started = time.perf_counter()
            res = await env.anon.post("/api/wecom/callback", params=params, content=body)
            elapsed = time.perf_counter() - started
            assert res.status_code == 200
            assert elapsed < 0.5, f"回调响应应远快于验证码提交耗时，实际 {elapsed:.2f}s"
            # 后台任务最终完成并发送了 ack
            await env.callback.wait_idle()
            assert captcha_calls(slow_login) == ["123456"]
            assert slow_login.to_public()["state"] == "success"
            assert state.texts() == [REPLY_ACK]

    async def test_verify_is_fast_and_events_never_leak_secrets(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            crypto = make_crypto()
            # 多次错误请求（签名错误 / Token 错误 / 密文错误）
            for i in range(4):
                echostr = crypto.encrypt(f"echo-{i}")
                await env.anon.get(
                    "/api/wecom/callback",
                    params={
                        "msg_signature": "0" * 40,
                        "timestamp": str(1700000000 + i),
                        "nonce": f"n{i}",
                        "echostr": echostr,
                    },
                )
            raw = event_messages(env.db)
            assert raw  # 失败事件被记录（且同类事件节流）
            joined = "\n".join(raw)
            assert CB_TOKEN not in joined
            assert CB_AES not in joined
            assert "echo-" not in joined


# ============================ 配置 / 环境变量 / 设置接口 ============================


class TestCallbackSettings:
    pytestmark = pytest.mark.asyncio

    async def test_settings_callback_write_only_and_never_echoed(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(
            tmp_path, origin, notify_callback_token="", notify_callback_aes_key=""
        ) as env:
            res = await env.client.patch(
                "/api/settings",
                json={
                    "notify": {
                        "enabled": True,
                        "corpid": CORPID,
                        "agent_id": AGENT,
                        "secret": SECRET,
                        "touser": "@all",
                        "base_url": BASE,
                        "callback_token": CB_TOKEN,
                        "callback_aes_key": CB_AES,
                    }
                },
            )
            assert res.status_code == 200, res.text
            assert CB_TOKEN not in res.text
            assert CB_AES not in res.text
            notify = res.json()["notify"]
            assert notify["has_callback_token"] is True
            assert notify["has_callback_aes_key"] is True
            assert notify["callback_configured"] is True
            assert "callback_token" not in notify
            assert "callback_aes_key" not in notify

            for path in ("/api/status", "/api/settings", "/api/events", "/api/apps"):
                body = (await env.client.get(path)).text
                assert CB_TOKEN not in body, f"{path} 泄漏回调 Token"
                assert CB_AES not in body, f"{path} 泄漏 EncodingAESKey"
            stored = env.db.get_kv(NOTIFY_KV_KEY)
            assert stored["callback_token"] == CB_TOKEN
            assert stored["callback_aes_key"] == CB_AES

            # 留空保持不变
            res = await env.client.patch(
                "/api/settings",
                json={"notify": {"callback_token": "", "callback_aes_key": ""}},
            )
            assert res.status_code == 200
            assert res.json()["notify"]["callback_configured"] is True
            cfg = env.notify.config()
            assert cfg.callback_token == CB_TOKEN and cfg.callback_aes_key == CB_AES

    async def test_settings_callback_validation_errors(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(
            tmp_path, origin, notify_callback_token="", notify_callback_aes_key=""
        ) as env:
            base_notify = {
                "enabled": True,
                "corpid": CORPID,
                "agent_id": AGENT,
                "secret": SECRET,
                "touser": "@all",
                "base_url": BASE,
            }
            # 回调 Token 格式错误
            res = await env.client.patch(
                "/api/settings",
                json={"notify": {**base_notify, "callback_token": "bad token!", "callback_aes_key": CB_AES}},
            )
            assert res.status_code == 400
            assert "回调 Token" in res.json()["detail"]
            res = await env.client.patch(
                "/api/settings",
                json={"notify": {"callback_token": "abc_def", "callback_aes_key": CB_AES}},
            )
            assert res.status_code == 400 and "回调 Token" in res.json()["detail"]
            # EncodingAESKey 长度/字符错误
            for bad_key in ("short", "A" * 42, "A" * 44, "!" + CB_AES[1:], CB_AES[:-1] + "="):
                res = await env.client.patch(
                    "/api/settings",
                    json={"notify": {"callback_token": CB_TOKEN, "callback_aes_key": bad_key}},
                )
                assert res.status_code == 400, bad_key
                assert "EncodingAESKey" in res.json()["detail"]
            # 只填一个：要求同时填写
            res = await env.client.patch(
                "/api/settings",
                json={"notify": {"callback_token": CB_TOKEN}},
            )
            assert res.status_code == 400
            assert "同时填写" in res.json()["detail"]
            res = await env.client.patch(
                "/api/settings",
                json={"notify": {"callback_aes_key": CB_AES}},
            )
            assert res.status_code == 400
            assert "同时填写" in res.json()["detail"]

            # 校验失败不应保存任何回调配置
            cfg = env.notify.config()
            assert cfg.callback_token == "" and cfg.callback_aes_key == ""
            assert env.notify.public_settings()["callback_configured"] is False
            # 错误响应与事件里没有明文 Token/AESKey
            res = await env.client.get("/api/events")
            assert CB_TOKEN not in res.text and CB_AES not in res.text

    async def test_env_defaults_and_ui_override(self, tmp_path, mock_api):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            pub = env.notify.public_settings()
            assert pub["callback_configured"] is True
            assert pub["has_callback_token"] is True and pub["has_callback_aes_key"] is True
            crypto = make_crypto()
            echostr = crypto.encrypt("from-env")
            ts, nonce = "1700000000", "n1"
            res = await env.anon.get(
                "/api/wecom/callback",
                params={
                    "msg_signature": crypto.signature(ts, nonce, echostr),
                    "timestamp": ts,
                    "nonce": nonce,
                    "echostr": echostr,
                },
            )
            assert res.status_code == 200 and res.text == "from-env"

            # UI 覆盖 Token / AESKey 后旧值立即失效
            new_token = "UiToken789"
            new_aes = "Z" * 39 + "+/ab"
            res = await env.client.patch(
                "/api/settings",
                json={
                    "notify": {
                        "callback_token": new_token,
                        "callback_aes_key": new_aes,
                    }
                },
            )
            assert res.status_code == 200, res.text
            assert new_token not in res.text and new_aes not in res.text
            assert res.json()["notify"]["callback_configured"] is True

            res = await env.anon.get(
                "/api/wecom/callback",
                params={
                    "msg_signature": crypto.signature(ts, nonce, echostr),
                    "timestamp": ts,
                    "nonce": nonce,
                    "echostr": echostr,
                },
            )
            assert res.status_code == 403
            new_crypto = make_crypto(token=new_token, aes_key=new_aes)
            echostr2 = new_crypto.encrypt("from-ui")
            res = await env.anon.get(
                "/api/wecom/callback",
                params={
                    "msg_signature": new_crypto.signature(ts, nonce, echostr2),
                    "timestamp": ts,
                    "nonce": nonce,
                    "echostr": echostr2,
                },
            )
            assert res.status_code == 200 and res.text == "from-ui"

    async def test_env_invalid_values_rejected_by_settings(self, tmp_path):
        base_env = {
            "WECHATIP_DATA_DIR": str(tmp_path / "data"),
            "WECHATIP_NOTIFY_CALLBACK_TOKEN": "goodtoken",
            "WECHATIP_NOTIFY_CALLBACK_AES_KEY": CB_AES,
        }
        settings = Settings.from_env(base_env)
        assert settings.notify_callback_token == "goodtoken"
        assert settings.notify_callback_aes_key == CB_AES

        with pytest.raises(ValueError) as exc_info:
            Settings.from_env({**base_env, "WECHATIP_NOTIFY_CALLBACK_TOKEN": "bad token!"})
        assert "WECHATIP_NOTIFY_CALLBACK_TOKEN" in str(exc_info.value)
        with pytest.raises(ValueError) as exc_info:
            Settings.from_env({**base_env, "WECHATIP_NOTIFY_CALLBACK_AES_KEY": "short"})
        assert "WECHATIP_NOTIFY_CALLBACK_AES_KEY" in str(exc_info.value)
        # 允许为空（未配置回调）
        empty = Settings.from_env({"WECHATIP_DATA_DIR": str(tmp_path / "data2")})
        assert empty.notify_callback_token == "" and empty.notify_callback_aes_key == ""

    async def test_stored_empty_base_url_falls_back_to_env(self, tmp_path, mock_api):
        """旧版本 UI 存过 base_url="" 时不能顶掉 WECHATIP_NOTIFY_BASE_URL。"""
        state, origin = mock_api
        async with callback_env(tmp_path, origin, notify_base_url=BASE) as env:
            # 模拟旧数据：kv 里 base_url 为空串
            env.db.set_kv(NOTIFY_KV_KEY, {"base_url": ""})
            cfg = load_notify_config(env.settings, env.db)
            assert cfg.base_url == BASE
            assert env.notify.config().base_url == BASE

            # UI 明确保存空串：仍回退环境变量默认值
            res = await env.client.patch(
                "/api/settings", json={"notify": {"base_url": ""}}
            )
            assert res.status_code == 200
            assert res.json()["notify"]["base_url"] == BASE
            assert env.notify.site_base_url() == BASE

            # UI 填了值：覆盖环境变量
            res = await env.client.patch(
                "/api/settings", json={"notify": {"base_url": "http://192.0.2.77:8723"}}
            )
            assert res.status_code == 200
            assert res.json()["notify"]["base_url"] == "http://192.0.2.77:8723"
            # 再保存空串：回到环境变量默认值
            res = await env.client.patch(
                "/api/settings", json={"notify": {"base_url": ""}}
            )
            assert res.status_code == 200
            assert res.json()["notify"]["base_url"] == BASE

    async def test_captcha_notice_mentions_direct_reply_when_callback_configured(
        self, tmp_path, mock_api
    ):
        state, origin = mock_api
        async with callback_env(tmp_path, origin) as env:
            text = env.notify._captcha_text()
            assert "直接回复本消息" in text
            assert BASE in text
        async with callback_env(
            tmp_path / "nocb",
            origin,
            notify_callback_token="",
            notify_callback_aes_key="",
        ) as env:
            text = env.notify._captcha_text()
            assert "直接回复本消息" not in text
            assert "网页上输入" in text
