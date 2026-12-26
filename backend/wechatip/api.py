"""HTTP API 路由。"""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from .app_ids import normalize_app_input
from .db import VALID_LEVELS, DuplicateAppError
from .login import LoginFlowError
from .notify import load_notify_config, public_notify_settings
from .scheduler import BusyError

router = APIRouter(prefix="/api")


class AppCreateBody(BaseModel):
    input: str


class AppPatchBody(BaseModel):
    enabled: bool


class CaptchaBody(BaseModel):
    code: str


class NotifyPatchBody(BaseModel):
    enabled: bool | None = None
    corpid: str | None = None
    agent_id: int | str | None = None
    secret: str | None = None
    touser: str | None = None
    base_url: str | None = None


class SettingsPatchBody(BaseModel):
    ip_check_interval: int | None = None
    keepalive_interval: int | None = None
    auto_update: bool | None = None
    notify: NotifyPatchBody | None = None


def _settings_payload(app) -> dict:
    """调度器设置 + 通知设置（通知部分绝不包含 Secret 明文）。"""
    payload = app.state.scheduler.effective_settings()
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


@router.post("/apps", status_code=201)
def add_app(request: Request, body: AppCreateBody) -> dict:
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
    return record.to_dict()


@router.patch("/apps/{app_id}")
def patch_app(request: Request, app_id: str, body: AppPatchBody) -> dict:
    db = request.app.state.db
    record = db.set_app_enabled(app_id, body.enabled)
    if record is None:
        raise HTTPException(status_code=404, detail=f"应用 {app_id} 不存在")
    db.add_event("info", "system", f"应用 {app_id} 已{'启用' if body.enabled else '停用'}")
    return record.to_dict()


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
