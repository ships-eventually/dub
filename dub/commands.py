"""Owner commands (SPEC F5) — the same parser serves Slack and the CLI.

Only messages from DUB_OWNER_SLACK_ID in #dub are commands; the Department's own posts
and everyone else's are ignored. Anything unrecognised becomes an `owner_request` case.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple, Union

from . import admin, approvals, clerk, clock, db, intake, persona, protocol, registry
from .app import Context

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


def process_slack(ctx: Context) -> int:
    """Handle new owner messages in #dub since the stored cursor. Returns how many."""
    cursor = db.get_state(ctx.conn, "slack_cursor")
    handled = 0
    for msg in ctx.gw.slack.history(oldest=cursor):
        db.set_state(ctx.conn, "slack_cursor", msg["ts"])  # never process a message twice
        if msg.get("bot_id") or msg.get("subtype") or msg.get("user") != ctx.cfg.owner_slack_id:
            continue
        text = msg.get("text", "")
        db.log_event(ctx.conn, clock.iso(ctx.now()), "owner_message", actor="owner", detail={"text": text[:500]})
        try:
            reply = execute(ctx, text)
        except Exception as e:  # one bad instruction must not stop the Department
            db.log_event(ctx.conn, clock.iso(ctx.now()), "command_failed", detail={"text": text, "error": repr(e)})
            reply = persona.command_failed(text, type(e).__name__)
        if reply:
            ctx.gw.slack.post(reply)
        handled += 1
    return handled
