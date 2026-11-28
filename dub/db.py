"""SQLite schema and helpers. The database is the Department's permanent record."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
  id          TEXT PRIMARY KEY,
  kind        TEXT NOT NULL,
  origin      TEXT NOT NULL,
  title       TEXT NOT NULL,
  status      TEXT NOT NULL,
  priority    TEXT,
  repo        TEXT,
  ref_url     TEXT,
  record_url  TEXT,
  parent_id   TEXT REFERENCES cases(id),
  opened_at   TEXT NOT NULL,
  due_at      TEXT,
  resolved_at TEXT,
  summary     TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS cases_ref_url ON cases(ref_url) WHERE ref_url IS NOT NULL;

CREATE TABLE IF NOT EXISTS events (
  id       INTEGER PRIMARY KEY,
  ts       TEXT NOT NULL,
  case_id  TEXT,
  actor    TEXT NOT NULL,
  kind     TEXT NOT NULL,
  detail   TEXT
);

CREATE TABLE IF NOT EXISTS approvals (
  id            INTEGER PRIMARY KEY,
  case_id       TEXT NOT NULL REFERENCES cases(id),
  action        TEXT NOT NULL,
  status        TEXT NOT NULL,
  slack_channel TEXT,
  slack_ts      TEXT,
  requested_at  TEXT NOT NULL,
  resolved_at   TEXT
);

CREATE TABLE IF NOT EXISTS ledger (
  id         INTEGER PRIMARY KEY,
  ts         TEXT NOT NULL,
  case_id    TEXT,
  purpose    TEXT NOT NULL,
  model      TEXT,
  tokens_in  INTEGER,
  tokens_out INTEGER,
  cost_usd   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- Owner messages waiting to be handled. Fed by Slack events (push) and by history
-- polling (fallback); the ts primary key makes duplicates and Slack retries harmless.
CREATE TABLE IF NOT EXISTS inbox (
  ts          TEXT PRIMARY KEY,
  user        TEXT,
  text        TEXT NOT NULL,
  source      TEXT NOT NULL,
  received_at TEXT NOT NULL,
  processed   INTEGER NOT NULL DEFAULT 0
);
"""


def connect(path: Path) -> sqlite3.Connection:
    """Open (and create if needed) the database. Autocommit; each helper is one statement."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: the web server runs handlers on worker threads; callers
    # serialise access (web._lock, engine tick lock).
    conn = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    return conn


def connect_memory() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


# Children before parents: approvals reference cases.
TABLES = ("approvals", "ledger", "events", "inbox", "state", "cases")


def wipe(conn: sqlite3.Connection) -> None:
    """Empty every table in place, in one transaction. Used by demo-reset instead of deleting
    the file, because a running web server holds the database open (rehearsal: deleting it
    stranded a message)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        for table in TABLES:
            conn.execute(f"DELETE FROM {table}")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def ensure_defaults(conn: sqlite3.Connection, defaults: Dict[str, str]) -> None:
    for key, value in defaults.items():
        conn.execute("INSERT OR IGNORE INTO state(key, value) VALUES (?, ?)", (key, value))


def get_state(conn: sqlite3.Connection, key: str, default: Optional[str] = None) -> Optional[str]:
    row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO state(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def log_event(
    conn: sqlite3.Connection,
    ts: str,
    kind: str,
    *,
    actor: str = "department",
    case_id: Optional[str] = None,
    detail: Optional[Dict[str, Any]] = None,
) -> None:
    conn.execute(
        "INSERT INTO events(ts, case_id, actor, kind, detail) VALUES (?, ?, ?, ?, ?)",
        (ts, case_id, actor, kind, json.dumps(detail) if detail is not None else None),
    )
