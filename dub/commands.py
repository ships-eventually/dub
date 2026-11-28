"""Owner commands (SPEC F5) — the same parser serves Slack and the CLI.

Only messages from DUB_OWNER_SLACK_ID in #dub are commands; the Department's own posts
and everyone else's are ignored. Anything unrecognised becomes an `owner_request` case.
"""

from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple, Union

from . import admin, approvals, clerk, clock, db, intake, persona, protocol, registry
from .app import Context
from .gateway import SlackRateLimited

_DURATION_WORDS = {"minute": "m", "minutes": "m", "min": "m", "hour": "h", "hours": "h", "hr": "h",
                   "day": "d", "days": "d", "week": "w", "weeks": "w"}


def _duration(text: str) -> int:
    """'14 days', '14d', '2 weeks', '36 hours' -> seconds."""
    t = text.strip().lower()
    for word, unit in sorted(_DURATION_WORDS.items(), key=lambda kv: -len(kv[0])):
        t = re.sub(rf"(\d+)\s*{word}\b", rf"\1{unit}", t)
    return clock.parse_duration(t.replace(" ", ""))


@dataclass
class Command:
    name: str
    arg: object = None


_RULES: List[Tuple["re.Pattern[str]", Callable[["re.Match[str]"], Command]]] = [
    (re.compile(r"^(check[\s-]?in|checking in|i'?m here|present)\.?$"), lambda m: Command("checkin")),
    (re.compile(r"^(?:going\s+)?away\s+(?:for\s+)?(.+)$"), lambda m: Command("away", _duration(m.group(1)))),
    (re.compile(r"^(back|i'?m back)\.?$"), lambda m: Command("back")),
    (re.compile(r"^status\??$"), lambda m: Command("status")),
    (re.compile(r"^report$"), lambda m: Command("report")),
    (re.compile(r"^audit$"), lambda m: Command("audit")),
    (re.compile(r"^tick$"), lambda m: Command("tick")),
    (re.compile(r"^advance\s+(.+)$"), lambda m: Command("advance", _duration(m.group(1)))),
    (re.compile(r"^(approve|deny)\s+(all|(?:(?:a-?)?\d+[\s,]*)+)$"), lambda m: Command(
        m.group(1), "all" if m.group(2) == "all" else [int(n) for n in re.findall(r"\d+", m.group(2))])),
]


