"""本地假企业微信应用消息 API（gettoken / message/send / media/upload）。

仅用于测试与本地演示，不访问真实企业微信。支持：
- 校验 corpid/corpsecret（可选）、签发并校验 access_token；
- 记录所有收到的消息与上传的图片；
- 可注入故障：gettoken 失败、send 失败、upload 失败、接收人无效、token 过期（40014）。

单独运行：`python3 测试/backend/mock_wecom_api.py [端口]`
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class MockWecomApiState:
    def __init__(
        self,
        *,
        corpid: str | None = None,
        secret: str | None = None,
        agent_id: int | None = None,
        token_ttl: int = 7200,
    ) -> None:
        self.lock = threading.RLock()
        self.expected_corpid = corpid
        self.expected_secret = secret
        self.expected_agent_id = agent_id
        self.token_ttl = token_ttl
        self.tokens: dict[str, float] = {}
        self.token_requests: list[dict] = []
        self.send_requests: list[dict] = []  # 所有到达 send 接口的请求（含失败的）
        self.messages: list[dict] = []  # 成功发送的消息体
        self.uploads: list[dict] = []  # {"filename", "content_type", "data", "type"}
        self.media: dict[str, bytes] = {}
        self.token_error: tuple[int, str] | None = None  # gettoken 返回 errcode 故障
        self.token_http_status: int | None = None  # gettoken 返回非 200（模拟网关故障）
        self.send_error: tuple[int, str] | None = None
        self.send_errors_queue: list[tuple[int, str]] = []  # 逐次消费的 send 故障
        self.upload_error: tuple[int, str] | None = None
        self.invalid_user: str = ""  # 非空时 send 返回 errcode=0 + invaliduser
        self.token_expire_on_next_send: bool = False
        self._counter = 0

    # ---------- 辅助 ----------
    def _issue_token(self) -> str:
        self._counter += 1
        token = f"mock-token-{self._counter}-{secrets.token_hex(4)}"
        self.tokens[token] = time.time() + self.token_ttl
        return token

    def _token_valid(self, token: str | None) -> bool:
        if not token:
            return False
        expires = self.tokens.get(token)
        return bool(expires and expires > time.time())

    def expire_all_tokens(self) -> None:
        with self.lock:
            self.tokens.clear()

    def texts(self) -> list[str]:
        with self.lock:
            return [m["text"]["content"] for m in self.messages if m.get("msgtype") == "text"]

    def cards(self) -> list[dict]:
        with self.lock:
            return [m["textcard"] for m in self.messages if m.get("msgtype") == "textcard"]

    def images(self) -> list[dict]:
        with self.lock:
            return [m["image"] for m in self.messages if m.get("msgtype") == "image"]

    def message_types(self) -> list[str]:
        with self.lock:
            return [m.get("msgtype", "") for m in self.messages]

    def reset(self) -> None:
        with self.lock:
            self.messages.clear()
            self.send_requests.clear()
            self.uploads.clear()
            self.media.clear()
            self.token_requests.clear()
            self.send_error = None
            self.send_errors_queue.clear()
            self.upload_error = None
            self.token_error = None
            self.token_http_status = None
            self.invalid_user = ""
            self.token_expire_on_next_send = False


class MockWecomApiServer:
    def __init__(self, state: MockWecomApiState | None = None, host: str = "127.0.0.1", port: int = 0) -> None:
        self.state = state or MockWecomApiState()
        self.host = host
        self._requested_port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    @property
    def origin(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> MockWecomApiServer:
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _json(self, status: int, payload: dict) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _query(self) -> dict[str, str]:
                raw = parse_qs(urlparse(self.path).query)
                return {key: values[0] for key, values in raw.items() if values}

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                state = server_ref.state
                if parsed.path != "/cgi-bin/gettoken":
                    return self._json(404, {"errcode": 404, "errmsg": "not found"})
                query = self._query()
                corpid = query.get("corpid", "")
                corpsecret = query.get("corpsecret", "")
                with state.lock:
                    state.token_requests.append({"corpid": corpid, "corpsecret": corpsecret})
                    if state.token_http_status is not None:
                        return self._json(state.token_http_status, {"error": "gateway error"})
                    if state.token_error is not None:
                        errcode, errmsg = state.token_error
                        return self._json(200, {"errcode": errcode, "errmsg": errmsg})
                    if state.expected_corpid is not None and corpid != state.expected_corpid:
                        return self._json(200, {"errcode": 40013, "errmsg": "invalid corpid"})
                    if state.expected_secret is not None and corpsecret != state.expected_secret:
                        return self._json(200, {"errcode": 40001, "errmsg": "invalid credential"})
                    token = state._issue_token()
                    return self._json(
                        200,
                        {
                            "errcode": 0,
                            "errmsg": "ok",
                            "access_token": token,
                            "expires_in": state.token_ttl,
                        },
                    )

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                state = server_ref.state
                query = self._query()
                token = query.get("access_token")
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                if parsed.path == "/cgi-bin/message/send":
                    return self._handle_send(state, token, raw)
                if parsed.path == "/cgi-bin/media/upload":
                    return self._handle_upload(state, token, query, raw)
                return self._json(404, {"errcode": 404, "errmsg": "not found"})

            def _handle_send(self, state: MockWecomApiState, token: str | None, raw: bytes) -> None:
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    return self._json(200, {"errcode": 47001, "errmsg": "data format error"})
                with state.lock:
                    state.send_requests.append({"body": body, "token_ok": state._token_valid(token)})
                    if state.token_expire_on_next_send:
                        state.token_expire_on_next_send = False
                        state.tokens.pop(token or "", None)
                        return self._json(200, {"errcode": 40014, "errmsg": "invalid access_token"})
                    if not state._token_valid(token):
                        return self._json(200, {"errcode": 40014, "errmsg": "invalid access_token"})
                    if state.send_errors_queue:
                        errcode, errmsg = state.send_errors_queue.pop(0)
                        return self._json(200, {"errcode": errcode, "errmsg": errmsg})
                    if state.send_error is not None:
                        errcode, errmsg = state.send_error
                        return self._json(200, {"errcode": errcode, "errmsg": errmsg})
                    if state.expected_agent_id is not None and body.get("agentid") != state.expected_agent_id:
                        return self._json(200, {"errcode": 40056, "errmsg": "invalid agentid"})
                    if state.invalid_user:
                        return self._json(
                            200,
                            {
                                "errcode": 0,
                                "errmsg": "ok",
                                "invaliduser": state.invalid_user,
                                "msgid": f"mock-msg-{len(state.messages) + 1}",
                            },
                        )
                    state.messages.append(body)
                    return self._json(
                        200,
                        {"errcode": 0, "errmsg": "ok", "msgid": f"mock-msg-{len(state.messages)}"},
                    )

            def _handle_upload(self, state: MockWecomApiState, token: str | None, query: dict, raw: bytes) -> None:
                content_type_header = self.headers.get("Content-Type") or ""
                with state.lock:
                    if not state._token_valid(token):
                        return self._json(200, {"errcode": 40014, "errmsg": "invalid access_token"})
                    if state.upload_error is not None:
                        errcode, errmsg = state.upload_error
                        return self._json(200, {"errcode": errcode, "errmsg": errmsg})
                    filename = ""
                    match = re.search(r'filename="([^"]*)"', raw[:4096].decode("utf-8", errors="replace"))
                    if match:
                        filename = match.group(1)
                    boundary_match = re.search(r'boundary=("?)([^";]+)\1', content_type_header)
                    data = b""
                    if boundary_match:
                        closing = b"\r\n--" + boundary_match.group(2).encode("latin-1")
                        header_end = raw.find(b"\r\n\r\n")
                        data_end = raw.rfind(closing)
                        if header_end != -1 and data_end > header_end:
                            data = raw[header_end + 4 : data_end]
                    part_ctype = ""
                    ctype_match = re.search(r"Content-Type:\s*([^\r\n]+)", raw[:4096].decode("utf-8", errors="replace"))
                    if ctype_match:
                        part_ctype = ctype_match.group(1).strip()
                    state.uploads.append(
                        {
                            "filename": filename,
                            "content_type": part_ctype,
                            "data": data,
                            "type": query.get("type", ""),
                        }
                    )
                    media_id = f"mock-media-{len(state.uploads)}"
                    state.media[media_id] = data
                    return self._json(
                        200,
                        {
                            "errcode": 0,
                            "errmsg": "ok",
                            "type": query.get("type", "image"),
                            "media_id": media_id,
                            "created_at": int(time.time()),
                        },
                    )

        self._httpd = ThreadingHTTPServer((self.host, self._requested_port), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    def __enter__(self) -> MockWecomApiServer:
        return self.start()

    def __exit__(self, *exc_info) -> None:
        self.close()


if __name__ == "__main__":
    import sys

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8898
    srv = MockWecomApiServer(port=port).start()
    print(f"mock wecom api: {srv.origin}")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.close()
