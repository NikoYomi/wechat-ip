"""本地假 GitHub Releases API（测试「检查更新」用，不访问外网）。"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class MockGitHubState:
    def __init__(self, release: dict | None = None, status: int = 200) -> None:
        self.lock = threading.RLock()
        self.status = status
        self.error_message = "Not Found"
        self.release: dict = release if release is not None else {
            "tag_name": "v0.2.0",
            "html_url": "https://github.com/NikoYomi/wechat-ip/releases/tag/v0.2.0",
            "published_at": "2026-12-26T10:00:00Z",
            "body": "## 更新内容\n- 企业微信通知\n- 版本检查",
        }
        self.body_raw: str | None = None  # 非 None 时原样返回（模拟非法 JSON）
        self.delay: float = 0.0
        self.requests: list[dict] = []

    def set_release(self, **fields) -> None:
        with self.lock:
            self.release.update(fields)

    def reset_requests(self) -> None:
        with self.lock:
            self.requests.clear()


class MockGitHubServer:
    def __init__(self, state: MockGitHubState | None = None, host: str = "127.0.0.1", port: int = 0) -> None:
        self.state = state or MockGitHubState()
        self.host = host
        self._requested_port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    @property
    def origin(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def release_url(self) -> str:
        return f"{self.origin}/repos/NikoYomi/wechat-ip/releases/latest"

    def start(self) -> MockGitHubServer:
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                state = server_ref.state
                with state.lock:
                    state.requests.append(
                        {
                            "path": self.path,
                            "accept": self.headers.get("Accept", ""),
                            "user_agent": self.headers.get("User-Agent", ""),
                            "authorization": self.headers.get("Authorization", ""),
                        }
                    )
                    delay = state.delay
                    status = state.status
                    body_raw = state.body_raw
                    release = dict(state.release)
                    error_message = state.error_message
                if delay > 0:
                    time.sleep(delay)
                if body_raw is not None:
                    body = body_raw.encode("utf-8")
                    ctype = "application/json; charset=utf-8"
                else:
                    payload = release if status == 200 else {"message": error_message}
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    ctype = "application/json; charset=utf-8"
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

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

    def __enter__(self) -> MockGitHubServer:
        return self.start()

    def __exit__(self, *exc_info) -> None:
        self.close()


if __name__ == "__main__":
    import sys

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8897
    srv = MockGitHubServer(port=port).start()
    print(f"mock github: {srv.release_url}")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.close()
