"""本地假企业微信管理后台（仅用于测试/本地演示，不连接真实企业微信）。

模拟真实页面中最关键的部分：
- 登录页 `/wework_admin/loginpage_wx?from=myhome`：含一个无用的 about:blank iframe 和一个二维码 iframe；
- 二维码 iframe：`img.qrcode_login_img`；轮询扫码状态；需要时显示短信验证码面板
  （`.receive_captcha_panel` + input + `.confirm_btn`）；
- 管理后台 `/wework_admin/frame`：校验 `sid` cookie，未登录 302 回登录页；登录后渲染
  `.frame_nav` 等成功特征；hash 为 `#apps/modApiApp/<id>` 时渲染应用页：
  `.js_show_ipConfig_dialog` 内的「配置」链接、`textarea.js_ipConfig_textarea`、
  `.js_ipConfig_confirmBtn`；
- 保存接口可切换行为（ok / fail / stuck / silent_drop），用于验证"确认保存"逻辑。

单独运行：`python3 测试/backend/mock_wecom.py`（默认 127.0.0.1:8899）。
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# 1x1 透明 PNG
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)

_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def parse_saved_ips(text: str) -> list[str]:
    """按页面真实行为解析文本框内容：换行/分号/逗号/空白分隔，去重保序。"""
    result: list[str] = []
    for raw in _IP_RE.findall(text or ""):
        octets = raw.split(".")
        if any(not o.isdigit() or int(o) > 255 or (len(o) > 1 and o.startswith("0")) for o in octets):
            raise ValueError(f"非法的 IP 地址：{raw}")
        if raw not in result:
            result.append(raw)
    return result


class MockWecomState:
    def __init__(
        self,
        *,
        login_mode: str = "success",  # 扫码后直接成功(success) 或需要短信验证码(captcha)
        captcha_code: str = "123456",
        app_ips: dict[str, list[str]] | None = None,
        app_names: dict[str, str] | None = None,
        app_name_style: str = "selector",
        app_list_direct_api: bool = True,
        app_list_page_xhr: bool = True,
        save_behavior: str = "ok",  # ok | fail | stuck | silent_drop
        save_error: str = "保存失败：企业可信IP数量超出上限",
        max_ips: int = 3,
        rotate_cookie_on_frame: bool = False,
        # 可信 IP 弹窗/编辑框行为：
        # normal | legacy（非标准类名，靠兜底选择器）| readonly（编辑框只读，需 JS 兜底写入）
        # | readonly_clear（只读且回清空，写入全失败→诊断）| close_first（首次打开后自动关闭）
        # | no_confirm（不渲染确定按钮）
        dialog_mode: str = "normal",
        textarea_enable_delay_ms: float = 0.0,
        # 点击确定后弹出二次确认弹窗（.weui_desktop_dialog，需再点其中的「确定」才真正保存）
        secondary_confirm: bool = False,
        # 保存接口响应延迟（毫秒），模拟 J1900 上保存很慢
        save_delay_ms: float = 0.0,
        # 点击确定后在页面上显示的提示文字与类名（如 weui_toast / verify_tip）
        hint_text: str = "",
        hint_class: str = "weui_toast",
        # 点击确定后的触发行为：
        # "" 正常；no_request 永不发请求；retry_click 第二次点击才发请求；
        # enter_only 按 Enter 才发请求；keyboard_edit 键盘编辑编辑框后再点确定才发请求
        confirm_mode: str = "",
        # 点击确定时弹出原生 JS confirm()
        native_confirm: bool = False,
        # 点击确定后出现安全验证面板（.receive_captcha_panel + .confirm_btn + 验证 iframe）
        show_captcha: bool = False,
        # 页面显示「接收消息未配置」提示（真实新应用保存可信 IP 的前置条件）
        show_receive_msg: bool = False,
    ) -> None:
        self.lock = threading.RLock()
        self.login_mode = login_mode
        self.captcha_code = captcha_code
        self.scan_mode: str | None = None  # None | "success" | "captcha"
        self.sessions: dict[str, dict] = {}
        self.issued_sids: list[str] = []
        self.app_ips: dict[str, list[str]] = (
            dict(app_ips)
            if app_ips is not None
            else {"1000002": ["198.51.100.1", "203.0.113.2"]}
        )
        # 应用详情页展示的应用名称（未配置的应用页面不渲染名称元素，模拟「取不到名称」）
        self.app_names: dict[str, str] = dict(app_names or {})
        # 应用名称的页面渲染方式：selector（.app_name）/ label（应用名称标签+输入框）/
        # title（仅页面标题）/ none（不展示）
        self.app_name_style: str = app_name_style
        # 应用列表接口开关：direct=直接请求 getCorpApplication；page=应用管理列表页自身的 XHR
        self.app_list_direct_api: bool = app_list_direct_api
        self.app_list_page_xhr: bool = app_list_page_xhr
        self.save_behavior = save_behavior
        self.save_error = save_error
        self.max_ips = max_ips
        self.rotate_cookie_on_frame = rotate_cookie_on_frame
        self.dialog_mode = dialog_mode
        self.textarea_enable_delay_ms = textarea_enable_delay_ms
        self.secondary_confirm = secondary_confirm
        self.save_delay_ms = save_delay_ms
        self.hint_text = hint_text
        self.hint_class = hint_class
        self.confirm_mode = confirm_mode
        self.native_confirm = native_confirm
        self.show_captcha = show_captcha
        self.show_receive_msg = show_receive_msg
        # 从「配置」打开弹窗的次数（用于验证关闭后重新打开）
        self.dialog_open_count = 0
        self.requests: list[tuple[str, str]] = []
        self.login_page_views = 0
        self.qr_poll_count = 0
        self.frame_views = 0
        self.save_attempts: list[dict] = []
        # 慢渲染模拟：frame 页（含应用详情）的 DOM 内容延迟这么多毫秒才显示
        # （body 先返回、内容在 display:none 容器里，延迟后才显示 → 等价于慢 SPA 渲染）。
        # frame_delay_queue 非空时按次消费（模拟首次加载超时、重试后成功）。
        self.frame_render_delay_ms: float = 0.0
        self.frame_delay_queue: list[float] = []

    def next_frame_delay_ms(self) -> float:
        with self.lock:
            if self.frame_delay_queue:
                return self.frame_delay_queue.pop(0)
            return self.frame_render_delay_ms

    def mark_scanned(self) -> None:
        """模拟用户用手机扫码。"""
        with self.lock:
            self.scan_mode = "captcha" if self.login_mode == "captcha" else "success"

    def expire_all_sessions(self) -> None:
        """模拟服务端让所有会话失效（cookie 过期/被踢）。"""
        with self.lock:
            self.sessions.clear()

    def _new_session(self) -> str:
        sid = secrets.token_hex(8)
        self.sessions[sid] = {"created": True}
        self.issued_sids.append(sid)
        return sid


def _sid_from_cookie(header: str | None) -> str | None:
    for part in (header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == "sid" and value:
            return value
    return None


class MockWecomServer:
    def __init__(self, state: MockWecomState | None = None, host: str = "127.0.0.1", port: int = 0) -> None:
        self.state = state or MockWecomState()
        self.host = host
        self._requested_port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    @property
    def origin(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> MockWecomServer:
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            # ---------- 响应辅助 ----------
            def _send(self, status: int, body: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def _html(self, status: int, html: str, headers: dict[str, str] | None = None) -> None:
                self._send(status, html.encode("utf-8"), "text/html; charset=utf-8", headers)

            def _json(self, status: int, payload: dict, headers: dict[str, str] | None = None) -> None:
                self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", headers)

            def _redirect(self, location: str, headers: dict[str, str] | None = None) -> None:
                extra = {"Location": location}
                extra.update(headers or {})
                self._send(302, b"", "text/plain; charset=utf-8", extra)

            def _cookie_sid(self) -> str | None:
                return _sid_from_cookie(self.headers.get("Cookie"))

            def _valid_sid(self) -> str | None:
                sid = self._cookie_sid()
                with server_ref.state.lock:
                    if sid and sid in server_ref.state.sessions:
                        return sid
                return None

            def _read_json(self) -> dict:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    return json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    return {}

            # ---------- 路由 ----------
            def _app_list_payload(self) -> dict:
                state = server_ref.state
                with state.lock:
                    entries = []
                    for app_id in state.app_ips:
                        name = state.app_names.get(app_id, "")
                        entries.append(
                            {
                                "app_id": app_id,
                                "app_open_id": app_id,
                                "name": name,
                            }
                        )
                return {"result": {"errCode": 0, "message": ""}, "data": {"openapi_apps": entries}}

            def _check_login(self) -> bool:
                """未登录时模拟后台重定向到登录页（会话失效）。"""
                if self._valid_sid():
                    return True
                self._redirect("/wework_admin/loginpage_wx?from=myhome")
                return False

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path
                state = server_ref.state
                with state.lock:
                    state.requests.append(("GET", self.path))

                if path == "/wework_admin/getCorpApplication":
                    with state.lock:
                        enabled = state.app_list_direct_api
                    if not enabled:
                        return self._json(404, {"ok": False, "message": "not found"})
                    if not self._check_login():
                        return
                    return self._json(200, self._app_list_payload())

                if path == "/wework_admin/api/apps":
                    with state.lock:
                        enabled = state.app_list_page_xhr
                    if not self._valid_sid():
                        return self._json(
                            200, {"result": {"errCode": -3, "message": "outsession"}}
                        )
                    if not enabled:
                        return self._json(404, {"ok": False, "message": "not found"})
                    return self._json(200, self._app_list_payload())

                if path == "/wework_admin/loginpage_wx":
                    with state.lock:
                        state.login_page_views += 1
                    if self._valid_sid():
                        return self._redirect("/wework_admin/frame#index")
                    return self._html(200, LOGIN_PAGE_HTML)

                if path == "/qr_frame":
                    return self._html(200, QR_FRAME_HTML)

                if path == "/empty_frame":
                    return self._html(200, "<html><body></body></html>")

                if path == "/qr_png":
                    return self._send(200, PNG_BYTES, "image/png")

                if path == "/qr_frame/poll":
                    with state.lock:
                        state.qr_poll_count += 1
                        mode = state.scan_mode
                        if mode == "success":
                            sid = state._new_session()
                            state.scan_mode = None
                            return self._json(
                                200,
                                {"status": "success"},
                                {"Set-Cookie": f"sid={sid}; Path=/; Max-Age=3600"},
                            )
                        if mode == "captcha":
                            return self._json(200, {"status": "captcha"})
                    return self._json(200, {"status": "idle"})

                if path == "/wework_admin/frame":
                    with state.lock:
                        state.frame_views += 1
                    sid = self._valid_sid()
                    if not sid:
                        return self._redirect("/wework_admin/loginpage_wx?from=myhome")
                    headers: dict[str, str] = {}
                    delay_ms = state.next_frame_delay_ms()
                    with state.lock:
                        name_style = state.app_name_style
                        dialog_mode = state.dialog_mode
                        ta_enable_delay = state.textarea_enable_delay_ms
                        secondary_confirm = state.secondary_confirm
                        hint_class = state.hint_class
                        hint_text = state.hint_text
                        confirm_mode = state.confirm_mode
                        native_confirm = state.native_confirm
                        show_captcha = state.show_captcha
                        show_receive_msg = state.show_receive_msg
                        if state.rotate_cookie_on_frame:
                            state.sessions.pop(sid, None)
                            new_sid = state._new_session()
                            headers["Set-Cookie"] = f"sid={new_sid}; Path=/; Max-Age=3600"
                    html = (
                        frame_html_with_delay(delay_ms)
                        .replace("__APP_NAME_STYLE__", name_style)
                        .replace("__DIALOG_MODE__", dialog_mode)
                        .replace("__TA_ENABLE_DELAY__", f"{float(ta_enable_delay):g}")
                        .replace("__SECONDARY_CONFIRM__", "true" if secondary_confirm else "false")
                        .replace("__HINT_CLASS__", hint_class)
                        .replace("__HINT_TEXT__", json.dumps(hint_text, ensure_ascii=False))
                        .replace("__CONFIRM_MODE__", confirm_mode)
                        .replace("__NATIVE_CONFIRM__", "true" if native_confirm else "false")
                        .replace("__SHOW_CAPTCHA__", "true" if show_captcha else "false")
                        .replace("__SHOW_RECEIVE_MSG__", "true" if show_receive_msg else "false")
                    )
                    return self._html(200, html, headers)

                if path == "/wework_admin/api/app":
                    if not self._valid_sid():
                        return self._json(401, {"ok": False, "message": "未登录"})
                    app_id = (parse_qs(parsed.query).get("id") or [""])[0]
                    with state.lock:
                        exists = app_id in state.app_ips
                        name = state.app_names.get(app_id, "") if exists else ""
                    return self._json(200, {"ok": exists, "name": name})

                if path == "/wework_admin/api/app/trusted_ips":
                    if not self._valid_sid():
                        return self._json(401, {"ok": False, "message": "未登录"})
                    app_id = (parse_qs(parsed.query).get("id") or [""])[0]
                    with state.lock:
                        state.dialog_open_count += 1
                        ips = list(state.app_ips.get(app_id, []))
                    return self._json(200, {"ok": True, "ips": ips})

                return self._json(404, {"ok": False, "message": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path
                state = server_ref.state
                with state.lock:
                    state.requests.append(("POST", self.path))
                if path == "/wework_admin/getCorpApplication":
                    with state.lock:
                        enabled = state.app_list_direct_api
                    if not enabled:
                        return self._json(404, {"ok": False, "message": "not found"})
                    if not self._check_login():
                        return
                    return self._json(200, self._app_list_payload())
                body = self._read_json()

                if path == "/qr_frame/captcha":
                    with state.lock:
                        mode = state.scan_mode
                        code = str(body.get("code") or "")
                        if mode != "captcha":
                            return self._json(400, {"ok": False, "message": "当前无需验证码"})
                        if code != state.captcha_code:
                            return self._json(200, {"ok": False, "message": "验证码错误，请重新输入"})
                        sid = state._new_session()
                        state.scan_mode = None
                        return self._json(
                            200,
                            {"ok": True, "redirect": "/wework_admin/frame#index"},
                            {"Set-Cookie": f"sid={sid}; Path=/; Max-Age=3600"},
                        )

                if path == "/wework_admin/api/app/trusted_ips":
                    if not self._valid_sid():
                        return self._json(401, {"ok": False, "message": "未登录"})
                    with state.lock:
                        delay_ms = state.save_delay_ms
                    if delay_ms > 0:
                        time.sleep(delay_ms / 1000.0)
                    app_id = str(body.get("id") or "")
                    text = str(body.get("text") or "")
                    with state.lock:
                        state.save_attempts.append({"id": app_id, "text": text})
                        behavior = state.save_behavior
                        if behavior == "fail":
                            return self._json(200, {"ok": False, "message": state.save_error})
                        if behavior == "stuck":
                            # 接口说成功但弹窗不关、且服务端并未落库
                            return self._json(200, {"ok": True, "close": False})
                        if behavior == "silent_drop":
                            return self._json(200, {"ok": True, "close": True})
                        if behavior == "errcode_fail":
                            # 接口明确返回 errcode（页面不显示错误提示）
                            return self._json(
                                200,
                                {"errcode": 60020, "errmsg": "not allow to access from your ip"},
                            )
                        try:
                            ips = parse_saved_ips(text)
                        except ValueError as exc:
                            return self._json(200, {"ok": False, "message": str(exc)})
                        if len(ips) > state.max_ips:
                            return self._json(
                                200,
                                {"ok": False, "message": f"可信IP最多配置 {state.max_ips} 个，当前 {len(ips)} 个"},
                            )
                        if app_id not in state.app_ips:
                            return self._json(200, {"ok": False, "message": "应用不存在"})
                        state.app_ips[app_id] = ips
                        # ok_open：服务端保存成功，但响应让前端保持弹窗打开（模拟弹窗卡住）
                        keep_open = behavior == "ok_open"
                    return self._json(200, {"ok": True, "close": not keep_open})

                return self._json(404, {"ok": False, "message": "not found"})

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

    def __enter__(self) -> MockWecomServer:
        return self.start()

    def __exit__(self, *exc_info) -> None:
        self.close()


LOGIN_PAGE_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>企业微信登录</title></head>
<body>
  <div class="login_frame">
    <iframe src="about:blank" width="0" height="0" style="display:none"></iframe>
    <iframe src="/qr_frame" width="320" height="360" frameborder="0"></iframe>
  </div>
</body></html>
"""