def normalise(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<@[A-Z0-9]+>", "", text)  # strip @mentions
    return " ".join(text.split()).strip().lower()


def parse(text: str) -> Optional[Command]:
    t = normalise(text)
    for pattern, build in _RULES:
        m = pattern.match(t)
        if m:
            return build(m)
    return None


def execute(ctx: Context, text: str) -> Optional[str]:
    """Run one owner instruction. Returns the Slack reply (already posted where the
    handler posts itself, e.g. approvals, it returns None)."""
    try:
        cmd = parse(text)
    except ValueError as e:
        return persona.command_failed(text, str(e))
    now = ctx.now()
    if cmd is None:
        case_id, _ = registry.open_case(ctx.conn, now, kind="owner_request", origin="owner", actor="owner",
                                        title=text.strip()[:200])
        reply = clerk.answer(ctx, text, case_id)
        if reply is None:  # Treasury refused or the model failed: the application waits
            return persona.unknown_ack(case_id)
        registry.update_case(ctx.conn, case_id, status="resolved", resolved_at=clock.iso(ctx.now()),
                             summary="Answered by the Clerk.")
        return persona.clerk_reply(case_id, reply)
    if cmd.name == "checkin":
        return protocol.check_in(ctx)
    if cmd.name == "away":
        return protocol.away(ctx, int(cmd.arg))
    if cmd.name == "back":
        return protocol.back(ctx)
    if cmd.name == "status":
        return admin.status_text(ctx)
    if cmd.name == "report":
        url = protocol.file_handover_report(ctx)
        return persona.report_filed("Continuity Handover Report", "on request", url)
    if cmd.name == "audit":
        res = intake.audit(ctx)  # posts its own summary when there is news
        return None if (res.abandoned or res.notices) else persona.intake_summary(repos=[], inherited=0, notices=[])
    if cmd.name == "tick":
        return None  # the surrounding tick does the work
    if cmd.name == "advance":
        new_now = clock.advance(ctx.conn, int(cmd.arg))
        return persona.clock_advanced(new_now)
    if cmd.name in ("approve", "deny"):
        approvals.decide(ctx, cmd.arg, approve=cmd.name == "approve")
        return None
    return None


def from_owner(ctx: Context, msg: dict) -> bool:
    """A new message written by Management. Messages Management sends through an app (the
    Slack (User) connector, used to drive recorded demos) carry a bot_id but still have
    Management's user ID; the Department's own posts come from its bot user, so they don't match."""
    return not msg.get("subtype") and msg.get("user") == ctx.cfg.owner_slack_id


def enqueue(ctx: Context, ts: str, user: Optional[str], text: str, source: str) -> bool:
    """Add an owner message to the inbox. Returns False if it was already there."""
    # Events must NOT move the polling cursor: if Slack drops one delivery, the catch-up
    # read has to start before it (rehearsal). Re-reading delivered messages is harmless:
    # the inbox ignores a ts it already has.
    cur = ctx.conn.execute(
        "INSERT OR IGNORE INTO inbox(ts, user, text, source, received_at) VALUES (?, ?, ?, ?, ?)",
        (ts, user, text, source, clock.iso(clock.real_now())))
    return cur.rowcount == 1


POLL_MIN_INTERVAL = 20.0  # seconds between catch-up reads (Slack allows only a few a minute)


def poll_slack(ctx: Context, min_interval: float = 0.0) -> int:
    """Catch-up path: read #dub history into the inbox. Slack limits Fly's bot to a few reads
    a minute (M2 rehearsal), so this honours retry-after instead of hammering. Also catches
    messages whose event Slack failed to deliver (rehearsal: one vanished while the Sprite
    was dozing off). -> new messages."""
    now = time.time()
    backoff_until = float(db.get_state(ctx.conn, "slack_backoff_until", "0") or 0)
    last_poll = float(db.get_state(ctx.conn, "slack_last_poll", "0") or 0)
    if now < backoff_until or now - last_poll < min_interval:
        return 0
    db.set_state(ctx.conn, "slack_last_poll", str(now))
    try:
        messages = ctx.gw.slack.history(oldest=db.get_state(ctx.conn, "slack_cursor"), limit=15)
    except SlackRateLimited as e:
        db.set_state(ctx.conn, "slack_backoff_until", str(time.time() + e.retry_after))
        db.log_event(ctx.conn, clock.iso(ctx.now()), "slack_ratelimited", actor="system",
                     detail={"retry_after": e.retry_after})
        return 0
    new = 0
    for msg in messages:
        if from_owner(ctx, msg):
            new += int(enqueue(ctx, msg["ts"], msg.get("user"), msg.get("text", ""), "poll"))
    if messages:
        db.set_state(ctx.conn, "slack_cursor", max((m["ts"] for m in messages), key=float))
    return new


def process_inbox(ctx: Context) -> int:
    """Handle unprocessed owner messages in order. Returns how many were handled."""
    rows = ctx.conn.execute("SELECT * FROM inbox WHERE processed = 0 ORDER BY CAST(ts AS REAL)").fetchall()
    handled = 0
    for row in rows:
        ctx.conn.execute("UPDATE inbox SET processed = 1 WHERE ts = ?", (row["ts"],))  # never twice
        if row["user"] != ctx.cfg.owner_slack_id:
            continue
        text = row["text"] or ""
        db.log_event(ctx.conn, clock.iso(ctx.now()), "owner_message", actor="owner",
                     detail={"text": text[:500], "via": row["source"]})
        try:
            reply = execute(ctx, text)
        except Exception as e:  # one bad instruction must not stop the Department
            db.log_event(ctx.conn, clock.iso(ctx.now()), "command_failed", detail={"text": text, "error": repr(e)})
            reply = persona.command_failed(text, type(e).__name__)
        if reply:
            ctx.gw.slack.post(reply)
        handled += 1
    return handled


def process_slack(ctx: Context, poll: bool = True, min_interval: float = 0.0) -> int:
    if poll:
        poll_slack(ctx, min_interval)
    return process_inbox(ctx)
