"""Bootstrap (`dub init`), status, and rehearsal reset (`dub demo-reset`)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import List

from . import clock, db, persona, registry, treasury
from .app import Context
from .gateway import GatewayError
from .intake import is_department_filing


def init(ctx: Context) -> List[str]:
    """Create state, check the registry repo, post the founding message (once)."""
    out: List[str] = []
    problems = ctx.cfg.validate()
    if problems:
        raise SystemExit("Configuration incomplete: " + "; ".join(problems))
    now = ctx.now()
    if not db.get_state(ctx.conn, "founded_at"):
        db.set_state(ctx.conn, "founded_at", clock.iso(now))
        db.set_state(ctx.conn, "last_checkin_at", clock.iso(now))
        db.log_event(ctx.conn, clock.iso(now), "department_founded", actor="system")

    try:
        ctx.gw.github.get(f"/repos/{ctx.cfg.registry_repo}")
        out.append(f"Registry repo {ctx.cfg.registry_repo}: OK")
    except GatewayError:
        out.append(persona.registry_missing(ctx.cfg.registry_repo))

    login = ctx.gw.github.login()
    out.append(f"GitHub acting as: {login}")

    if not db.get_state(ctx.conn, "founding_message_ts"):
        ts = ctx.gw.slack.post(persona.founding())
        db.set_state(ctx.conn, "founding_message_ts", ts)
        # Don't treat anything said before founding as a command.
        db.set_state(ctx.conn, "slack_cursor", ts)
        out.append("Founding message posted to Slack.")
    else:
        out.append("Department already in session (founding message not re-posted).")
    return out


def status_text(ctx: Context) -> str:
    now = ctx.now()
    investigation = ctx.conn.execute(
        f"SELECT 1 FROM cases WHERE kind = 'investigation' AND status IN {registry.OPEN_STATUSES}"
    ).fetchone() is not None
    return persona.status(
        registry.counts(ctx.conn, now),
        budget_remaining=treasury.remaining(ctx),
        budget_total=treasury.budget_total(ctx),
        mode=db.get_state(ctx.conn, "mode", "NORMAL"),
        investigation_open=investigation,
    )


@dataclass
class ResetResult:
    closed: List[str] = field(default_factory=list)
    reopened: List[str] = field(default_factory=list)


def demo_reset_github(ctx: Context) -> ResetResult:
    """Undo the Department's GitHub footprint so a rehearsal starts clean.

    * Reopens issues the Department closed via an executed approval (read from events).
    * Closes open issues the Department itself filed (FILING_MARKER + authored by the
      connector's account). The owner's own issues are never touched.
    """
    gh, result = ctx.gw.github, ResetResult()
    me = gh.login()

    rows = ctx.conn.execute("SELECT detail FROM events WHERE kind = 'action_executed'").fetchall()
    for row in rows:
        detail = json.loads(row["detail"] or "{}")
        action = detail.get("action", {})
        if action.get("type") == "close_issue":
            path = f"/repos/{action['repo']}/issues/{action['number']}"
            if gh.get(path)["state"] == "closed":
                gh.patch(path, {"state": "open"}, authority="demo-reset")
                result.reopened.append(f"{action['repo']}#{action['number']}")

    for repo in ctx.cfg.allowed_repos:
        for issue in gh.get(f"/repos/{repo}/issues", {"state": "open", "per_page": 100}):
            if is_department_filing(issue) and issue["user"]["login"] == me:
                gh.patch(f"/repos/{repo}/issues/{issue['number']}",
                         {"state": "closed", "state_reason": "not_planned"}, authority="demo-reset")
                result.closed.append(f"{repo}#{issue['number']}")
    return result