QR_FRAME_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>扫码登录</title>
<style>
  body { font-family: sans-serif; margin: 0; padding: 16px; text-align: center; }
  .receive_captcha_panel { margin-top: 12px; }
  .receive_captcha_panel input { font-size: 18px; padding: 6px 8px; width: 150px; }
  .confirm_btn { display: inline-block; margin-left: 8px; padding: 8px 14px; cursor: pointer;
    background: #1e3a5f; color: #fff; border-radius: 4px; }
  .captcha_error { color: #c00; margin-top: 8px; }
</style></head>
<body>
  <div class="qr_wrap"><img class="qrcode_login_img" src="/qr_png" alt="登录二维码" width="200" height="200"></div>
  <div class="receive_captcha_panel" style="display:none">
    <div class="panel_title">安全验证：请输入短信验证码</div>
    <input id="captcha_input" class="js_captcha_input" autocomplete="off" inputmode="numeric" />
    <button class="confirm_btn" type="button">确定</button>
    <div class="captcha_error" style="display:none"></div>
  </div>
  <script>
  (function () {
    var captchaShown = false;
    var submitting = false;
    function showCaptcha() {
      if (!captchaShown) {
        captchaShown = true;
        document.querySelector('.receive_captcha_panel').style.display = 'block';
      }
    }
    async function poll() {
      try {
        var res = await fetch('/qr_frame/poll', { credentials: 'include' });
        var data = await res.json();
        if (data.status === 'success') {
          window.top.location.href = '/wework_admin/frame#index';
          return;
        }
        if (data.status === 'captcha') {
          showCaptcha();
        }
      } catch (e) {}
      setTimeout(poll, 350);
    }
    document.querySelector('.confirm_btn').addEventListener('click', async function () {
      if (submitting) return;
      submitting = true;
      var input = document.getElementById('captcha_input');
      var errEl = document.querySelector('.captcha_error');
      errEl.style.display = 'none';
      try {
        var res = await fetch('/qr_frame/captcha', {
          method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ code: input.value || '' })
        });
        var data = await res.json();
        if (data.ok) {
          window.top.location.href = data.redirect || '/wework_admin/frame#index';
          return;
        }
        submitting = false;
        errEl.textContent = data.message || '验证码错误';
        errEl.style.display = 'block';
        input.value = '';
      } catch (e) {
        submitting = false;
        errEl.textContent = '网络错误';
        errEl.style.display = 'block';
      }
    });
    poll();
  })();
  </script>
