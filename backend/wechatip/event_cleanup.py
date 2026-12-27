"""事件日志清理：自动清理设置的默认值、持久化读取与参数校验。

设置保存在 SQLite 的 kv 表（键 `event_cleanup`），重启/升级后保持：
- enabled: 是否开启自动清理（默认关闭）；
- interval_days: 每隔多少天清理一次（默认 7 天，范围 1–365）；
- scope: 清理范围（默认 `done` 已完成）：
  - `all`  全部日志；
  - `done` 已完成日志：只清理 info / success（保留 warning / error 告警）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

KV_KEY = "event_cleanup"

DEFAULT_ENABLED = False
DEFAULT_INTERVAL_DAYS = 7
DEFAULT_SCOPE = "done"

SCOPES = ("all", "done")
SCOPE_LABELS = {"all": "全部", "done": "已完成"}
DONE_LEVELS = ("info", "success")

MIN_INTERVAL_DAYS = 1
MAX_INTERVAL_DAYS = 365


@dataclass
class EventCleanupSettings:
    enabled: bool = DEFAULT_ENABLED
    interval_days: int = DEFAULT_INTERVAL_DAYS
    scope: str = DEFAULT_SCOPE

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "interval_days": self.interval_days,
            "scope": self.scope,
        }


def scope_label(scope: str) -> str:
    return SCOPE_LABELS.get(scope, scope)


def validate_cleanup_scope(scope: Any) -> str:
    """校验清理范围参数：只接受 all（全部）或 done（已完成）。"""
    if scope not in SCOPES:
        raise ValueError("清理范围只能是 all（全部）或 done（已完成）")
    return str(scope)


def load_event_cleanup_settings(db) -> EventCleanupSettings:
    """从 kv 读取设置；缺失或损坏的字段回退到默认值（兼容旧库/升级）。"""
    settings = EventCleanupSettings()
    raw = db.get_kv(KV_KEY)
    if not isinstance(raw, dict):
        return settings
    enabled = raw.get("enabled")
    if isinstance(enabled, bool):
        settings.enabled = enabled
    days = raw.get("interval_days")
    if (
        isinstance(days, int)
        and not isinstance(days, bool)
        and MIN_INTERVAL_DAYS <= days <= MAX_INTERVAL_DAYS
    ):
        settings.interval_days = days
    scope = raw.get("scope")
    if scope in SCOPES:
        settings.scope = scope
    return settings


def validate_event_cleanup_patch(
    current: EventCleanupSettings, patch: dict[str, Any]
) -> EventCleanupSettings:
    """校验 PATCH 内容并返回新设置；任何非法值抛 ValueError（中文原因）。"""
    next_settings = EventCleanupSettings(
        enabled=current.enabled,
        interval_days=current.interval_days,
        scope=current.scope,
    )
    for key, value in patch.items():
        if key == "enabled":
            if not isinstance(value, bool):
                raise ValueError("自动清理开关必须是布尔值")
            next_settings.enabled = value
        elif key == "interval_days":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("自动清理间隔必须为整数天")
            if not MIN_INTERVAL_DAYS <= value <= MAX_INTERVAL_DAYS:
                raise ValueError(
                    f"自动清理间隔需在 {MIN_INTERVAL_DAYS}–{MAX_INTERVAL_DAYS} 天之间"
                    f"（当前填写 {value} 天）"
                )
            next_settings.interval_days = value
        elif key == "scope":
            next_settings.scope = validate_cleanup_scope(value)
        else:
            raise ValueError(f"未知的自动清理设置项：{key}")
    return next_settings
