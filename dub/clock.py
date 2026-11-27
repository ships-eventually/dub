"""The Department's clock: real UTC time plus a stored offset.

`dub clock advance 17d` (or `advance 17d` in Slack) moves the offset forward, which is
how the demo shows a two-week absence in seconds. Tests use the same mechanism.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone

from . import db


def real_now() -> datetime:
    """Wall-clock UTC. Tests monkeypatch this to freeze time."""
    return datetime.now(timezone.utc)


def offset_seconds(conn: sqlite3.Connection) -> int:
    return int(db.get_state(conn, "clock_offset_seconds", "0"))


def now(conn: sqlite3.Connection) -> datetime:
    return real_now() + timedelta(seconds=offset_seconds(conn))


def advance(conn: sqlite3.Connection, seconds: int) -> datetime:
    total = offset_seconds(conn) + seconds
    db.set_state(conn, "clock_offset_seconds", str(total))
    current = now(conn)
    db.log_event(conn, iso(current), "clock_advanced", actor="owner", detail={"seconds": seconds, "offset": total})
    return current


def reset(conn: sqlite3.Connection) -> None:
    db.set_state(conn, "clock_offset_seconds", "0")


_UNITS = {"m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_duration(text: str) -> int:
    """'17d', '36h', '90m', '2w', or combinations like '1d12h' -> seconds."""
    parts = re.findall(r"(\d+)\s*([mhdw])", text.strip().lower())
    if not parts or "".join(n + u for n, u in parts) != re.sub(r"\s+", "", text.strip().lower()):
        raise ValueError(f"Unrecognised duration: {text!r} (use e.g. 17d, 36h, 90m)")
    return sum(int(n) * _UNITS[u] for n, u in parts)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(text: str) -> datetime:
    """Parse GitHub ('...Z') and our own ISO timestamps into aware UTC datetimes."""
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
