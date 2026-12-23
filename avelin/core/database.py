"""SQLite persistence: conversations, messages, execution log, usage, file changes."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any

from avelin.app.config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    project TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id);
CREATE TABLE IF NOT EXISTS execution_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    conversation_id INTEGER,
    agent TEXT,
    action TEXT NOT NULL,
    detail TEXT,
    status TEXT
);
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    provider TEXT,
    model TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost REAL
);
CREATE TABLE IF NOT EXISTS file_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    conversation_id INTEGER,
    path TEXT NOT NULL,
    action TEXT NOT NULL,
    before TEXT,
    after TEXT
);
CREATE TABLE IF NOT EXISTS build_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    platform TEXT NOT NULL,
    project TEXT NOT NULL,
    task TEXT NOT NULL,
    status TEXT NOT NULL,
    duration REAL,
    output_path TEXT,
    summary TEXT,
    log TEXT
);
"""


class Database:
    def __init__(self, path=DB_PATH):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def _query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    # conversations -----------------------------------------------------
    def create_conversation(self, title: str, project: str | None) -> int:
        now = time.time()
        cur = self._exec(
            "INSERT INTO conversations(title, project, created_at, updated_at) VALUES (?,?,?,?)",
            (title, project, now, now),
        )
        return int(cur.lastrowid)

    def rename_conversation(self, conv_id: int, title: str) -> None:
        self._exec("UPDATE conversations SET title=? WHERE id=?", (title, conv_id))

    def touch_conversation(self, conv_id: int) -> None:
        self._exec("UPDATE conversations SET updated_at=? WHERE id=?", (time.time(), conv_id))

    def delete_conversation(self, conv_id: int) -> None:
        self._exec("DELETE FROM messages WHERE conversation_id=?", (conv_id,))
        self._exec("DELETE FROM conversations WHERE id=?", (conv_id,))

    def list_conversations(self, limit: int = 200, search: str = "", project: str | None = None) -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        if search:
            clauses.append("title LIKE ?")
            params.append(f"%{search}%")
        if project:
            clauses.append("LOWER(project) = LOWER(?)")
            params.append(project)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        return self._query(f"SELECT * FROM conversations {where} ORDER BY updated_at DESC LIMIT ?", tuple(params))

    def get_latest_conversation_for_project(self, project: str) -> dict | None:
        if not project:
            return None
        rows = self._query(
            "SELECT * FROM conversations WHERE LOWER(project) = LOWER(?) ORDER BY updated_at DESC LIMIT 1",
            (project,),
        )
        return rows[0] if rows else None

    def stats(self) -> dict:
        return {
            "conversations": self._query("SELECT COUNT(*) AS c FROM conversations")[0]["c"],
            "messages": self._query("SELECT COUNT(*) AS c FROM messages")[0]["c"],
            "logs": self._query("SELECT COUNT(*) AS c FROM execution_log")[0]["c"],
            "file_changes": self._query("SELECT COUNT(*) AS c FROM file_changes")[0]["c"],
        }

    def get_conversation(self, conv_id: int) -> dict | None:
        rows = self._query("SELECT * FROM conversations WHERE id=?", (conv_id,))
        return rows[0] if rows else None

    # messages ------------------------------------------------------------
    def add_message(self, conv_id: int, role: str, content: Any) -> int:
        cur = self._exec(
            "INSERT INTO messages(conversation_id, role, content, created_at) VALUES (?,?,?,?)",
            (conv_id, role, json.dumps(content), time.time()),
        )
        self.touch_conversation(conv_id)
        return int(cur.lastrowid)

    def get_messages(self, conv_id: int) -> list[dict]:
        rows = self._query(
            "SELECT * FROM messages WHERE conversation_id=? ORDER BY id ASC", (conv_id,)
        )
        for r in rows:
            r["content"] = json.loads(r["content"])
        return rows

    # execution log ---------------------------------------------------------
    def log_action(self, action: str, detail: str = "", status: str = "",
                   conversation_id: int | None = None, agent: str = "") -> None:
        self._exec(
            "INSERT INTO execution_log(ts, conversation_id, agent, action, detail, status) VALUES (?,?,?,?,?,?)",
            (time.time(), conversation_id, agent, action, detail[:20000], status),
        )

    def get_log(self, limit: int = 500) -> list[dict]:
        return self._query("SELECT * FROM execution_log ORDER BY id DESC LIMIT ?", (limit,))

    def clear_log(self) -> None:
        self._exec("DELETE FROM execution_log")

    # usage -----------------------------------------------------------------
    def add_usage(self, provider: str, model: str, inp: int, out: int, cost: float | None) -> None:
        self._exec(
            "INSERT INTO usage(ts, provider, model, input_tokens, output_tokens, cost) VALUES (?,?,?,?,?,?)",
            (time.time(), provider, model, inp, out, cost),
        )

    def usage_summary(self) -> list[dict]:
        return self._query(
            "SELECT provider, model, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,"
            " SUM(COALESCE(cost,0)) AS cost, COUNT(*) AS calls FROM usage GROUP BY provider, model"
            " ORDER BY cost DESC"
        )

    # file changes -----------------------------------------------------------
    def add_file_change(self, conv_id: int | None, path: str, action: str,
                        before: str | None, after: str | None) -> int:
        cur = self._exec(
            "INSERT INTO file_changes(ts, conversation_id, path, action, before, after) VALUES (?,?,?,?,?,?)",
            (time.time(), conv_id, path, action, before, after),
        )
        return int(cur.lastrowid)

    def get_file_change(self, change_id: int) -> dict | None:
        rows = self._query("SELECT * FROM file_changes WHERE id=?", (change_id,))
        return rows[0] if rows else None

    # build history ----------------------------------------------------------
    def add_build(self, platform: str, project: str, task: str, status: str,
                  duration: float, output_path: str = "", summary: str = "", log: str = "") -> int:
        cur = self._exec(
            "INSERT INTO build_history(ts, platform, project, task, status, duration, output_path, summary, log)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (time.time(), platform, project, task, status, duration, output_path, summary[:1000], log[-40000:]),
        )
        return int(cur.lastrowid)

    def list_builds(self, limit: int = 100) -> list[dict]:
        return self._query("SELECT * FROM build_history ORDER BY id DESC LIMIT ?", (limit,))