</body></html>
"""

FRAME_PAGE_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>企业微信管理后台</title>
<style>
  body { font-family: sans-serif; margin: 0; padding: 24px; }
  .frame_nav { display: flex; gap: 16px; border-bottom: 1px solid #ddd; padding-bottom: 12px; }
  .frame_nav_item_title { font-weight: 600; }
  ._mod_card { border: 1px solid #ddd; border-radius: 6px; padding: 16px; margin-top: 16px; max-width: 560px; }
  ._mod_card_operationLink { margin-left: 12px; color: #1e3a5f; cursor: pointer; }
  .ip_config_dialog { margin-top: 16px; }
  .js_ipConfig_textarea, .plain_ip_textarea { width: 100%; height: 120px; font-size: 14px; padding: 8px; box-sizing: border-box; }
  .error_tip { color: #c00; margin-top: 8px; }
  .js_ipConfig_confirmBtn, .js_ipConfig_cancelBtn, .plain_confirm, .plain_cancel { display: inline-block; margin-top: 10px; margin-right: 10px;
    padding: 8px 16px; cursor: pointer; border-radius: 4px; }
  .js_ipConfig_confirmBtn, .plain_confirm { background: #1e3a5f; color: #fff; }
</style></head>
<body>
  <div id="_hmt_click">
    <div class="frame_nav">
      <span class="frame_nav_item_title">应用管理</span>
      <span class="frame_nav_item_title">通讯录</span>
      <span class="frame_nav_item_title">我的企业</span>
    </div>
    <div class="index_colLeft"><div class="index_greeting">欢迎回来</div></div>
    <div id="app_root"></div>
  </div>
  <script>
  (function () {
    var root = document.getElementById('app_root');
    var nameStyle = "__APP_NAME_STYLE__";
    var dialogMode = "__DIALOG_MODE__";
    var taEnableDelayMs = parseFloat("__TA_ENABLE_DELAY__") || 0;
    var secondaryConfirm = __SECONDARY_CONFIRM__;
    var hintClass = "__HINT_CLASS__";
    var hintText = __HINT_TEXT__;
    var confirmMode = "__CONFIRM_MODE__";
    var nativeConfirm = __NATIVE_CONFIRM__;
    var showCaptcha = __SHOW_CAPTCHA__;
    var showReceiveMsg = __SHOW_RECEIVE_MSG__;
    function esc(s) {
      return String(s == null ? '' : s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }
    var hash = location.hash || '';
    var m = hash.match(/modApiApp\\/(\\d+)/);
    if (!m) {
      // 应用管理列表页（#/apps 或 #apps）：页面自身请求应用清单接口
      if (hash === '' || hash === '#' || /^#\\/?apps\\/?$/.test(hash)) {
        fetch('/wework_admin/api/apps', { credentials: 'include' })
          .then(function (r) { return r.json(); })
          .then(function (d) {
            var apps = (d && d.data && d.data.openapi_apps) || [];
            root.innerHTML = '<div class="app_list">' + apps.map(function (a) {
              return '<div class="app_index_item"><div class="app_index_item_title">' +
                esc(a.name || '') + '</div></div>';
            }).join('') + '</div>';
          })
          .catch(function () {});
      }
      return;
    }
    var appId = m[1];
    fetch('/wework_admin/api/app?id=' + encodeURIComponent(appId), { credentials: 'include' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d.ok) {
          root.innerHTML = '<div class="empty_tip">应用不存在</div>';
          return;
        }
        var nameHtml = '';
        if (d.name) {
          if (nameStyle === 'selector') {
            var nameEl = document.createElement('h2');
            nameEl.className = 'app_name';
            nameEl.textContent = d.name;
            nameHtml = nameEl.outerHTML;
          } else if (nameStyle === 'label') {
            nameHtml = '<div class="form_row"><label for="app-name-input">应用名称</label>' +
              '<input id="app-name-input" value="' + esc(d.name) + '"></div>';
          } else if (nameStyle === 'title') {
            document.title = d.name + ' - 企业微信';
          }
        }
        var taClass = dialogMode === 'legacy' ? 'plain_ip_textarea' : 'js_ipConfig_textarea';
        var taReadonly = (dialogMode === 'readonly' || dialogMode === 'readonly_clear') ? ' readonly' : '';
        var confirmHtml = '';
        if (dialogMode !== 'no_confirm') {
          confirmHtml = dialogMode === 'legacy'
            ? '<button type="button" class="plain_confirm">确定</button>'
            : '<a href="javascript:;" class="js_ipConfig_confirmBtn">确定</a>';
        }
        var cancelHtml = dialogMode === 'legacy'
          ? '<button type="button" class="plain_cancel">取消</button>'
          : '<a href="javascript:;" class="js_ipConfig_cancelBtn">取消</a>';
        root.innerHTML =
          nameHtml +
          '<div class="js_show_ipConfig_dialog">' +
            '<div class="_mod_card">' +
              '<span class="mod_card_title">企业可信IP</span>' +
              '<a href="javascript:;" class="_mod_card_operationLink">配置</a>' +
            '</div>' +
            '<div class="ip_config_dialog" style="display:none">' +
              '<div class="dialog_title">配置企业可信IP</div>' +
              '<textarea class="' + taClass + '"' + taReadonly + '></textarea>' +
              '<div class="error_tip" style="display:none"></div>' +
              '<div>' +
                cancelHtml +
                confirmHtml +
              '</div>' +
            '</div>' +
            '<div id="ip_hint" class="' + hintClass + '" style="display:none;position:fixed;top:16px;left:16px;z-index:9999"></div>' +
            (showReceiveMsg
              ? '<div class="receive_msg_notice">接收消息未配置，请先设置API接收（URL / Token / EncodingAESKey）</div>'
              : '') +
          '</div>';
        var link = root.querySelector('._mod_card_operationLink');
        var dialog = root.querySelector('.ip_config_dialog');
        var ta = root.querySelector('.ip_config_dialog textarea');
        var err = root.querySelector('.error_tip');
        var cancelBtn = root.querySelector('.js_ipConfig_cancelBtn, .plain_cancel');
        var confirmBtn = root.querySelector('.js_ipConfig_confirmBtn, .plain_confirm');
        var hintEl = root.querySelector('#ip_hint');
        if (dialogMode === 'readonly_clear') {
          // 模拟受控组件拒绝写入：任何输入事件后都把值清空
          ta.addEventListener('input', function () { ta.value = ''; });
        }
        if (confirmMode === 'keyboard_edit') {
          // 只有真实键盘输入（input 事件）后才认作可保存
          ta.addEventListener('input', function () { ta.__kbTouched = true; });
        }
        link.addEventListener('click', function () {
          fetch('/wework_admin/api/app/trusted_ips?id=' + encodeURIComponent(appId), { credentials: 'include' })
            .then(function (r) { return r.json(); })
            .then(function (d) {
              ta.value = (d.ips || []).join('\\n');
              err.style.display = 'none';
              ta.disabled = false;
              if (hintEl) hintEl.style.display = 'none';
              var closeFirst = dialogMode === 'close_first' && !window.__closeFirstDone;
              if (closeFirst) {
                // 模拟弹窗打开后立刻关闭/重渲染（新应用未初始化可信 IP 时的异常状态）
                window.__closeFirstDone = true;
                ta.disabled = true;
                dialog.style.display = 'block';
                setTimeout(function () {
                  dialog.style.display = 'none';
                  ta.disabled = false;
                }, 250);
                return;
              }
              dialog.style.display = 'block';
              if (dialogMode === 'covered' && !document.querySelector('.modal_mask')) {
                // 模拟透明遮罩盖住弹窗（Playwright 点击会被拦截，命中检测会落到遮罩上）
                var mask = document.createElement('div');
                mask.className = 'modal_mask';
                mask.style.cssText = 'position:fixed;inset:0;z-index:9998;background:rgba(0,0,0,0.01)';
                document.body.appendChild(mask);
              }
              if (taEnableDelayMs > 0) {
                // 可见但暂不可编辑（初始化慢），稍后才允许编辑
                ta.disabled = true;
                setTimeout(function () { ta.disabled = false; }, taEnableDelayMs);
              }
            });
        });
        if (cancelBtn) cancelBtn.addEventListener('click', function () {
          dialog.style.display = 'none';
        });
        function doSave() {
          fetch('/wework_admin/api/app/trusted_ips', {
            method: 'POST', credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: appId, text: ta.value })
          }).then(function (r) { return r.json(); }).then(function (d) {
            if (d.ok && d.close !== false) {
              dialog.style.display = 'none';
            } else if (d.ok === false) {
              err.textContent = d.message || '保存失败';
              err.style.display = 'block';
              ta.disabled = false;
            } else if (typeof d.errcode !== 'undefined' && d.errcode !== 0) {
              // 接口报 errcode 但页面不展示错误提示（模拟提示未出现）
            }
            // d.ok === undefined 且无 errcode，或 ok 且 close === false：保持弹窗打开 + disabled
          }).catch(function () {
            err.textContent = '网络错误';
            err.style.display = 'block';
            ta.disabled = false;
          });
        }
        if (confirmBtn) confirmBtn.addEventListener('keydown', function (e) {
          if (e.key === 'Enter' && confirmMode === 'enter_only') {
            e.preventDefault();
            doSave();
          }
        });
        if (confirmBtn) confirmBtn.addEventListener('click', function () {
          if (nativeConfirm && !window.confirm('确认保存可信 IP 修改吗？')) return;
          if (showCaptcha) {
            // 模拟点击确定后出现企业微信安全验证（验证码面板 + 验证 iframe），不会发保存请求
            ta.disabled = true;
            var panel = document.createElement('div');
            panel.className = 'receive_captcha_panel';
            panel.innerHTML =
              '<div class="panel_title">安全验证：请输入短信验证码</div>' +
              '<input class="js_captcha_input" />' +
              '<button class="confirm_btn" type="button">确定</button>';
            document.body.appendChild(panel);
            var vf = document.createElement('iframe');
            vf.src = '/empty_frame';
            vf.className = 'verify_frame';
            vf.style.cssText = 'width:120px;height:60px;display:block';
            document.body.appendChild(vf);
            return;
          }
          if (confirmMode === 'keyboard_edit') {
            if (!ta.__kbTouched) return;
            doSave();
            return;
          }
          // 点击确定后编辑框先变 disabled（保存/校验/二次确认期间），直到响应回来或报错
          ta.disabled = true;
          if (hintEl && hintText) {
            hintEl.textContent = hintText;
            hintEl.style.display = 'block';
          }
          if (confirmMode === 'no_request') return;
          if (confirmMode === 'retry_click' && !window.__retryClicked) {
            window.__retryClicked = true;
            return;
          }
          if (confirmMode === 'enter_only') return;
          if (secondaryConfirm) {
            // 模拟点击确定后出现二次确认/安全验证弹窗（配置弹窗之外的可见 dialog）
            var sec = document.createElement('div');
            sec.className = 'weui_desktop_dialog';
            sec.innerHTML =
              '<div class="dialog_text">为保障账号安全，请确认是否继续修改可信 IP</div>' +
              '<div class="dialog_ft">' +
                '<a href="javascript:;" class="weui_btn weui_btn_primary">确定</a>' +
                '<a href="javascript:;" class="weui_btn weui_btn_default">取消</a>' +
              '</div>';
            document.body.appendChild(sec);
            sec.querySelector('.weui_btn_primary').addEventListener('click', function () {
              sec.remove();
              doSave();
            });
            sec.querySelector('.weui_btn_default').addEventListener('click', function () {
              sec.remove();
              ta.disabled = false;
            });
            return;
          }
          doSave();
        });
      });
  })();
  </script>
</body></html>
"""


def frame_html_with_delay(delay_ms: float) -> str:
    """delay_ms > 0 时把 frame 页主体包进 display:none 容器，延迟后才显示（模拟慢渲染 SPA）。"""
    if delay_ms <= 0:
        return FRAME_PAGE_HTML
    wrapped = FRAME_PAGE_HTML.replace(
        "<body>", '<body><div id="frame-root" style="display:none">', 1
    )
    reveal = (
        '</div><script>setTimeout(function(){var el=document.getElementById("frame-root");'
        'if(el){el.style.display="block";}}, '
        + f"{float(delay_ms):g}"
        + ");</script></body>"
    )
    return wrapped.replace("</body>", reveal, 1)


if __name__ == "__main__":
    import sys

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    srv = MockWecomServer(port=port).start()
    print(f"mock wecom admin: {srv.origin}")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.close()
