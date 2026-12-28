"""HTTP API 路由。"""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, StrictBool, StrictInt, StrictStr

from .app_ids import (
    MAX_BATCH_APPS,
    normalize_app_input,
    parse_app_inputs,
    split_app_input,
)
from .auth import COOKIE_NAME, AuthError
from .db import VALID_LEVELS, DuplicateAppError
from .event_cleanup import validate_cleanup_scope
from .login import LoginFlowError
from .notify import load_notify_config, public_notify_settings
from .scheduler import BusyError

router = APIRouter(prefix="/api")
APP_NAME_MAX_LEN = 64


class AppCreateBody(BaseModel):
    input: str


class AppBatchCreateBody(BaseModel):
    input: str


class AppPatchBody(BaseModel):
    enabled: bool | None = None
    name: str | None = None


class CaptchaBody(BaseModel):
    code: str


class LoginBody(BaseModel):
    username: str
    password: str


class ChangePasswordBody(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str | None = None


class UsernameBody(BaseModel):
    username: str


def _client_ip(request: Request) -> str:
    """客户端 IP：优先取反向代理的 X-Forwarded-For 首项，否则直连地址（仅用于限流）。"""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


def _is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto")
    if proto:
        return proto.split(",", 1)[0].strip().lower() == "https"
    return request.url.scheme == "https"


def _current_token(request: Request) -> str | None:
    return request.cookies.get(COOKIE_NAME)


def _require_session(request: Request) -> tuple[str, str, float]:
    """需要已登录的接口里使用：返回 (token, username, expires_at)，未登录抛 401。"""
    token = _current_token(request)
    auth = getattr(request.app.state, "auth", None)
    info = auth.validate_token(token) if auth is not None else None
    if info is None:
        raise HTTPException(
            status_code=401,
            detail="未登录或登录已过期，请重新登录",
            headers={"WWW-Authenticate": "Cookie"},
        )
    return token or "", info[0], info[1]


class NotifyPatchBody(BaseModel):
    enabled: bool | None = None
    corpid: str | None = None
    agent_id: int | str | None = None
    secret: str | None = None
    touser: str | None = None
    base_url: str | None = None
    callback_token: str | None = None
    callback_aes_key: str | None = None
    notify_on_ip_update: bool | None = None


class SettingsPatchBody(BaseModel):
    ip_check_interval: int | None = None
    keepalive_interval: int | None = None
    auto_update: bool | None = None
    notify: NotifyPatchBody | None = None


class EventCleanupRunBody(BaseModel):
    scope: StrictStr


class EventCleanupSettingsBody(BaseModel):
    enabled: StrictBool | None = None
    interval_days: StrictInt | None = None
    scope: StrictStr | None = None


def _settings_payload(app) -> dict:
    """调度器设置 + 通知设置（通知部分绝不包含 Secret 明文）。"""
    payload = app.state.scheduler.effective_settings()
    settings = app.state.settings
    payload["server"] = {
        "port": settings.port,
        "callback_port": settings.callback_port,
    }
    notify = getattr(app.state, "notify", None)
    if notify is not None:
        payload["notify"] = notify.public_settings()
    else:
        cfg = load_notify_config(app.state.settings, app.state.db)
        payload["notify"] = public_notify_settings(cfg)
    return payload


def build_status(app) -> dict:
    state = app.state
    db = state.db
    scheduler = state.scheduler
    apps = db.list_apps()
    enabled = [a for a in apps if a.enabled]
    return {
        "server_time": time.time(),
        "ip": {
            "current": db.get_kv("last_ip"),
            "check_ok": db.get_kv("last_check_ok"),
            "check_error": db.get_kv("last_check_error"),
            "source": db.get_kv("last_ip_source"),
            "agreement": db.get_kv("last_ip_agreement") or 0,
            "last_check_at": db.get_kv("last_check_at"),
            "next_check_at": scheduler.next_ip_check_at,
            "last_synced_ip": db.get_kv("last_synced_ip"),
            "last_update_at": db.get_kv("last_update_at"),
            "last_update_ok": db.get_kv("last_update_ok"),
        },
        "session": {
            "status": db.get_kv("session_status") or "none",
            "updated_at": db.get_kv("session_updated_at"),
            "checked_at": db.get_kv("session_checked_at"),
            "keepalive_at": db.get_kv("session_keepalive_at"),
            "next_keepalive_at": scheduler.next_keepalive_at,
            "check_error": db.get_kv("session_check_error"),
        },
        "login": state.login.to_public(),
        "scheduler": {"running": scheduler.is_running, "busy": scheduler.busy},
        "settings": _settings_payload(app),
        "apps_summary": {
            "total": len(apps),
            "enabled": len(enabled),
            "ok": sum(1 for a in enabled if a.last_status == "success"),
            "failed": sum(1 for a in enabled if a.last_status == "failed"),
        },
    }


@router.get("/health")
def health() -> dict:
    return {"ok": True}


@router.get("/status")
def status(request: Request) -> dict:
    return build_status(request.app)


# ---------- 应用管理 ----------
@router.get("/apps")
def list_apps(request: Request) -> list[dict]:
    return [a.to_dict() for a in request.app.state.db.list_apps()]


def _schedule_app_name_fetch(app, app_id: str) -> None:
    """新添加应用后排队获取名称（后台串行执行，失败原因写在应用上）。"""
    service = getattr(app.state, "app_names", None)
    if service is None:
        return
    service.schedule([app_id], source="add")


@router.post("/apps", status_code=201)
async def add_app(request: Request, body: AppCreateBody) -> dict:
    try:
        app_id = normalize_app_input(body.input)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db = request.app.state.db
    try:
        record = db.add_app(app_id)
    except DuplicateAppError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.add_event("info", "system", f"已添加应用 {app_id}")
    _schedule_app_name_fetch(request.app, app_id)
    return record.to_dict()


def _format_batch_summary(added: int, skipped: int, invalid: int) -> str:
    parts: list[str] = []
    if added:
        parts.append(f"成功添加 {added} 个应用")
    else:
        parts.append("没有新增应用")
    if skipped:
        parts.append(f"跳过 {skipped} 个重复")
    if invalid:
        parts.append(f"{invalid} 个无效")
    return "，".join(parts)


@router.post("/apps/batch")
async def add_apps_batch(request: Request, body: AppBatchCreateBody) -> dict:
    """批量添加应用：接受逗号/中文逗号/分号/顿号/空格/换行分隔的多个 ID 或应用管理页地址。

    重复（输入内或已存在）自动跳过并逐个报告；无效项逐个报告原因；不会因为一个坏的而全部失败。
    """
    db = request.app.state.db
    tokens = split_app_input(body.input)
    if not tokens:
        raise HTTPException(
            status_code=400,
            detail="请输入至少一个应用 ID 或应用地址（可用逗号、分号、顿号、空格或换行分隔多个）",
        )
    if len(tokens) > MAX_BATCH_APPS:
        raise HTTPException(
            status_code=400,
            detail=f"一次最多添加 {MAX_BATCH_APPS} 个应用（当前输入 {len(tokens)} 个），请分批添加",
        )
    parsed = parse_app_inputs(body.input)
    added: list[dict] = []
    skipped: list[dict] = []
    for app_id in parsed.duplicates:
        skipped.append({"input": app_id, "app_id": app_id, "reason": "输入中重复，已合并"})
    for app_id in parsed.app_ids:
        try:
            record = db.add_app(app_id)
        except DuplicateAppError:
            skipped.append({"input": app_id, "app_id": app_id, "reason": "已在列表中"})
            continue
        added.append(record.to_dict())
        _schedule_app_name_fetch(request.app, app_id)
    invalid = [
        {"input": token, "message": message} for token, message in parsed.invalid
    ]
    summary = _format_batch_summary(len(added), len(skipped), len(invalid))
    if added or skipped or invalid:
        added_ids = "、".join(item["app_id"] for item in added[:20])
        if len(added) > 20:
            added_ids += "…"
        event_message = f"批量添加应用：{summary}"
        if added_ids:
            event_message += f"（{added_ids}）"
        db.add_event(
            "info" if added else "warning", "system", event_message, ts=time.time()
        )
    return {
        "added": added,
        "skipped": skipped,
        "invalid": invalid,
        "summary": summary,
        "counts": {"added": len(added), "skipped": len(skipped), "invalid": len(invalid)},
    }


@router.patch("/apps/{app_id}")
def patch_app(request: Request, app_id: str, body: AppPatchBody) -> dict:
    db = request.app.state.db
    if body.enabled is None and body.name is None:
        raise HTTPException(status_code=400, detail="请提供要修改的字段：enabled 或 name")
    record = db.get_app(app_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"应用 {app_id} 不存在")
    if body.name is not None:
        name = " ".join(str(body.name).split()).strip()
        if len(name) > APP_NAME_MAX_LEN:
            raise HTTPException(
                status_code=400, detail=f"应用名称过长（最多 {APP_NAME_MAX_LEN} 个字符）"
            )
        record = db.set_app_name(app_id, name)
        db.add_event(
            "info",
            "system",
            f"应用 {app_id} 名称已更新为「{name}」" if name else f"已清空应用 {app_id} 的名称",
        )
    if body.enabled is not None:
        record = db.set_app_enabled(app_id, body.enabled)
        db.add_event("info", "system", f"应用 {app_id} 已{'启用' if body.enabled else '停用'}")
    assert record is not None
    return record.to_dict()


@router.post("/apps/fetch-names")
async def fetch_all_app_names(request: Request) -> dict:
    """为所有「名称为空」的应用排队获取名称（手动命名的不处理，不会覆盖）。"""
    db = request.app.state.db
    service = getattr(request.app.state, "app_names", None)
    if service is None:
        raise HTTPException(status_code=503, detail="应用名称获取服务未初始化")
    targets = [a.app_id for a in db.list_apps() if not a.name and a.name_status != "manual"]
    if not targets:
        return {"ok": True, "queued": [], "count": 0, "message": "所有应用都已有名称，无需获取"}
    queued = service.schedule(targets, source="manual", force=True)
    if not queued:
        return {
            "ok": True,
            "queued": [],
            "count": 0,
            "message": "应用名称正在获取中，请稍候…",
        }
    return {
        "ok": True,
        "queued": queued,
        "count": len(queued),
        "message": f"已开始获取 {len(queued)} 个应用的名称，请稍候…",
    }


@router.post("/apps/{app_id}/fetch-name")
async def fetch_one_app_name(request: Request, app_id: str) -> dict:
    """手动为单个应用重新获取名称（已手动命名的不会被自动覆盖）。"""
    db = request.app.state.db
    service = getattr(request.app.state, "app_names", None)
    if service is None:
        raise HTTPException(status_code=503, detail="应用名称获取服务未初始化")
    record = db.get_app(app_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"应用 {app_id} 不存在")
    if record.name_status == "manual":
        raise HTTPException(
            status_code=400,
            detail="该应用已手动命名，自动获取不会覆盖手动名称；如需自动获取请先清空名称",
        )
    queued = service.schedule([app_id], source="manual", force=True)
    if not queued:
        return {"ok": True, "queued": False, "message": "该应用的名称正在获取中，请稍候…"}
    return {"ok": True, "queued": True, "message": "已开始获取应用名称，请稍候…"}


@router.delete("/apps/{app_id}")
def delete_app(request: Request, app_id: str) -> dict:
    db = request.app.state.db
    if not db.delete_app(app_id):
        raise HTTPException(status_code=404, detail=f"应用 {app_id} 不存在")
    db.add_event("info", "system", f"已删除应用 {app_id}")
    return {"ok": True, "message": f"已删除应用 {app_id}"}


# ---------- IP 检测与更新 ----------
@router.post("/ip/check")
async def ip_check(request: Request) -> dict:
    scheduler = request.app.state.scheduler
    try:
        return await scheduler.run_ip_check(auto_update=False)
    except BusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/ip/update")
async def ip_update(request: Request) -> dict:
    scheduler = request.app.state.scheduler
    try:
        return await scheduler.run_update_all()
    except BusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# ---------- 登录与会话 ----------
@router.post("/login/start")
async def login_start(request: Request) -> dict:
    return await request.app.state.login.start()


@router.post("/login/refresh")
async def login_refresh(request: Request) -> dict:
    return await request.app.state.login.refresh()


@router.post("/login/captcha")
async def login_captcha(request: Request, body: CaptchaBody) -> dict:
    try:
        return await request.app.state.login.submit_captcha(body.code)
    except LoginFlowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/login/cancel")
async def login_cancel(request: Request) -> dict:
    return await request.app.state.login.cancel()


@router.post("/logout")
async def logout(request: Request) -> dict:
    state = request.app.state
    notify = getattr(state, "notify", None)
    if notify is not None:
        # 先标记静默并取消通知流程，再清登录与会话，避免退出触发二维码推送
        await notify.handle_logout()
    await state.login.cancel()
    state.automation.clear_session()
    return {"ok": True, "message": "已退出登录，本地会话已清除"}


# ---------- 事件日志 ----------
@router.get("/events")
def list_events(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    level: str | None = Query(default=None),
) -> list[dict]:
    db = request.app.state.db
    effective_level = level if level in VALID_LEVELS else None
    return db.list_events(limit=limit, level=effective_level)


def _event_cleanup_payload(app) -> dict:
    """自动清理设置 + 各范围当前日志条数 + 下次自动清理时间。"""
    scheduler = app.state.scheduler
    db = app.state.db
    return {
        "settings": scheduler.event_cleanup_settings(),
        "counts": {"all": db.count_events("all"), "done": db.count_events("done")},
        "next_cleanup_at": scheduler.next_event_cleanup_at,
    }


@router.get("/events/cleanup")
def get_event_cleanup(request: Request) -> dict:
    return _event_cleanup_payload(request.app)


@router.patch("/events/cleanup")
def patch_event_cleanup(request: Request, body: EventCleanupSettingsBody) -> dict:
    """保存自动清理设置（enabled / interval_days / scope），持久化到数据库。"""
    data = body.model_dump(exclude_none=True)
    if not data:
        raise HTTPException(
            status_code=400, detail="请提供要修改的字段：enabled、interval_days 或 scope"
        )
    try:
        request.app.state.scheduler.apply_event_cleanup_settings(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _event_cleanup_payload(request.app)


@router.post("/events/cleanup")
def run_event_cleanup(request: Request, body: EventCleanupRunBody) -> dict:
    """立即清理日志：scope=all（全部）或 done（已完成，保留 warning / error）。"""
    try:
        scope = validate_cleanup_scope(body.scope)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result = request.app.state.scheduler.run_event_cleanup(auto=False, scope=scope)
    result.update(_event_cleanup_payload(request.app))
    return result


# ---------- 设置 ----------
@router.get("/settings")
def get_settings(request: Request) -> dict:
    return _settings_payload(request.app)


@router.patch("/settings")
async def patch_settings(request: Request, body: SettingsPatchBody) -> dict:
    state = request.app.state
    data = body.model_dump(exclude_none=True)
    notify_patch = data.pop("notify", None)
    if notify_patch and getattr(state, "notify", None) is not None:
        try:
            await state.notify.update_config(notify_patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if data:
        try:
            state.scheduler.apply_settings(data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _settings_payload(request.app)


# ---------- 企业微信回调（公开接口，由回调签名/加解密校验身份） ----------
async def handle_wecom_callback_verify(request: Request):
    callback = getattr(request.app.state, "wecom_callback", None)
    if callback is None:
        return PlainTextResponse("forbidden", status_code=403)
    return await callback.handle_verify(request.query_params)


async def handle_wecom_callback_receive(request: Request):
    callback = getattr(request.app.state, "wecom_callback", None)
    if callback is None:
        return PlainTextResponse("forbidden", status_code=403)
    body = await request.body()
    return await callback.handle_message(request.query_params, body)


def _callback_served_on_main(request: Request) -> bool:
    """未启用回调专用端口时主端口继续处理回调；启用后主端口回调返回 404。"""
    settings = getattr(request.app.state, "settings", None)
    return not getattr(settings, "callback_port", None)


@router.get("/wecom/callback", include_in_schema=False)
async def wecom_callback_verify(request: Request):
    if not _callback_served_on_main(request):
        return JSONResponse({"detail": "接口不存在"}, status_code=404)
    return await handle_wecom_callback_verify(request)


@router.post("/wecom/callback", include_in_schema=False)
async def wecom_callback_receive(request: Request):
    if not _callback_served_on_main(request):
        return JSONResponse({"detail": "接口不存在"}, status_code=404)
    return await handle_wecom_callback_receive(request)


@router.post("/settings/notify/test")
async def test_notify(request: Request) -> dict:
    notify = getattr(request.app.state, "notify", None)
    if notify is None:
        raise HTTPException(status_code=400, detail="通知功能未初始化")
    cfg = notify.config()
    if not cfg.configured:
        raise HTTPException(
            status_code=400,
            detail="请先填写并保存：" + "、".join(cfg.missing_fields()) + " 后再发送测试消息",
        )
    return await notify.test_notify()


# ---------- 登录鉴权 ----------
@router.get("/auth/me")
def auth_me(request: Request) -> dict:
    """当前登录状态（公开接口，未登录返回 authenticated=false 而不是 401）。"""
    token = _current_token(request)
    auth = getattr(request.app.state, "auth", None)
    info = auth.validate_token(token) if auth is not None else None
    if info is None:
        return {"authenticated": False, "username": None, "expires_at": None}
    return {"authenticated": True, "username": info[0], "expires_at": info[1]}


@router.post("/auth/login")
def auth_login(request: Request, response: Response, body: LoginBody) -> dict:
    state = request.app.state
    auth = state.auth
    ip = _client_ip(request)
    result = auth.login(body.username, body.password, ip)
    if not result.ok:
        if result.retry_after:
            raise HTTPException(
                status_code=429,
                detail=result.error or "登录失败次数过多，请稍后再试",
                headers={"Retry-After": str(result.retry_after)},
            )
        state.db.add_event(
            "warning", "login", "管理员登录失败：用户名或密码错误", ts=time.time()
        )
        raise HTTPException(status_code=401, detail=result.error or "用户名或密码错误")
    # Cookie：HttpOnly + SameSite=Lax + Path=/；HTTP 内网部署不强制 Secure，
    # 检测到 HTTPS（直连或反代 X-Forwarded-Proto=https）时才加 Secure。
    response.set_cookie(
        key=COOKIE_NAME,
        value=result.token or "",
        max_age=state.settings.session_ttl,
        httponly=True,
        samesite="lax",
        path="/",
        secure=_is_https_request(request),
    )
    state.db.add_event(
        "success", "login", f"管理员 {result.username} 登录成功", ts=time.time()
    )
    # 注意：token 只通过 Set-Cookie 下发，不出现在 JSON 响应体里
    return {"ok": True, "username": result.username, "expires_at": result.expires_at}


@router.post("/auth/logout")
def auth_logout(request: Request, response: Response) -> dict:
    state = request.app.state
    token = _current_token(request)
    auth = getattr(state, "auth", None)
    removed = auth.logout(token) if auth is not None else False
    response.delete_cookie(
        COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
    )
    if removed:
        state.db.add_event("info", "login", "管理员已退出登录（网页会话）", ts=time.time())
    return {"ok": True}


@router.post("/auth/username")
def auth_change_username(request: Request, body: UsernameBody) -> dict:
    state = request.app.state
    _require_session(request)
    try:
        old, new = state.auth.rename_username(body.username)
    except AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if old != new:
        state.db.add_event(
            "success",
            "login",
            f"管理员 {old} 修改了登录用户名为 {new}",
            ts=time.time(),
        )
    return {
        "ok": True,
        "username": new,
        "message": "用户名已修改，下次登录请使用新用户名",
    }


@router.post("/auth/password")
def auth_change_password(request: Request, body: ChangePasswordBody) -> dict:
    state = request.app.state
    token, username, _ = _require_session(request)
    try:
        revoked = state.auth.change_password(
            body.current_password,
            body.new_password,
            body.confirm_password,
            keep_token=token,
        )
    except AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state.db.add_event(
        "success",
        "login",
        f"管理员 {username} 修改了登录密码（其它 {revoked} 个会话已失效）",
        ts=time.time(),
    )
    return {
        "ok": True,
        "message": "密码已修改，当前会话保持登录，其它已登录会话已失效",
        "revoked_sessions": revoked,
    }


# ---------- 版本检查 ----------
@router.get("/version")
async def version_info(request: Request, force: int = Query(default=0)) -> dict:
    checker = getattr(request.app.state, "version_checker", None)
    if checker is None:
        from .version import VersionChecker

        checker = VersionChecker()
        request.app.state.version_checker = checker
    info = await checker.check(force=bool(force))
    return info.to_dict()
