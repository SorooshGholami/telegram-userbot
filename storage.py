"""Lightweight SQLite (WAL) persistence: key/value store, notes, and scheduled jobs.

Operations are tiny, so plain synchronous sqlite3 with WAL mode is used
instead of aiosqlite.
"""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    name    TEXT PRIMARY KEY,
    text    TEXT NOT NULL,
    created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS scheduled (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    INTEGER NOT NULL,
    text       TEXT NOT NULL,
    send_at    REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scheduled_send_at ON scheduled(send_at);
"""


def init(path: str) -> None:
    """Initialise the SQLite database (enabling WAL mode for on-disk files)."""
    global _conn
    if _conn is not None:
        _conn.close()
    _conn = sqlite3.connect(path, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    if path != ":memory:":
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
    _conn.execute("PRAGMA busy_timeout=5000")
    _conn.executescript(SCHEMA)
    _conn.commit()


def close() -> None:
    """Close the active SQLite connection cleanly."""
    global _conn
    if _conn is not None:
        _conn.close()
        _conn = None


def _db() -> sqlite3.Connection:
    if _conn is None:
        raise RuntimeError("storage.init() was never called.")
    return _conn


# ---------- key/value ----------

def set_key(key: str, value: Any) -> None:
    _db().execute(
        "INSERT INTO kv (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )
    _db().commit()


def get_key(key: str, default: Any = None) -> Any:
    row = _db().execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def del_key(key: str) -> None:
    _db().execute("DELETE FROM kv WHERE key = ?", (key,))
    _db().commit()


# ---------- notes ----------

def save_note(name: str, text: str) -> None:
    _db().execute(
        "INSERT INTO notes (name, text, created) VALUES (?, ?, ?) "
        "ON CONFLICT(name) DO UPDATE SET text = excluded.text, created = excluded.created",
        (name.lower(), text, int(time.time())),
    )
    _db().commit()


def get_note(name: str) -> str | None:
    row = _db().execute("SELECT text FROM notes WHERE name = ?", (name.lower(),)).fetchone()
    return row["text"] if row else None


def list_notes() -> list[str]:
    return [r["name"] for r in _db().execute("SELECT name FROM notes ORDER BY name").fetchall()]


def del_note(name: str) -> bool:
    cur = _db().execute("DELETE FROM notes WHERE name = ?", (name.lower(),))
    _db().commit()
    return cur.rowcount > 0


# ---------- persistent scheduled messages ----------

def add_scheduled(chat_id: int, text: str, send_at: float) -> int:
    cur = _db().execute(
        "INSERT INTO scheduled (chat_id, text, send_at, created_at) VALUES (?, ?, ?, ?)",
        (int(chat_id), text, float(send_at), time.time()),
    )
    _db().commit()
    return int(cur.lastrowid)


def list_scheduled() -> list[dict[str, Any]]:
    rows = _db().execute(
        "SELECT id, chat_id, text, send_at, created_at FROM scheduled ORDER BY send_at ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def due_scheduled(now: float | None = None) -> list[dict[str, Any]]:
    cutoff = time.time() if now is None else float(now)
    rows = _db().execute(
        "SELECT id, chat_id, text, send_at, created_at FROM scheduled "
        "WHERE send_at <= ? ORDER BY send_at ASC",
        (cutoff,),
    ).fetchall()
    return [dict(r) for r in rows]


def del_scheduled(job_id: int) -> bool:
    cur = _db().execute("DELETE FROM scheduled WHERE id = ?", (int(job_id),))
    _db().commit()
    return cur.rowcount > 0
