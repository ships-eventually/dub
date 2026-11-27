"""Cases: creation, numbering, dedupe, and the counts the status report is built from.

Every number the Department quotes comes from here (SQL), never from the LLM.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from . import clock, db

OPEN_STATUSES = ("open", "awaiting_approval")


def _next_id(conn: sqlite3.Connection, now: datetime) -> str:
    seq = int(db.get_state(conn, "next_case_seq", "1"))
    db.set_state(conn, "next_case_seq", str(seq + 1))
    return f"DUB-{now.year}-{seq:04d}"


def open_case(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    kind: str,
    origin: str,
    title: str,
    repo: Optional[str] = None,
    ref_url: Optional[str] = None,
    parent_id: Optional[str] = None,
    priority: Optional[str] = None,
    summary: Optional[str] = None,
    status: str = "open",
    actor: str = "department",
) -> Tuple[str, bool]:
    """Open a case, or return the existing one for the same ref_url. -> (case_id, created)."""
    if ref_url:
        row = conn.execute("SELECT id FROM cases WHERE ref_url = ?", (ref_url,)).fetchone()
        if row:
            return row["id"], False
    case_id = _next_id(conn, now)
    conn.execute(
        """INSERT INTO cases(id, kind, origin, title, status, priority, repo, ref_url, parent_id, opened_at, summary)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (case_id, kind, origin, title, status, priority, repo, ref_url, parent_id, clock.iso(now), summary),
    )
    db.log_event(conn, clock.iso(now), "case_opened", actor=actor, case_id=case_id,
                 detail={"kind": kind, "origin": origin, "title": title})
    return case_id, True


def update_case(conn: sqlite3.Connection, case_id: str, **fields: Any) -> None:
    allowed = {"status", "priority", "ref_url", "record_url", "resolved_at", "summary", "due_at"}
    bad = set(fields) - allowed
    if bad:
        raise ValueError(f"Cannot update {bad}")
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE cases SET {sets} WHERE id = ?", (*fields.values(), case_id))


def get_case(conn: sqlite3.Connection, case_id: str) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()


def list_cases(conn: sqlite3.Connection, *, kind: Optional[str] = None, open_only: bool = False,
               repo: Optional[str] = None) -> List[sqlite3.Row]:
    sql, args = "SELECT * FROM cases WHERE 1=1", []
    if kind:
        sql += " AND kind = ?"
        args.append(kind)
    if repo:
        sql += " AND repo = ?"
        args.append(repo)
    if open_only:
        sql += f" AND status IN {OPEN_STATUSES}"
    return conn.execute(sql + " ORDER BY id", args).fetchall()


@dataclass
class Counts:
    unresolved: int
    inherited: int
    self_generated: int
    owner_requested: int
    awaiting_approval: int
    oldest_approval_days: Optional[int]
    lapsed_approvals: int
    abandoned_repos: int

    def as_dict(self) -> Dict[str, Any]:
        return self.__dict__.copy()


def counts(conn: sqlite3.Connection, now: datetime) -> Counts:
    open_rows = conn.execute(
        f"SELECT origin, COUNT(*) AS n FROM cases WHERE status IN {OPEN_STATUSES} GROUP BY origin"
    ).fetchall()
    by_origin = {r["origin"]: r["n"] for r in open_rows}
    pending = conn.execute(
        "SELECT COUNT(*) AS n, MIN(requested_at) AS oldest FROM approvals WHERE status = 'pending'"
    ).fetchone()
    oldest_days = None
    if pending["oldest"]:
        oldest_days = (now - clock.parse_iso(pending["oldest"])).days
    lapsed = conn.execute("SELECT COUNT(*) AS n FROM approvals WHERE status = 'expired'").fetchone()["n"]
    abandoned = conn.execute(
        f"SELECT COUNT(*) AS n FROM cases WHERE kind = 'abandoned_repo' AND status IN {OPEN_STATUSES}"
    ).fetchone()["n"]
    return Counts(
        unresolved=sum(by_origin.values()),
        inherited=by_origin.get("inherited", 0),
        self_generated=by_origin.get("self", 0),
        owner_requested=by_origin.get("owner", 0),
        awaiting_approval=pending["n"],
        oldest_approval_days=oldest_days,
        lapsed_approvals=lapsed,
        abandoned_repos=abandoned,
    )
