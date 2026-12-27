"""企业微信「接收消息」回调的签名与加解密（纯标准库实现）。

协议（企业微信官方规范）：
- 签名：``sha1("".join(sorted([token, timestamp, nonce, encrypt])))`` 十六进制，常量时间比较；
- 密文：Base64( AES-256-CBC( PKCS7(block=32) 填充的明文 ) )，key = Base64Decode(EncodingAESKey + "=")，
  iv = key[:16]；
- 明文结构：random(16 字节) + msg_len(4 字节网络序) + msg(UTF-8) + receiveid(UTF-8)，
  receiveid 必须等于企业 corpid；
- GET 验证时 echostr 也按同一方式加密，校验后返回解密后的明文；
- POST 消息外层 XML 里取 ``<Encrypt>`` 先验签再解密，再解析明文消息 XML。

为避免引入原生加密依赖（镜像更轻、跨架构无 wheel 风险），AES-256 用标准库纯 Python 实现：
S 盒由 GF(2^8) 乘法逆元 + 仿射变换生成，已用 FIPS-197 Appendix C.3 与 NIST SP 800-38A
F.2.5（AES-256 ECB/CBC）已知答案向量及企业微信官方示例向量做单元测试。
回调消息体很小（几百字节），性能完全够用。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import struct
import xml.etree.ElementTree as ET

# 企业微信回调配置格式（供 config / notify / 回调服务复用）
CALLBACK_TOKEN_RE = re.compile(r"^[A-Za-z0-9]{1,64}$")
CALLBACK_AES_KEY_RE = re.compile(r"^[A-Za-z0-9+/]{43}$")

# 与官方示例一致的企业微信错误码
ERR_VALIDATE_SIGNATURE = -40001
ERR_PARSE_XML = -40002
ERR_COMPUTE_SIGNATURE = -40003
ERR_ILLEGAL_AES_KEY = -40004
ERR_VALIDATE_CORPID = -40005
ERR_ENCRYPT_AES = -40006
ERR_DECRYPT_AES = -40007
ERR_ILLEGAL_BUFFER = -40008

BLOCK_SIZE = 16
WECOM_PAD_BLOCK = 32
_MAX_XML_BYTES = 1 << 20  # 1MB，回调消息远小于此，防止异常大包


class WeComCryptoError(Exception):
    """签名 / 解密 / XML 解析失败；``code`` 沿用企业微信错误码。"""

    def __init__(self, message: str, code: int = -1) -> None:
        super().__init__(message)
        self.code = code


def validate_callback_token(token: str) -> bool:
    return bool(token) and CALLBACK_TOKEN_RE.fullmatch(token) is not None


def validate_callback_aes_key(aes_key: str) -> bool:
    """EncodingAESKey：43 位 Base64 字母表字符，解码（补一个 '='）后必须为 32 字节。"""
    if not aes_key or CALLBACK_AES_KEY_RE.fullmatch(aes_key) is None:
        return False
    try:
        return len(base64.b64decode(aes_key + "=", validate=True)) == 32
    except Exception:  # noqa: BLE001
        return False


# ============================ AES-256（纯 Python） ============================
# 状态按列主序存放：state[r + 4*c] 对应第 r 行第 c 列。


def _rotr8(value: int, bits: int) -> int:
    return ((value >> bits) | (value << (8 - bits))) & 0xFF


def _gmul(a: int, b: int) -> int:
    """GF(2^8) 乘法，不可约多项式 x^8 + x^4 + x^3 + x + 1（0x11B）。"""
    result = 0
    for _ in range(8):
        if b & 1:
            result ^= a
        high = a & 0x80
        a = (a << 1) & 0xFF
        if high:
            a ^= 0x1B
        b >>= 1
    return result


def _gpow(a: int, exponent: int) -> int:
    result = 1
    while exponent:
        if exponent & 1:
            result = _gmul(result, a)
        a = _gmul(a, a)
        exponent >>= 1
    return result


def _build_sboxes() -> tuple[list[int], list[int]]:
    sbox = [0] * 256
    for i in range(256):
        inverse = 0 if i == 0 else _gpow(i, 254)
        # 仿射变换：b ^ rotl(b,1) ^ rotl(b,2) ^ rotl(b,3) ^ rotl(b,4) ^ 0x63
        sbox[i] = (
            inverse
            ^ _rotr8(inverse, 7)
            ^ _rotr8(inverse, 6)
            ^ _rotr8(inverse, 5)
            ^ _rotr8(inverse, 4)
            ^ 0x63
        )
    inv_sbox = [0] * 256
    for i, value in enumerate(sbox):
        inv_sbox[value] = i
    return sbox, inv_sbox


_SBOX, _INV_SBOX = _build_sboxes()


def _expand_key(key: bytes) -> list[list[int]]:
    if len(key) != 32:
        raise ValueError("AES-256 密钥必须为 32 字节")
    nk = 8
    nr = 14
    words: list[list[int]] = [list(key[4 * i : 4 * i + 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (nr + 1)):
        temp = list(words[i - 1])
        if i % nk == 0:
            temp = temp[1:] + temp[:1]  # RotWord
            temp = [_SBOX[b] for b in temp]  # SubWord
            temp[0] ^= rcon
            rcon = _gmul(rcon, 2)
        elif i % nk == 4:
            temp = [_SBOX[b] for b in temp]
        words.append([words[i - nk][j] ^ temp[j] for j in range(4)])
    return [
        [b for word in words[4 * r : 4 * r + 4] for b in word] for r in range(nr + 1)
    ]


def _add_round_key(state: list[int], round_key: list[int]) -> list[int]:
    return [state[i] ^ round_key[i] for i in range(16)]


def _shift_rows(state: list[int]) -> list[int]:
    out = [0] * 16
    for row in range(4):
        for col in range(4):
            out[row + 4 * col] = state[row + 4 * ((col + row) % 4)]
    return out


def _inv_shift_rows(state: list[int]) -> list[int]:
    out = [0] * 16
    for row in range(4):
        for col in range(4):
            out[row + 4 * col] = state[row + 4 * ((col - row) % 4)]
    return out


def _mix_columns(state: list[int]) -> list[int]:
    out = [0] * 16
    for col in range(4):
        a0, a1, a2, a3 = state[4 * col : 4 * col + 4]
        out[4 * col] = _gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3
        out[4 * col + 1] = a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3
        out[4 * col + 2] = a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3)
        out[4 * col + 3] = _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2)
    return out


def _inv_mix_columns(state: list[int]) -> list[int]:
    out = [0] * 16
    for col in range(4):
        a0, a1, a2, a3 = state[4 * col : 4 * col + 4]
        out[4 * col] = (
            _gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9)
        )
        out[4 * col + 1] = (
            _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13)
        )
        out[4 * col + 2] = (
            _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11)
        )
        out[4 * col + 3] = (
            _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)
        )
    return out


def aes256_encrypt_block(block: bytes, round_keys: list[list[int]]) -> bytes:
    state = _add_round_key(list(block), round_keys[0])
    for round_index in range(1, 14):
        state = [_SBOX[b] for b in state]
        state = _shift_rows(state)
        state = _mix_columns(state)
        state = _add_round_key(state, round_keys[round_index])
    state = [_SBOX[b] for b in state]
    state = _shift_rows(state)
    state = _add_round_key(state, round_keys[14])
    return bytes(state)


def aes256_decrypt_block(block: bytes, round_keys: list[list[int]]) -> bytes:
    state = _add_round_key(list(block), round_keys[14])
    for round_index in range(13, 0, -1):
        state = _inv_shift_rows(state)
        state = [_INV_SBOX[b] for b in state]
        state = _add_round_key(state, round_keys[round_index])
        state = _inv_mix_columns(state)
    state = _inv_shift_rows(state)
    state = [_INV_SBOX[b] for b in state]
    state = _add_round_key(state, round_keys[0])
    return bytes(state)


def aes256_cbc_encrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    if len(data) % BLOCK_SIZE:
        raise ValueError("CBC 加密数据长度必须是 16 的倍数")
    round_keys = _expand_key(key)
    previous = iv
    out = bytearray()
    for offset in range(0, len(data), BLOCK_SIZE):
        block = bytes(
            a ^ b for a, b in zip(data[offset : offset + BLOCK_SIZE], previous)
        )
        encrypted = aes256_encrypt_block(block, round_keys)
        out += encrypted
        previous = encrypted
    return bytes(out)


def aes256_cbc_decrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    if not data or len(data) % BLOCK_SIZE:
        raise ValueError("CBC 解密数据长度必须是 16 的正整数倍")
    round_keys = _expand_key(key)
    previous = iv
    out = bytearray()
    for offset in range(0, len(data), BLOCK_SIZE):
        block = data[offset : offset + BLOCK_SIZE]
        decrypted = aes256_decrypt_block(block, round_keys)
        out += bytes(a ^ b for a, b in zip(decrypted, previous))
        previous = block
    return bytes(out)


def pkcs7_pad(data: bytes, block_size: int = WECOM_PAD_BLOCK) -> bytes:
    pad = block_size - (len(data) % block_size)
    if pad == 0:
        pad = block_size
    return data + bytes([pad]) * pad


def pkcs7_unpad(data: bytes, block_size: int = WECOM_PAD_BLOCK) -> bytes:
    if not data:
        raise WeComCryptoError("解密结果为空", ERR_DECRYPT_AES)
    pad = data[-1]
    if pad < 1 or pad > block_size or pad > len(data):
        raise WeComCryptoError("PKCS7 填充无效", ERR_DECRYPT_AES)
    if any(byte != pad for byte in data[-pad:]):
        raise WeComCryptoError("PKCS7 填充无效", ERR_DECRYPT_AES)
    return data[:-pad]


# ============================ 企业微信回调协议 ============================


def compute_signature(token: str, timestamp: str, nonce: str, encrypt: str) -> str:
    """sha1("".join(sorted([token, timestamp, nonce, encrypt])))。"""
    parts = sorted([str(token), str(timestamp), str(nonce), str(encrypt)])
    return hashlib.sha1("".join(parts).encode("utf-8")).hexdigest()


def verify_signature(
    token: str, msg_signature: str, timestamp: str, nonce: str, encrypt: str
) -> bool:
    if not msg_signature:
        return False
    expected = compute_signature(token, timestamp, nonce, encrypt)
    return hmac.compare_digest(expected, str(msg_signature))


def _reject_unsafe_xml(xml_text: str | bytes) -> str:
    """拒绝 DOCTYPE / ENTITY（防 XXE 与实体扩展）；统一转成 str。"""
    if isinstance(xml_text, bytes):
        if len(xml_text) > _MAX_XML_BYTES:
            raise WeComCryptoError("XML 过大", ERR_PARSE_XML)
        try:
            text = xml_text.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WeComCryptoError("XML 不是有效 UTF-8", ERR_PARSE_XML) from exc
    else:
        text = str(xml_text)
        if len(text.encode("utf-8", errors="ignore")) > _MAX_XML_BYTES:
            raise WeComCryptoError("XML 过大", ERR_PARSE_XML)
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise WeComCryptoError("XML 含不允许的 DTD/实体声明", ERR_PARSE_XML)
    return text


def extract_encrypt(xml_text: str | bytes) -> str:
    """从回调外层 XML 中取出 ``<Encrypt>`` 密文（Base64 文本）。"""
    text = _reject_unsafe_xml(xml_text)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise WeComCryptoError("XML 解析失败", ERR_PARSE_XML) from exc
    node = root.find("Encrypt")
    if node is None or not node.text:
        raise WeComCryptoError("XML 缺少 Encrypt 字段", ERR_PARSE_XML)
    return node.text.strip()


def parse_message_xml(xml_text: str | bytes) -> dict[str, str]:
    """解析解密后的消息 XML（text/event 等）为字典；缺省字段为空字符串。"""
    text = _reject_unsafe_xml(xml_text)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise WeComCryptoError("消息 XML 解析失败", ERR_PARSE_XML) from exc
    fields: dict[str, str] = {}
    for name in (
        "ToUserName",
        "FromUserName",
        "CreateTime",
        "MsgType",
        "Content",
        "MsgId",
        "AgentID",
        "Event",
        "EventKey",
    ):
        node = root.find(name)
        fields[name] = (node.text or "").strip() if node is not None else ""
    return fields


class WeComCrypto:
    """一组回调配置（token / EncodingAESKey / corpid）对应的加解密器。"""

    def __init__(self, token: str, aes_key: str, receiveid: str) -> None:
        if not token:
            raise WeComCryptoError("回调 Token 不能为空", ERR_VALIDATE_SIGNATURE)
        if not validate_callback_aes_key(aes_key):
            raise WeComCryptoError(
                "EncodingAESKey 必须为 43 位 Base64 字符", ERR_ILLEGAL_AES_KEY
            )
        if not receiveid:
            raise WeComCryptoError("receiveid（企业ID）不能为空", ERR_VALIDATE_CORPID)
        self.token = str(token)
        self.aes_key = str(aes_key)
        self.receiveid = str(receiveid)
        self.key = base64.b64decode(self.aes_key + "=", validate=True)
        self.iv = self.key[:BLOCK_SIZE]

    # ---------- 签名 ----------
    def signature(self, timestamp: str, nonce: str, encrypt: str) -> str:
        return compute_signature(self.token, timestamp, nonce, encrypt)

    def verify_signature(
        self, msg_signature: str, timestamp: str, nonce: str, encrypt: str
    ) -> bool:
        return verify_signature(
            self.token, msg_signature, timestamp, nonce, encrypt
        )

    # ---------- 加解密 ----------
    def encrypt(self, plaintext: str, *, random16: bytes | None = None, receiveid: str | None = None) -> str:
        """按企业微信协议加密一段明文（测试与被动回复用）。"""
        rid = self.receiveid if receiveid is None else receiveid
        msg = plaintext.encode("utf-8")
        rnd = os.urandom(16) if random16 is None else bytes(random16)
        if len(rnd) != 16:
            raise ValueError("random16 必须为 16 字节")
        raw = rnd + struct.pack(">I", len(msg)) + msg + rid.encode("utf-8")
        encrypted = aes256_cbc_encrypt(pkcs7_pad(raw), self.key, self.iv)
        return base64.b64encode(encrypted).decode("ascii")

    def decrypt(self, encrypt_b64: str) -> str:
        """解密 Base64 密文并校验 receiveid，返回明文文本。"""
        try:
            cipher = base64.b64decode(str(encrypt_b64).strip(), validate=True)
        except Exception as exc:  # noqa: BLE001
            raise WeComCryptoError("密文 Base64 解码失败", ERR_ILLEGAL_BUFFER) from exc
        if not cipher or len(cipher) % BLOCK_SIZE:
            raise WeComCryptoError("密文长度无效", ERR_ILLEGAL_BUFFER)
        try:
            plain = pkcs7_unpad(aes256_cbc_decrypt(cipher, self.key, self.iv))
        except WeComCryptoError:
            raise
        except ValueError as exc:
            raise WeComCryptoError("AES 解密失败", ERR_DECRYPT_AES) from exc
        if len(plain) < 20:
            raise WeComCryptoError("解密正文结构无效", ERR_ILLEGAL_BUFFER)
        msg_len = struct.unpack(">I", plain[16:20])[0]
        if msg_len > len(plain) - 20:
            raise WeComCryptoError("解密正文长度无效", ERR_ILLEGAL_BUFFER)
        msg_bytes = plain[20 : 20 + msg_len]
        rid_bytes = plain[20 + msg_len :]
        try:
            rid_text = rid_bytes.decode("utf-8")
            msg_text = msg_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WeComCryptoError("解密正文不是有效 UTF-8", ERR_ILLEGAL_BUFFER) from exc
        if not hmac.compare_digest(rid_text.encode("utf-8"), self.receiveid.encode("utf-8")):
            raise WeComCryptoError("ReceiveID 不匹配（corpid 不一致）", ERR_VALIDATE_CORPID)
        return msg_text

    # ---------- 协议入口 ----------
    def verify_url(self, msg_signature: str, timestamp: str, nonce: str, echostr: str) -> str:
        """GET 验证回调 URL：验签 + 解密 echostr，返回明文。"""
        if not self.verify_signature(msg_signature, timestamp, nonce, echostr):
            raise WeComCryptoError("签名校验失败", ERR_VALIDATE_SIGNATURE)
        return self.decrypt(echostr)

    def decrypt_message(self, msg_signature: str, timestamp: str, nonce: str, xml_body: str | bytes) -> str:
        """POST 回调消息：从外层 XML 取 Encrypt → 验签 → 解密，返回明文 XML。"""
        encrypt = extract_encrypt(xml_body)
        if not self.verify_signature(msg_signature, timestamp, nonce, encrypt):
            raise WeComCryptoError("签名校验失败", ERR_VALIDATE_SIGNATURE)
        return self.decrypt(encrypt)

    def build_encrypted_envelope(
        self, plaintext: str, *, timestamp: str = "0", nonce: str = "nonce", random16: bytes | None = None
    ) -> tuple[str, str]:
        """生成 (encrypt, 外层 XML 文本)（测试与模拟企业微信回调请求用）。"""
        encrypt = self.encrypt(plaintext, random16=random16)
        signature = self.signature(timestamp, nonce, encrypt)
        xml = (
            "<xml>"
            f"<ToUserName><![CDATA[{self.receiveid}]]></ToUserName>"
            f"<Encrypt><![CDATA[{encrypt}]]></Encrypt>"
            f"<AgentID><![CDATA[]]></AgentID>"
            "</xml>"
        )
        return signature, xml
