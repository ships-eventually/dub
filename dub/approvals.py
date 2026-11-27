"""Approvals over Slack (SPEC F4).

State-changing actions (closing an issue) are never taken on the Department's own
authority. They are proposed as Approval records, presented to Management in one
"Schedule of Proposed Closures" message, and executed only after `approve <id>`.

The Slack (Bot) connector has no reactions:read scope (M0), so decisions are typed:
`approve 3`, `approve 3 5`, `approve all`, `deny 4`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Dict, List, Optional, Sequence, Union

from . import clock, db, persona, registry
from .app import Context
from .gateway import GatewayError, PolicyError

EXPIRY = timedelta(hours=72)


@dataclass
class Proposal:
    case_id: str
    repo: str
    number: int
    title: str
    reason: str


def propose(ctx: Context, proposals: Sequence[Proposal]) -> List[int]:
    """Record pending approvals and present them in one Slack message. -> approval ids."""
    if not proposals:
        return []
    now, conn = ctx.now(), ctx.conn
    rows, ids = [], []
    for p in proposals:
        action = {"type": "close_issue", "repo": p.repo, "number": p.number, "title": p.title, "reason": p.reason}
        cur = conn.execute(
            "INSERT INTO approvals(case_id, action, status, slack_channel, requested_at) VALUES (?, ?, 'pending', ?, ?)",
            (p.case_id, json.dumps(action), ctx.cfg.slack_channel, clock.iso(now)),
        )
        approval_id = cur.lastrowid
        ids.append(approval_id)
        registry.update_case(conn, p.case_id, status="awaiting_approval")
        db.log_event(conn, clock.iso(now), "approval_requested", case_id=p.case_id,
                     detail={"approval_id": approval_id, "action": action})
        rows.append({"id": approval_id, "repo": p.repo, "number": p.number, "title": p.title, "reason": p.reason})
    ts = ctx.gw.slack.post(persona.approvals_schedule(rows))
    conn.execute(f"UPDATE approvals SET slack_ts = ? WHERE id IN ({','.join('?' * len(ids))})", (ts, *ids))
    return ids


def pending(ctx: Context) -> List[Any]:
    return ctx.conn.execute("SELECT * FROM approvals WHERE status = 'pending' ORDER BY id").fetchall()


def decide(ctx: Context, targets: Union[str, Sequence[int]], approve: bool) -> str:
    """Apply Management's decision. `targets` is 'all' or a list of approval ids.
    Posts the outcome to Slack and returns the message text."""
    conn, now = ctx.conn, ctx.now()
    open_rows = {r["id"]: r for r in pending(ctx)}
    wanted = list(open_rows) if targets == "all" else list(targets)
    executed: List[str] = []
    denied: List[str] = []
    failed: List[str] = []
    unknown: List[str] = []

    for approval_id in wanted:
        row = open_rows.get(approval_id)
        if row is None:
            unknown.append(f"A-{approval_id}")
            continue
        action = json.loads(row["action"])
        if not approve:
            _resolve(ctx, row, "denied")
            registry.update_case(conn, row["case_id"], status="dismissed", resolved_at=clock.iso(now))
            db.log_event(conn, clock.iso(now), "denied", actor="owner", case_id=row["case_id"],
                         detail={"approval_id": approval_id})
            denied.append(f"A-{approval_id}")
            continue

        _resolve(ctx, row, "approved")
        db.log_event(conn, clock.iso(now), "approved", actor="owner", case_id=row["case_id"],
                     detail={"approval_id": approval_id})
        try:
            url = _execute(ctx, approval_id, row["case_id"], action)
        except (GatewayError, PolicyError) as e:
            _resolve(ctx, row, "failed")
            db.log_event(conn, clock.iso(now), "action_failed", case_id=row["case_id"],
                         detail={"approval_id": approval_id, "error": str(e)})
            failed.append(f"A-{approval_id}")
            continue
        _resolve(ctx, row, "executed")
        registry.update_case(conn, row["case_id"], status="resolved", resolved_at=clock.iso(now))
        db.log_event(conn, clock.iso(now), "action_executed", case_id=row["case_id"],
                     detail={"approval_id": approval_id, "action": action})
        executed.append(f"A-{approval_id}: closed `{action['repo']}#{action['number']}` "
                        f"“{action['title']}” — {url}")

    text = persona.decision_recorded(executed, denied, failed, unknown)
    ctx.gw.slack.post(text)
    return text


def _execute(ctx: Context, approval_id: int, case_id: str, action: Dict[str, Any]) -> str:
    if action["type"] != "close_issue":
        raise PolicyError(f"Unknown action type {action['type']}")
    gh = ctx.gw.github
    path = f"/repos/{action['repo']}/issues/{action['number']}"
    gh.post(f"{path}/comments", {"body": persona.close_comment(approval_id, case_id, action["reason"])})
    issue = gh.patch(path, {"state": "closed", "state_reason": "not_planned"}, authority=f"approval:{approval_id}")
    return issue.get("html_url", "")


def _resolve(ctx: Context, row: Any, status: str) -> None:
    ctx.conn.execute("UPDATE approvals SET status = ?, resolved_at = ? WHERE id = ?",
                     (status, clock.iso(ctx.now()), row["id"]))


def expire_stale(ctx: Context) -> List[int]:
    """Pending approvals older than 72h (Department time) lapse and count against Management."""
    now, lapsed = ctx.now(), []
    for row in pending(ctx):
        if now - clock.parse_iso(row["requested_at"]) > EXPIRY:
            _resolve(ctx, row, "expired")
            registry.update_case(ctx.conn, row["case_id"], status="open",
                                 summary="Approval lapsed without response from Management.")
            db.log_event(ctx.conn, clock.iso(now), "approval_expired", case_id=row["case_id"],
                         detail={"approval_id": row["id"]})
            lapsed.append(row["id"])
    if lapsed:
        ctx.gw.slack.post(persona.approvals_lapsed(lapsed))
    return lapsed


def count_expired(ctx: Context) -> int:
    return ctx.conn.execute("SELECT COUNT(*) AS n FROM approvals WHERE status = 'expired'").fetchone()["n"]
