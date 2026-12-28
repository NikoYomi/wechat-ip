"""后台调度：定时检测公网 IP / 自动更新可信 IP / 定时保活会话。"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from .config import Settings
from .db import Database
from .event_cleanup import (
    EventCleanupSettings,
    load_event_cleanup_settings,
    scope_label,
    validate_cleanup_scope,
    validate_event_cleanup_patch,
)
from .ip_service import IpDetection, IpDetector, ips_changed
from .wecom import (
    SessionCheckInconclusive,
    SessionExpiredError,
    UpdateResult,
    classify_update_failure,
    scrub_message,
)

logger = logging.getLogger(__name__)

MIN_INTERVAL = 30
MAX_INTERVAL = 3600


class BusyError(Exception):
    """已有检测/更新任务在执行。"""


def short_source(url: str | None) -> str:
    if not url:
        return "未知来源"
    try:
        host = urlparse(url).hostname
    except ValueError:
        host = None
    return host or url


class Scheduler:
    def __init__(
        self,
        db: Database,
        detector: IpDetector,
        automation,
        settings: Settings,
        now: Callable[[], float] = time.time,
        cleanup_interval_seconds: float | None = None,
    ) -> None:
        self.db = db
        self.detector = detector
        self.automation = automation
        self.settings = settings
        self.now = now
        # 仅供测试注入：覆盖自动清理间隔（秒）；生产环境按设置的天数计算
        self._cleanup_interval_seconds = cleanup_interval_seconds

        self._run_lock = asyncio.Lock()
        self._running = False
        self._ip_task: asyncio.Task | None = None
        self._keepalive_task: asyncio.Task | None = None
        self._cleanup_task: asyncio.Task | None = None
        self._wake_ip = asyncio.Event()
        self._wake_keepalive = asyncio.Event()
        self._wake_cleanup = asyncio.Event()
        self.next_ip_check_at: float | None = None
        self.next_keepalive_at: float | None = None
        self.next_event_cleanup_at: float | None = None
        self._cleanup_next_run: float | None = None
        self.event_cleanup: EventCleanupSettings = load_event_cleanup_settings(db)
        # 会话失效（未登录/过期/更新时被重定向登录页）时的回调，由通知模块挂载
        self.on_session_invalid: Callable[[], Any] | None = None
        # IP 变化且更新流程结束后的回调（通知模块据此推送「IP 已变化并更新完成」）
        self.on_ip_updated: Callable[[dict[str, Any]], Any] | None = None
        # 更新结束后任一应用以「需要用户手动配置」类原因失败时的回调（通知模块推送配置提醒）
        self.on_user_config_required: Callable[[list[dict[str, Any]]], Any] | None = None

        self.ip_check_interval = settings.ip_check_interval
        self.keepalive_interval = settings.keepalive_interval
        self.auto_update = settings.auto_update
        overrides = db.get_kv("settings") or {}
        if isinstance(overrides, dict):
            self._apply_overrides(overrides)

    # ---------- 设置 ----------
    def _apply_overrides(self, overrides: dict) -> None:
        value = overrides.get("ip_check_interval")
        if isinstance(value, int) and not isinstance(value, bool) and MIN_INTERVAL <= value <= MAX_INTERVAL:
            self.ip_check_interval = value
        value = overrides.get("keepalive_interval")
        if isinstance(value, int) and not isinstance(value, bool) and MIN_INTERVAL <= value <= MAX_INTERVAL:
            self.keepalive_interval = value
        value = overrides.get("auto_update")
        if isinstance(value, bool):
            self.auto_update = value

    def effective_settings(self) -> dict:
        return {
            "ip_check_interval": self.ip_check_interval,
            "keepalive_interval": self.keepalive_interval,
            "auto_update": self.auto_update,
            "trusted_ip_limit": self.settings.trusted_ip_limit,
        }

    def apply_settings(self, patch: dict) -> dict:
        overrides = self.db.get_kv("settings")
        if not isinstance(overrides, dict):
            overrides = {}
        new_overrides = dict(overrides)
        for key, value in patch.items():
            if key == "auto_update":
                if not isinstance(value, bool):
                    raise ValueError("自动更新开关必须是布尔值")
                new_overrides[key] = value
            elif key in ("ip_check_interval", "keepalive_interval"):
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ValueError("间隔必须为整数秒")
                if not MIN_INTERVAL <= value <= MAX_INTERVAL:
                    raise ValueError(
                        f"间隔需在 {MIN_INTERVAL}–{MAX_INTERVAL} 秒之间（当前填写 {value} 秒）"
                    )
                new_overrides[key] = value
            else:
                raise ValueError(f"未知的设置项：{key}")
        self.db.set_kv("settings", new_overrides)
        self._apply_overrides(new_overrides)
        self._wake_ip.set()
        self._wake_keepalive.set()
        self.db.add_event("info", "system", "设置已更新，新的定时间隔已生效", ts=self.now())
        return self.effective_settings()

    # ---------- 事件日志自动清理 ----------
    def _cleanup_interval(self) -> float:
        if self._cleanup_interval_seconds is not None:
            return max(0.05, float(self._cleanup_interval_seconds))
        return self.event_cleanup.interval_days * 86400

    def event_cleanup_settings(self) -> dict:
        return self.event_cleanup.to_dict()

    def apply_event_cleanup_settings(self, patch: dict) -> dict:
        """校验并保存自动清理设置（kv 表 event_cleanup），重启/升级后保持。"""
        next_settings = validate_event_cleanup_patch(self.event_cleanup, patch)
        self.db.set_kv("event_cleanup", next_settings.to_dict())
        self.event_cleanup = next_settings
        self._cleanup_next_run = None
        self._wake_cleanup.set()
        state = "已开启" if next_settings.enabled else "已关闭"
        self.db.add_event(
            "info",
            "system",
            f"自动清理日志设置已更新：{state}，每 {next_settings.interval_days} 天，"
            f"范围：{scope_label(next_settings.scope)}",
            ts=self.now(),
        )
        return self.event_cleanup.to_dict()

    def run_event_cleanup(self, *, auto: bool = False, scope: str | None = None) -> dict:
        """按范围清理日志并记录一条事件（auto=True 为定时任务触发）。"""
        target = validate_cleanup_scope(self.event_cleanup.scope if scope is None else scope)
        deleted = self.db.delete_events(target)
        prefix = "已自动清理" if auto else "已清理"
        message = f"{prefix} {deleted} 条日志（范围：{scope_label(target)}）"
        self.db.add_event("info", "system", message, ts=self.now())
        return {"ok": True, "deleted": deleted, "scope": target, "message": message}

    # ---------- 生命周期 ----------
    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def busy(self) -> bool:
        return self._run_lock.locked()

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._wake_ip.clear()
        self._wake_keepalive.clear()
        self._wake_cleanup.clear()
        self._ip_task = asyncio.create_task(self._ip_loop())
        self._keepalive_task = asyncio.create_task(self._keepalive_loop())
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def stop(self) -> None:
        self._running = False
        tasks = [
            t for t in (self._ip_task, self._keepalive_task, self._cleanup_task) if t is not None
        ]
        self._ip_task = None
        self._keepalive_task = None
        self._cleanup_task = None
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self.next_ip_check_at = None
        self.next_keepalive_at = None
        self.next_event_cleanup_at = None
        self._cleanup_next_run = None

    async def _ip_loop(self) -> None:
        next_run = self.now()
        while self._running:
            self.next_ip_check_at = next_run
            delay = max(0.0, next_run - self.now())
            try:
                if delay > 0:
                    await asyncio.wait_for(self._wake_ip.wait(), timeout=delay)
                else:
                    await asyncio.sleep(0)
            except asyncio.TimeoutError:
                pass
            if not self._running:
                break
            woken = self._wake_ip.is_set()
            self._wake_ip.clear()
            if woken and self.now() < next_run - 0.05:
                # 设置变更/手动唤醒：按新间隔重新计时
                next_run = self.now() + self.ip_check_interval
                continue
            if self.now() < next_run - 0.05:
                continue
            try:
                await self.run_ip_check()
            except BusyError:
                pass
            except Exception as exc:  # noqa: BLE001 - 循环不能因单次异常退出
                logger.warning("定时 IP 检测异常: %s", scrub_message(str(exc), 150))
            next_run = self.now() + self.ip_check_interval

    async def _keepalive_loop(self) -> None:
        next_run = self.now() + self.keepalive_interval
        while self._running:
            self.next_keepalive_at = next_run
            delay = max(0.0, next_run - self.now())
            try:
                if delay > 0:
                    await asyncio.wait_for(self._wake_keepalive.wait(), timeout=delay)
                else:
                    await asyncio.sleep(0)
            except asyncio.TimeoutError:
                pass
            if not self._running:
                break
            woken = self._wake_keepalive.is_set()
            self._wake_keepalive.clear()
            if woken and self.now() < next_run - 0.05:
                next_run = self.now() + self.keepalive_interval
                continue
            if self.now() < next_run - 0.05:
                continue
            try:
                await self.run_keepalive()
            except Exception as exc:  # noqa: BLE001
                logger.warning("定时保活异常: %s", scrub_message(str(exc), 150))
            next_run = self.now() + self.keepalive_interval

    async def _cleanup_loop(self) -> None:
        """按设置的天数定期清理事件日志（关闭时等待设置变更唤醒）。"""
        while self._running:
            settings = self.event_cleanup
            if not settings.enabled:
                self.next_event_cleanup_at = None
                self._cleanup_next_run = None
                await self._wake_cleanup.wait()
                self._wake_cleanup.clear()
                continue
            next_run = self._cleanup_next_run
            if next_run is None:
                next_run = self.now() + self._cleanup_interval()
                self._cleanup_next_run = next_run
            self.next_event_cleanup_at = next_run
            delay = max(0.0, next_run - self.now())
            try:
                if delay > 0:
                    await asyncio.wait_for(self._wake_cleanup.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
            if not self._running:
                break
            woken = self._wake_cleanup.is_set()
            self._wake_cleanup.clear()
            if woken:
                # 设置已更新：按新设置重新计时
                self._cleanup_next_run = None
                continue
            if self.now() < next_run - 0.05:
                continue
            try:
                self.run_event_cleanup(auto=True)
            except Exception as exc:  # noqa: BLE001 - 循环不能因单次异常退出
                logger.warning("定时清理日志异常: %s", scrub_message(str(exc), 150))
            self._cleanup_next_run = self.now() + self._cleanup_interval()

    # ---------- 任务 ----------
    async def _acquire(self) -> None:
        if self._run_lock.locked():
            raise BusyError("已有任务正在执行，请稍后再试")
        await self._run_lock.acquire()

    async def _fire_session_invalid(self) -> None:
        """通知已挂载的回调（登录失效通知）；回调异常不影响主流程。"""
        hook = self.on_session_invalid
        if hook is None:
            return
        try:
            await hook()
        except Exception as exc:  # noqa: BLE001
            logger.warning("登录失效回调异常: %s", scrub_message(str(exc), 150))

    async def _fire_ip_updated(self, info: dict[str, Any]) -> None:
        """IP 变化并更新完成后的回调（通知模块推送）；回调异常不影响更新结果。"""
        hook = self.on_ip_updated
        if hook is None:
            return
        try:
            result = hook(info)
            if inspect.isawaitable(result):
                await result
        except Exception as exc:  # noqa: BLE001
            logger.warning("IP 更新通知回调异常: %s", scrub_message(str(exc), 150))

    async def _fire_user_config_required(self, results: list[dict[str, Any]]) -> None:
        """把更新结果交给通知模块：对「需要用户配置」类失败按应用+类别节流推送提醒。

        每轮都回调（即使没有这类失败），通知模块据此在成功/原因变化后重置节流标记。
        """
        hook = self.on_user_config_required
        if hook is None or not results:
            return
        try:
            result = hook([dict(r) for r in results])
            if inspect.isawaitable(result):
                await result
        except Exception as exc:  # noqa: BLE001
            logger.warning("配置提醒通知回调异常: %s", scrub_message(str(exc), 150))

    async def _notify_ip_update_if_needed(
        self, *, changed: bool, previous_ip: str, ip_text: str, results: list[dict]
    ) -> None:
        """IP 确实发生变化且至少一个应用更新成功时才触发通知钩子。"""
        if not changed or not results:
            return
        if not any(isinstance(r, dict) and r.get("ok") for r in results):
            return
        await self._fire_ip_updated(
            {
                "old_ip": previous_ip,
                "new_ip": ip_text,
                "changed": True,
                "results": [dict(r) for r in results],
            }
        )

    async def _detect_and_store(self) -> tuple[IpDetection | None, dict]:
        ts = self.now()
        failure_reason = ""
        try:
            detection = await self.detector.detect()
        except Exception as exc:  # noqa: BLE001 - 检测器异常按失败处理
            detection = IpDetection(ok=False, attempts=[])
            failure_reason = scrub_message(str(exc), 120) or "检测器异常"

        if not detection.ok or not detection.ips:
            error_text = failure_reason or "所有查询源均不可用"
            self.db.set_kv("last_check_at", ts)
            self.db.set_kv("last_check_ok", False)
            self.db.set_kv("last_check_error", error_text)
            msg = f"公网 IP 检测失败：{error_text}（已保留上次结果）"
            self.db.add_event("warning", "ip", msg, ts=ts)
            return None, {
                "ok": False,
                "changed": False,
                "message": msg,
                "ip_text": None,
                "ips": [],
                "source": None,
                "agreement": 0,
                "results": [],
            }

        ip_text = detection.ips_text
        prev_ip = self.db.get_kv("last_ip")
        changed = ip_text != (prev_ip or "")
        self.db.set_kv("last_ip", ip_text)
        self.db.set_kv("last_ip_source", detection.source)
        self.db.set_kv("last_ip_agreement", detection.agreement)
        self.db.set_kv("last_check_at", ts)
        self.db.set_kv("last_check_ok", True)
        self.db.set_kv("last_check_error", None)
        if changed:
            host = short_source(detection.source)
            if detection.agreement > 1:
                agree = f"{detection.agreement} 个来源一致"
            else:
                agree = "仅 1 个来源，未交叉验证"
            self.db.add_event(
                "info", "ip", f"检测到公网 IP：{ip_text}（来源 {host}，{agree}）", ts=ts
            )
        return detection, {
            "ok": True,
            "changed": changed,
            "message": f"检测到公网 IP：{ip_text}",
            "ip_text": ip_text,
            "ips": list(detection.ips),
            "source": detection.source,
            "agreement": detection.agreement,
            "results": [],
        }

    def _needs_sync(self, ips: list[str]) -> bool:
        if not ips:
            return False
        if ips_changed(self.db.get_kv("last_synced_ip"), ips):
            return True
        return self.db.get_kv("last_update_ok") is False

    async def run_ip_check(self, auto_update: bool | None = None) -> dict:
        """检测公网 IP；IP 变化（或上次同步失败）且启用自动更新时同步到所有启用应用。"""
        await self._acquire()
        try:
            previous_ip = str(self.db.get_kv("last_ip") or "")
            detection, payload = await self._detect_and_store()
            if detection is None:
                return payload
            do_auto = self.auto_update if auto_update is None else auto_update
            if (
                do_auto
                and self._needs_sync(detection.ips)
                and self.db.get_kv("session_status") != "expired"
            ):
                enabled_apps = [a for a in self.db.list_apps() if a.enabled]
                if enabled_apps:
                    update_result = await self._run_update_locked(
                        detection.ips,
                        payload["ip_text"],
                        previous_ip=previous_ip,
                        changed=bool(payload["changed"]),
                    )
                    payload["results"] = update_result["results"]
                    payload["session_expired"] = update_result.get("session_expired", False)
                    payload["ok"] = update_result["ok"]
                    payload["message"] = f"{payload['message']}；{update_result['message']}"
            return payload
        finally:
            self._run_lock.release()

    async def run_update_all(self) -> dict:
        """立即检测公网 IP 并更新所有已启用应用的可信 IP。"""
        await self._acquire()
        try:
            previous_ip = str(self.db.get_kv("last_ip") or "")
            detection, payload = await self._detect_and_store()
            if detection is None:
                return payload
            return await self._run_update_locked(
                detection.ips,
                payload["ip_text"],
                previous_ip=previous_ip,
                changed=bool(payload["changed"]),
            )
        finally:
            self._run_lock.release()

    async def _run_update_locked(
        self,
        ips: list[str],
        ip_text: str,
        *,
        previous_ip: str = "",
        changed: bool = False,
    ) -> dict:
        enabled_apps = [a for a in self.db.list_apps() if a.enabled]
        if not enabled_apps:
            ts = self.now()
            msg = "没有已启用的应用，未执行更新"
            self.db.set_kv("last_update_at", ts)
            self.db.set_kv("last_update_ok", False)
            self.db.add_event("warning", "update", msg, ts=ts)
            return {
                "ok": False,
                "message": msg,
                "results": [],
                "session_expired": False,
                "ip_text": ip_text,
                "previous_ip": previous_ip,
                "changed": changed,
            }

        if self.db.get_kv("session_status") == "expired":
            # 已确认登录失效：不必再启动浏览器，等用户重新扫码后自动恢复
            await self._fire_session_invalid()
            return {
                "ok": False,
                "message": "登录已失效，请重新扫码登录",
                "results": [],
                "session_expired": True,
                "ip_text": ip_text,
                "previous_ip": previous_ip,
                "changed": changed,
            }

        if self.automation.session.load() is None:
            ts = self.now()
            msg = "尚未登录企业微信管理后台，请先扫码登录"
            prev = self.db.get_kv("session_status")
            if prev != "none":
                self.db.set_kv("session_status", "none")
                if prev != "expired":
                    self.db.add_event("warning", "update", msg, ts=ts)
            self.db.set_kv("last_update_at", ts)
            self.db.set_kv("last_update_ok", False)
            await self._fire_session_invalid()
            return {
                "ok": False,
                "message": msg,
                "results": [],
                "session_expired": False,
                "ip_text": ip_text,
                "previous_ip": previous_ip,
                "changed": changed,
            }

        results: list[dict] = []
        session_expired = False
        abort_message = ""
        for app in enabled_apps:
            try:
                res = await self.automation.update_app(app.app_id, ips)
            except SessionExpiredError as exc:
                session_expired = True
                abort_message = str(exc) or "登录已失效，请重新扫码登录"
                ts = self.now()
                self.db.set_kv("session_status", "expired")
                self.db.record_app_result(app.app_id, False, abort_message, ts=ts)
                self.db.add_event(
                    "error", "update", f"应用 {app.app_id} 更新失败：{abort_message}", ts=ts
                )
                results.append(
                    {"app_id": app.app_id, "ok": False, "message": abort_message, "changed": False, "category": ""}
                )
                await self._fire_session_invalid()
                break
            except Exception as exc:  # noqa: BLE001 - 单个应用的意外错误不拖垮整轮
                detail = "更新异常：" + scrub_message(str(exc), 200)
                res = UpdateResult(
                    False, detail, category=classify_update_failure(detail)
                )
            ts = self.now()
            self.db.record_app_result(app.app_id, res.ok, res.message, ts=ts)
            results.append(
                {
                    "app_id": app.app_id,
                    "ok": res.ok,
                    "message": res.message,
                    "changed": bool(res.changed),
                    "category": res.category,
                }
            )
            if res.ok:
                self.db.add_event(
                    "success", "update", f"应用 {app.app_id}：{res.message}", ts=ts
                )
            else:
                self.db.add_event(
                    "error", "update", f"应用 {app.app_id} 更新失败：{res.message}", ts=ts
                )

        ts = self.now()
        all_ok = (
            bool(results)
            and all(r["ok"] for r in results)
            and len(results) == len(enabled_apps)
        )
        self.db.set_kv("last_update_at", ts)
        self.db.set_kv("last_update_ok", all_ok)
        if all_ok:
            self.db.set_kv("last_synced_ip", ip_text)
            if len(results) == 1:
                msg = f"可信 IP 已同步到应用 {results[0]['app_id']}：{ip_text}"
            else:
                msg = f"可信 IP 已同步到 {len(results)} 个应用：{ip_text}"
        elif session_expired:
            remaining = len(enabled_apps) - len(results)
            msg = abort_message + (f"（剩余 {remaining} 个应用未更新）" if remaining > 0 else "")
        else:
            failed = [r["app_id"] for r in results if not r["ok"]]
            msg = f"部分应用更新失败：{'、'.join(failed)}" if failed else "未执行更新"
        await self._notify_ip_update_if_needed(
            changed=changed,
            previous_ip=previous_ip,
            ip_text=ip_text,
            results=results,
        )
        await self._fire_user_config_required(results)
        return {
            "ok": all_ok,
            "message": msg,
            "results": results,
            "session_expired": session_expired,
            "ip_text": ip_text,
            "previous_ip": previous_ip,
            "changed": changed,
        }

    async def check_session_for_command(self) -> dict[str, Any]:
        """供企业微信回调「登录」命令使用：立即检查一次 Cookie 是否有效。

        返回 {"status": "valid"|"expired"|"inconclusive"|"busy", "detail": str}。
        与定时保活共用同一互斥锁；不自动触发登录失效通知（由调用方决定推送方式）。
        """
        if self._run_lock.locked():
            return {"status": "busy", "detail": "已有任务正在执行"}
        result: dict[str, Any] = {"status": "expired", "detail": ""}
        async with self._run_lock:
            try:
                ok = await self.automation.keepalive()
            except SessionCheckInconclusive as exc:
                detail = scrub_message(str(exc), 150)
                logger.warning("会话检查未完成: %s", detail)
                result = {"status": "inconclusive", "detail": detail}
            except Exception as exc:  # noqa: BLE001
                detail = scrub_message(str(exc), 150)
                logger.warning("会话检查异常: %s", detail)
                self.db.add_event(
                    "warning", "login", "会话状态检查异常：" + detail, ts=self.now()
                )
                result = {"status": "inconclusive", "detail": detail}
            else:
                if ok:
                    result = {"status": "valid", "detail": ""}
                else:
                    status = str(self.db.get_kv("session_status") or "")
                    result = {
                        "status": "expired",
                        "detail": "尚未登录" if status == "none" else "",
                    }
        return result

    async def run_keepalive(self) -> bool:
        if self._run_lock.locked():
            return False
        result = False
        inconclusive = False
        async with self._run_lock:
            try:
                result = await self.automation.keepalive()
            except SessionCheckInconclusive as exc:
                # 页面加载超时等不确定情况：不判定失效、不触发登录通知（下次保活再试）
                logger.warning("会话保活校验未完成: %s", scrub_message(str(exc), 150))
                inconclusive = True
                result = False
            except Exception as exc:  # noqa: BLE001
                logger.warning("会话保活异常: %s", scrub_message(str(exc), 150))
                self.db.add_event(
                    "warning", "login", "会话保活异常：" + scrub_message(str(exc), 150), ts=self.now()
                )
                inconclusive = True
                result = False
        if not result and not inconclusive:
            await self._fire_session_invalid()
        return result
