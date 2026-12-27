"""SQLite 存储：kv 状态、应用、事件日志。"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .event_cleanup import DONE_LEVELS, validate_cleanup_scope

MAX_EVENTS = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS apps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    name_status TEXT NOT NULL DEFAULT '',
    name_message TEXT NOT NULL DEFAULT '',
    name_checked_at REAL,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_status TEXT NOT NULL DEFAULT 'never',
    last_message TEXT NOT NULL DEFAULT '',
    last_run_at REAL,
    last_success_at REAL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    level TEXT NOT NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events (ts DESC, id DESC);
CREATE TABLE IF NOT EXISTS auth_password (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    algo TEXT NOT NULL,
    iterations INTEGER NOT NULL,
    salt_hex TEXT NOT NULL,
    hash_hex TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires ON auth_sessions (expires_at);
"""

VALID_LEVELS = ("info", "success", "warning", "error")


class DuplicateAppError(Exception):
    """应用 ID 已存在。"""


@dataclass
class AppRecord:
    id: int
    app_id: str
    enabled: bool
    last_status: str
    last_message: str
    last_run_at: float | None
    last_success_at: float | None
    created_at: float
    name: str = ""
    name_status: str = ""  # "" 未获取过 | pending 获取中 | ok 自动获取 | failed 获取失败 | manual 手动命名
    name_message: str = ""  # 获取失败时的简短中文原因（供界面展示）
    name_checked_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "app_id": self.app_id,
            "name": self.name,
            "name_status": self.name_status,
            "name_message": self.name_message,
            "name_checked_at": self.name_checked_at,
            "enabled": self.enabled,
            "last_status": self.last_status,
            "last_message": self.last_message,
            "last_run_at": self.last_run_at,
            "last_success_at": self.last_success_at,
            "created_at": self.created_at,
        }

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> AppRecord:
        keys = row.keys()
        return cls(
            id=row["id"],
            app_id=row["app_id"],
            name=(row["name"] or "") if "name" in keys else "",
            name_status=(row["name_status"] or "") if "name_status" in keys else "",
            name_message=(row["name_message"] or "") if "name_message" in keys else "",
            name_checked_at=row["name_checked_at"] if "name_checked_at" in keys else None,
            enabled=bool(row["enabled"]),
            last_status=row["last_status"],
            last_message=row["last_message"],
            last_run_at=row["last_run_at"],
            last_success_at=row["last_success_at"],
            created_at=row["created_at"],
        )


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """旧库升级：apps 表补充 name 列与名称获取状态列（空字符串表示尚未命名）。"""
        columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(apps)").fetchall()
        }
        if "name" not in columns:
            self._conn.execute("ALTER TABLE apps ADD COLUMN name TEXT NOT NULL DEFAULT ''")
        if "name_status" not in columns:
            self._conn.execute(
                "ALTER TABLE apps ADD COLUMN name_status TEXT NOT NULL DEFAULT ''"
            )
        if "name_message" not in columns:
            self._conn.execute(
                "ALTER TABLE apps ADD COLUMN name_message TEXT NOT NULL DEFAULT ''"
            )
        if "name_checked_at" not in columns:
            self._conn.execute("ALTER TABLE apps ADD COLUMN name_checked_at REAL")
        # 旧库里已经有手动/导入名称的记录标记为 manual，避免升级后被自动获取覆盖
        self._conn.execute(
            "UPDATE apps SET name_status = 'manual' "
            "WHERE (name_status IS NULL OR name_status = '') AND name IS NOT NULL AND name != ''"
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------- kv ----------
    def get_kv(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return default

    def set_kv(self, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, payload),
            )
            self._conn.commit()

    # ---------- apps ----------
    def list_apps(self) -> list[AppRecord]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM apps ORDER BY id ASC").fetchall()
        return [AppRecord.from_row(r) for r in rows]

    def get_app(self, app_id: str) -> AppRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
        return AppRecord.from_row(row) if row else None

    def add_app(self, app_id: str, created_at: float | None = None) -> AppRecord:
        ts = time.time() if created_at is None else created_at
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO apps (app_id, enabled, created_at) VALUES (?, 1, ?)",
                    (app_id, ts),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateAppError(f"应用 {app_id} 已在列表中") from exc
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
        return AppRecord.from_row(row)

    def set_app_enabled(self, app_id: str, enabled: bool) -> AppRecord | None:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE apps SET enabled = ? WHERE app_id = ?", (1 if enabled else 0, app_id)
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
        return AppRecord.from_row(row)

    def set_app_name(self, app_id: str, name: str) -> AppRecord | None:
        """手动编辑应用名称：标记为 manual（自动获取不会覆盖）；清空则回到未命名状态。"""
        status = "manual" if name else ""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE apps SET name = ?, name_status = ?, name_message = '', "
                "name_checked_at = CASE WHEN ? = 'manual' THEN name_checked_at ELSE NULL END "
                "WHERE app_id = ?",
                (name, status, status, app_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
        return AppRecord.from_row(row)

    def set_app_name_if_empty(self, app_id: str, name: str) -> AppRecord | None:
        """自动获取的名称只在用户尚未手动命名（name 为空）时写入。"""
        ts = time.time()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE apps SET name = ?, name_status = 'ok', name_message = '', "
                "name_checked_at = ? WHERE app_id = ? AND (name IS NULL OR name = '')",
                (name, ts, app_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
        return AppRecord.from_row(row)

    def set_app_name_auto(self, app_id: str, name: str, ts: float | None = None) -> AppRecord | None:
        """写入自动获取的名称：不覆盖手动命名（name_status='manual'）。"""
        checked_at = time.time() if ts is None else ts
        with self._lock:
            cur = self._conn.execute(
                "UPDATE apps SET name = ?, name_status = 'ok', name_message = '', "
                "name_checked_at = ? WHERE app_id = ? AND (name_status IS NULL OR name_status != 'manual')",
                (name, checked_at, app_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
        return AppRecord.from_row(row)

    def mark_app_name_pending(self, app_id: str) -> AppRecord | None:
        """标记应用名称正在后台获取（不改变已有名称与上次原因，手动命名的不处理）。"""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE apps SET name_status = 'pending' "
                "WHERE app_id = ? AND (name_status IS NULL OR name_status != 'manual')",
                (app_id,),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
        return AppRecord.from_row(row)

    def record_app_name_failure(
        self, app_id: str, reason: str, ts: float | None = None
    ) -> AppRecord | None:
        """记录名称获取失败的中文原因（不覆盖手动命名，不清除已有名称）。"""
        checked_at = time.time() if ts is None else ts
        with self._lock:
            cur = self._conn.execute(
                "UPDATE apps SET name_status = 'failed', name_message = ?, name_checked_at = ? "
                "WHERE app_id = ? AND (name_status IS NULL OR name_status != 'manual')",
                (reason[:300], checked_at, app_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
        return AppRecord.from_row(row)

    def delete_app(self, app_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM apps WHERE app_id = ?", (app_id,))
            self._conn.commit()
        return cur.rowcount > 0

    def record_app_result(
        self, app_id: str, ok: bool, message: str, ts: float | None = None
    ) -> bool:
        ts = time.time() if ts is None else ts
        status = "success" if ok else "failed"
        with self._lock:
            if ok:
                cur = self._conn.execute(
                    "UPDATE apps SET last_status = ?, last_message = ?, last_run_at = ?, "
                    "last_success_at = ? WHERE app_id = ?",
                    (status, message, ts, ts, app_id),
                )
            else:
                cur = self._conn.execute(
                    "UPDATE apps SET last_status = ?, last_message = ?, last_run_at = ? "
                    "WHERE app_id = ?",
                    (status, message, ts, app_id),
                )
            self._conn.commit()
        return cur.rowcount > 0

    # ---------- events ----------
    def add_event(
        self,
        level: str,
        category: str,
        message: str,
        ts: float | None = None,
    ) -> int:
        ts = time.time() if ts is None else ts
        if level not in VALID_LEVELS:
            level = "info"
        message = message[:1000]
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO events (ts, level, category, message) VALUES (?, ?, ?, ?)",
                (ts, level, category, message),
            )
            event_id = int(cur.lastrowid or 0)
            self._conn.execute(
                "DELETE FROM events WHERE id NOT IN "
                "(SELECT id FROM events ORDER BY ts DESC, id DESC LIMIT ?)",
                (MAX_EVENTS,),
            )
            self._conn.commit()
        return event_id

    # ---------- 登录鉴权：密码哈希记录 / 会话 ----------
    def get_password_record(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM auth_password WHERE id = 1").fetchone()
        return dict(row) if row else None

    def set_password_record(
        self,
        *,
        algo: str,
        iterations: int,
        salt_hex: str,
        hash_hex: str,
        updated_at: float,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO auth_password (id, algo, iterations, salt_hex, hash_hex, updated_at) "
                "VALUES (1, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET algo = excluded.algo, "
                "iterations = excluded.iterations, salt_hex = excluded.salt_hex, "
                "hash_hex = excluded.hash_hex, updated_at = excluded.updated_at",
                (algo, int(iterations), salt_hex, hash_hex, updated_at),
            )
            self._conn.commit()

    def add_session(
        self, token_hash: str, username: str, created_at: float, expires_at: float
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO auth_sessions (token_hash, username, created_at, expires_at) "
                "VALUES (?, ?, ?, ?)",
                (token_hash, username, created_at, expires_at),
            )
            self._conn.commit()

    def get_session(self, token_hash: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM auth_sessions WHERE token_hash = ?", (token_hash,)
            ).fetchone()
        return dict(row) if row else None

    def delete_session(self, token_hash: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,)
            )
            self._conn.commit()
        return cur.rowcount > 0

    def delete_sessions_except(self, token_hash: str) -> int:
        """删除除指定 token_hash 之外的所有会话（改密码后让其它会话失效）。"""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM auth_sessions WHERE token_hash != ?", (token_hash,)
            )
            self._conn.commit()
        return int(cur.rowcount)

    def delete_expired_sessions(self, now: float) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM auth_sessions WHERE expires_at <= ?", (now,)
            )
            self._conn.commit()
        return int(cur.rowcount)

    def rename_sessions_username(self, username: str) -> int:
        """修改登录用户名后，同步更新所有已登录会话里的用户名（当前会话保持有效）。"""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE auth_sessions SET username = ? WHERE username != ?",
                (username, username),
            )
            self._conn.commit()
        return int(cur.rowcount)

    def count_sessions(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM auth_sessions").fetchone()
        return int(row["n"]) if row else 0

    def list_events(self, limit: int = 100, level: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), MAX_EVENTS))
        with self._lock:
            if level:
                rows = self._conn.execute(
                    "SELECT id, ts, level, category, message FROM events "
                    "WHERE level = ? ORDER BY ts DESC, id DESC LIMIT ?",
                    (level, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, ts, level, category, message FROM events "
                    "ORDER BY ts DESC, id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def count_events(self, scope: str = "all") -> int:
        """统计指定清理范围内的日志条数：all 全部；done 已完成（info / success）。"""
        target = validate_cleanup_scope(scope)
        with self._lock:
            if target == "done":
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM events WHERE level IN (?, ?)", DONE_LEVELS
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()
        return int(row["n"]) if row else 0

    def delete_events(self, scope: str = "all") -> int:
        """按清理范围删除日志并返回删除条数：all 全部；done 已完成（保留 warning / error）。"""
        target = validate_cleanup_scope(scope)
        with self._lock:
            if target == "done":
                cur = self._conn.execute(
                    "DELETE FROM events WHERE level IN (?, ?)", DONE_LEVELS
                )
            else:
                cur = self._conn.execute("DELETE FROM events")
            self._conn.commit()
        return int(cur.rowcount)
