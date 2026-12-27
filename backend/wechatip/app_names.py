"""应用名称后台获取服务：串行、限速、可诊断，自动回填已有应用 + 手动重新获取。

- 新添加应用、服务启动（有会话文件且未失效）、扫码登录成功后，自动为「名称为空」的
  应用排队获取名称；也可通过接口手动触发单个/全部重新获取。
- 同一时间只跑一批（串行），逐应用之间留间隔，避免弱性能 NAS（J1900）被多个页面压垮；
  如果调度器正在执行 IP 更新/保活，先等它空闲再开始。
- 手动命名的应用（name_status='manual'）永远不会被自动获取覆盖。
- 失败时把简短中文原因写入 apps.name_message（未登录 / 登录失效 / 超时 / 页面已改版 /
  应用不存在或无权限），同类失败只在原因变化时记一条事件，不刷屏。
- 获取到名称写入后记一条事件「已自动获取应用 <id> 的名称：<name>」。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from .db import AppRecord, Database
from .session import SessionStore
from .wecom import (
    APP_NAME_NOT_FOUND_REASON,
    AppNameOutcome,
    clean_app_name,
    scrub_message,
)

logger = logging.getLogger(__name__)


class AppNameService:
    def __init__(
        self,
        db: Database,
        session: SessionStore,
        automation: Any,
        *,
        delay: float = 1.0,
        busy_check: Callable[[], bool] | None = None,
        busy_wait: float = 120.0,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.db = db
        self.session = session
        self.automation = automation
        self.delay = max(0.0, float(delay))
        self.busy_check = busy_check
        self.busy_wait = max(0.0, float(busy_wait))
        self.now = now
        self._pending: set[str] = set()
        self._active: set[str] = set()
        self._task: asyncio.Task[None] | None = None

    # ---------- 状态 ----------
    @property
    def busy(self) -> bool:
        return bool(self._pending or self._active or (self._task is not None and not self._task.done()))

    def _has_fetcher(self) -> bool:
        return callable(getattr(self.automation, "fetch_app_names", None)) or callable(
            getattr(self.automation, "fetch_app_name", None)
        )

    # ---------- 排队 ----------
    def schedule(
        self,
        app_ids: list[str] | None = None,
        *,
        source: str = "auto",
        force: bool = False,
    ) -> list[str]:
        """把应用加入名称获取队列（同步、不阻塞），返回本次实际排队的应用 ID。

        source:
        - "add"：新添加的应用（名称为空）；
        - "startup" / "login"：启动/登录成功后回填所有名称为空的应用（含之前失败的）；
        - "manual"：手动「获取名称 / 重新获取」（force=True，可刷新自动获取的名称）；
        - "auto"：其它自动触发（跳过已失败过的应用，避免反复重试）。
        """
        apps: dict[str, AppRecord] = {a.app_id: a for a in self.db.list_apps()}
        if app_ids is None:
            candidates = list(apps.keys())
        else:
            candidates = [str(item or "").strip() for item in app_ids]
        queued: list[str] = []
        for app_id in dict.fromkeys(candidates):
            if not app_id:
                continue
            record = apps.get(app_id)
            if record is None:
                continue
            if record.name_status == "manual":
                continue
            if app_id in self._pending or app_id in self._active:
                continue
            if not force:
                if record.name and source in ("startup", "login", "auto"):
                    # 自动回填只处理「名称为空」的应用；已有自动名称的需手动「重新获取」
                    continue
                if source == "auto" and record.name_status == "failed":
                    continue
            if self.db.mark_app_name_pending(app_id) is None:
                continue
            self._pending.add(app_id)
            queued.append(app_id)
        if queued:
            self._ensure_worker()
        return queued

    def _ensure_worker(self) -> None:
        if self._task is not None and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._task = loop.create_task(self._worker())

    async def _worker(self) -> None:
        try:
            while self._pending:
                ids = sorted(self._pending)
                self._pending.clear()
                self._active.update(ids)
                try:
                    await self._run_batch(ids)
                finally:
                    self._active.difference_update(ids)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 后台循环不能因单次异常退出
            logger.warning("应用名称获取任务异常: %s", scrub_message(str(exc), 150))
        finally:
            self._task = None
            if self._pending:
                self._ensure_worker()

    async def wait_idle(self, timeout: float = 15.0) -> None:
        """等待当前队列与正在执行的批次完成（测试与关停时使用）。"""
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            task = self._task
            if task is not None and not task.done():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=min(remaining, 0.2))
                except asyncio.TimeoutError:
                    pass
                except Exception:  # noqa: BLE001 - 任务自身异常已记录
                    pass
                continue
            if not self._pending:
                return
            if time.monotonic() >= deadline:
                return
            await asyncio.sleep(0.01)

    async def shutdown(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._pending.clear()
        self._active.clear()

    # ---------- 执行 ----------
    async def _wait_until_not_busy(self) -> None:
        if self.busy_check is None:
            return
        deadline = time.monotonic() + self.busy_wait
        while time.monotonic() < deadline:
            try:
                if not self.busy_check():
                    return
            except Exception:  # noqa: BLE001 - 忙闲检查失败不阻塞名称获取
                return
            await asyncio.sleep(0.5)

    async def _run_batch(self, ids: list[str]) -> None:
        apps = {a.app_id: a for a in self.db.list_apps()}
        ids = [app_id for app_id in ids if app_id in apps and apps[app_id].name_status != "manual"]
        if not ids:
            return
        if not self._has_fetcher():
            outcomes = {
                app_id: AppNameOutcome(status="error", reason="当前版本不支持自动获取应用名称")
                for app_id in ids
            }
            self._apply_outcomes(ids, apps, outcomes)
            return
        await self._wait_until_not_busy()
        outcomes = await self._fetch_outcomes(ids)
        self._apply_outcomes(ids, apps, outcomes)

    async def _fetch_outcomes(self, ids: list[str]) -> dict[str, AppNameOutcome]:
        fetch_many = getattr(self.automation, "fetch_app_names", None)
        if callable(fetch_many):
            try:
                raw = await fetch_many(ids)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("批量获取应用名称异常: %s", scrub_message(str(exc), 150))
                raw = None
            if isinstance(raw, dict):
                return {app_id: self._normalize_outcome(raw.get(app_id)) for app_id in ids}
        # 兼容只实现 fetch_app_name 的替身/旧自动化：逐个串行 + 间隔
        outcomes: dict[str, AppNameOutcome] = {}
        fetch_one = getattr(self.automation, "fetch_app_name", None)
        if not callable(fetch_one):
            return {
                app_id: AppNameOutcome(status="error", reason="当前版本不支持自动获取应用名称")
                for app_id in ids
            }
        for index, app_id in enumerate(ids):
            if index and self.delay > 0:
                await asyncio.sleep(self.delay)
            try:
                value = await fetch_one(app_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                outcomes[app_id] = AppNameOutcome(
                    status="error", reason="获取应用名称失败：" + scrub_message(str(exc), 120)
                )
                continue
            outcomes[app_id] = self._normalize_outcome(value)
        return outcomes

    @staticmethod
    def _normalize_outcome(value: Any) -> AppNameOutcome:
        if isinstance(value, AppNameOutcome):
            name = clean_app_name(value.name) if value.name else ""
            if name:
                return AppNameOutcome(name=name)
            return AppNameOutcome(
                status=value.status or "not_found",
                reason=value.reason or APP_NAME_NOT_FOUND_REASON,
            )
        if isinstance(value, dict):
            name = clean_app_name(value.get("name")) if value.get("name") else ""
            if name:
                return AppNameOutcome(name=name)
            return AppNameOutcome(
                status=str(value.get("status") or "not_found"),
                reason=str(value.get("reason") or APP_NAME_NOT_FOUND_REASON),
            )
        if isinstance(value, str):
            name = clean_app_name(value)
            if name:
                return AppNameOutcome(name=name)
        return AppNameOutcome(status="not_found", reason=APP_NAME_NOT_FOUND_REASON)

    def _apply_outcomes(
        self,
        ids: list[str],
        apps: dict[str, AppRecord],
        outcomes: dict[str, AppNameOutcome],
    ) -> None:
        failures: dict[str, list[str]] = {}
        changed_reasons: set[str] = set()
        ts = self.now()
        for app_id in ids:
            outcome = outcomes.get(app_id) or AppNameOutcome(
                status="not_found", reason=APP_NAME_NOT_FOUND_REASON
            )
            if outcome.name:
                name = clean_app_name(outcome.name)
                record = self.db.set_app_name_auto(app_id, name, ts=ts) if name else None
                if record is not None:
                    self.db.add_event(
                        "info", "system", f"已自动获取应用 {app_id} 的名称：{record.name}", ts=ts
                    )
                continue
            reason = outcome.reason or APP_NAME_NOT_FOUND_REASON
            prev = apps[app_id].name_message if app_id in apps else ""
            self.db.record_app_name_failure(app_id, reason, ts=ts)
            failures.setdefault(reason, []).append(app_id)
            if prev != reason:
                changed_reasons.add(reason)
        # 失败事件：同一原因汇总成一条，且仅在原因变化时记录（不刷屏）
        for reason, failed_ids in failures.items():
            if reason not in changed_reasons:
                continue
            if len(failed_ids) == 1:
                message = f"获取应用 {failed_ids[0]} 的名称失败：{reason}"
            else:
                message = f"获取 {len(failed_ids)} 个应用的名称失败：{reason}"
            self.db.add_event("warning", "system", message, ts=ts)
