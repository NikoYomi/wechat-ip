"""本地假 GHCR API（/token 匿名令牌 + /v2/<repo>/tags/list 镜像标签），仅用于测试与本地演示。

行为对齐公开的 ghcr.io：
- GET /token?service=ghcr.io&scope=repository:<repo>:pull → {"token": "...", "expires_in": 300}
- GET /v2/<repo>/tags/list（Authorization: Bearer <token>）→ {"name": "<repo>", "tags": [...]}
- 令牌无效 / 过期 → 401
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class MockGhcrState:
    def __init__(
        self,
        *,
        tags: list[str] | None = None,
        repository: str = "nikoyomi/wechat-ip",
        token_ttl: int = 300,
    ) -> None:
        self.lock = threading.RLock()
        self.repository = repository
        self.tags: list[str] | None = (
            list(tags)
            if tags is not None
            else ["latest", "sha-abc1234", "0.1.0", "v0.2.0"]
        )
        self.token_ttl = token_ttl
        self.tokens: dict[str, float] = {}
        self.token_requests: list[dict] = []
        self.tags_requests: list[dict] = []
        # 故障注入
        self.token_status: int = 200
        self.token_raw: str | None = None  # 非 None 时原样返回（非法 JSON 等）
        self.token_omit: bool = False  # 返回 {}（没有 token 字段）
        self.tags_status: int = 200
        self.tags_raw: str | None = None
        self.revoke_next_tags: bool = False  # 下一次 tags 请求返回 401 并使当前令牌失效（模拟 token 过期）
        self._counter = 0

    def issue_token(self) -> str:
        self._counter += 1
        token = f"ghcr-anon-token-{self._counter}-{secrets.token_hex(4)}"
        self.tokens[token] = time.time() + self.token_ttl
        return token

    def valid_token(self, token: str | None) -> bool:
        if not token:
            return False
        expires = self.tokens.get(token)
        return bool(expires and expires > time.time())

    def reset(self) -> None:
        with self.lock:
            self.tags = ["latest", "sha-abc1234", "0.1.0", "v0.2.0"]
            self.token_requests.clear()
            self.tags_requests.clear()
            self.token_status = 200
            self.token_raw = None
            self.token_omit = False
            self.tags_status = 200
            self.tags_raw = None
            self.revoke_next_tags = False


class MockGhcrServer:
    def __init__(self, state: MockGhcrState | None = None, host: str = "127.0.0.1", port: int = 0) -> None:
        self.state = state or MockGhcrState()
        self.host = host
        self._requested_port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    @property
    def origin(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> MockGhcrServer:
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

            def _raw(self, status: int, text: str) -> None:
                body = text.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                state = server_ref.state
                query = parse_qs(parsed.query)
                if parsed.path == "/token":
                    with state.lock:
                        state.token_requests.append(
                            {
                                "service": (query.get("service") or [""])[0],
                                "scope": (query.get("scope") or [""])[0],
                            }
                        )
                        if state.token_raw is not None:
                            return self._raw(state.token_status, state.token_raw)
                        if state.token_status != 200:
                            return self._json(state.token_status, {"error": "token endpoint error"})
                        if state.token_omit:
                            return self._json(200, {})
                        token = state.issue_token()
                        return self._json(
                            200, {"token": token, "expires_in": state.token_ttl}
                        )
                expected_prefix = f"/v2/{state.repository}/tags/list"
                if parsed.path.startswith("/v2/") and parsed.path.endswith("/tags/list"):
                    auth = self.headers.get("Authorization", "")
                    token = auth[7:].strip() if auth.startswith("Bearer ") else None
                    with state.lock:
                        state.tags_requests.append(
                            {"path": parsed.path, "authorization": auth}
                        )
                        if parsed.path != expected_prefix:
                            return self._json(
                                404, {"errors": [{"code": "NAME_UNKNOWN"}]}
                            )
                        if state.revoke_next_tags and state.valid_token(token):
                            state.revoke_next_tags = False
                            state.tokens.pop(token or "", None)
                            return self._json(401, {"errors": [{"code": "UNAUTHORIZED"}]})
                        if not state.valid_token(token):
                            return self._json(401, {"errors": [{"code": "UNAUTHORIZED"}]})
                        if state.tags_raw is not None:
                            return self._raw(state.tags_status, state.tags_raw)
                        if state.tags_status != 200:
                            return self._json(state.tags_status, {"errors": [{"code": "UNKNOWN"}]})
                        return self._json(
                            200, {"name": state.repository, "tags": state.tags}
                        )
                return self._json(404, {"errors": [{"code": "NOT_FOUND"}]})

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

    def __enter__(self) -> MockGhcrServer:
        return self.start()

    def __exit__(self, *exc_info) -> None:
        self.close()


if __name__ == "__main__":
    import sys

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8896
    srv = MockGhcrServer(port=port).start()
    print(f"mock ghcr api: {srv.origin}")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.close()
