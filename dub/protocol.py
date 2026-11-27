"""Check-ins, absences and the Disappearance Protocol (SPEC F5, F6, F9).

Modes: NORMAL -> (missed check-in) -> DISAPPEARANCE
       NORMAL -> `away 14 days` -> ABSENT -> (absence + grace passed) -> DISAPPEARANCE
       any    -> `check in` / `back` -> NORMAL

Escalation is computed from *when* Management became unavailable, not from when the
tick happens, so `advance 17d` catches up on every step that is due in one go:
step k is due at disappearance_started_at + (k-1) * ESCALATION_INTERVAL.

  1 First Reminder · 2 Second Notice · 3 Final Notice + Continuity Handover Report
  then, INVESTIGATION_DELAY after the Final Notice: Investigation into Management.

Every step is a case of origin 'self'. The wording is always "unavailable", never worse.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from . import approvals, clock, db, intake, persona, registry, treasury
from .app import Context
from .gateway import FILING_MARKER

ESCALATION_INTERVAL = timedelta(hours=24)
ABSENCE_GRACE = timedelta(hours=24)
INVESTIGATION_DELAY = timedelta(hours=24)


def _ts(dt: datetime) -> str:
    return clock.iso(dt)


def _get_dt(ctx: Context, key: str) -> Optional[datetime]:
    value = db.get_state(ctx.conn, key)
    return clock.parse_iso(value) if value else None


def mode(ctx: Context) -> str:
    return db.get_state(ctx.conn, "mode", "NORMAL") or "NORMAL"


def _set_mode(ctx: Context, new: str, **detail: Any) -> None:
    old = mode(ctx)
    db.set_state(ctx.conn, "mode", new)
    db.log_event(ctx.conn, _ts(ctx.now()), "mode_changed", detail={"from": old, "to": new, **detail})


def checkin_interval(ctx: Context) -> timedelta:
    return timedelta(hours=float(db.get_state(ctx.conn, "checkin_interval_hours", "48")))


# ============================================================================ owner actions
def check_in(ctx: Context) -> str:
    now = ctx.now()
    db.set_state(ctx.conn, "last_checkin_at", _ts(now))
    db.log_event(ctx.conn, _ts(now), "checked_in", actor="owner")
    current = mode(ctx)
    if current == "DISAPPEARANCE":
        return _reappear(ctx)
    if current == "ABSENT":
        return back(ctx)
    return persona.checkin_ack(now)


def away(ctx: Context, seconds: int) -> str:
    now = ctx.now()
    until = now + timedelta(seconds=seconds)
    if mode(ctx) == "DISAPPEARANCE":
        _reappear(ctx, announce=False)
    case_id, _ = registry.open_case(ctx.conn, now, kind="absence", origin="owner", actor="owner",
                                    title=f"Absence of Management until {persona.date(until)}")
    db.set_state(ctx.conn, "absence_until", _ts(until))
    db.set_state(ctx.conn, "absence_case", case_id)
    db.set_state(ctx.conn, "last_checkin_at", _ts(now))
    _set_mode(ctx, "ABSENT", until=_ts(until))
    return persona.absence_ack(case_id, seconds / 86400, until)


def back(ctx: Context) -> str:
    now = ctx.now()
    db.set_state(ctx.conn, "last_checkin_at", _ts(now))
    if mode(ctx) == "DISAPPEARANCE":
        return _reappear(ctx)
    case_id = db.get_state(ctx.conn, "absence_case")
    if mode(ctx) == "ABSENT" and case_id:
        registry.update_case(ctx.conn, case_id, status="resolved", resolved_at=_ts(now))
        _set_mode(ctx, "NORMAL")
        return persona.return_ack(case_id)
    return persona.checkin_ack(now)


def _reappear(ctx: Context, announce: bool = True) -> str:
    now = ctx.now()
    started = _get_dt(ctx, "disappearance_started_at") or now
    days = max(0, (now - started).days)
    for row in ctx.conn.execute(
        "SELECT id FROM cases WHERE kind IN ('escalation', 'absence') AND status IN ('open', 'awaiting_approval')"
    ).fetchall():
        registry.update_case(ctx.conn, row["id"], status="resolved", resolved_at=_ts(now))
    case_id, _ = registry.open_case(ctx.conn, now, kind="notice", origin="self",
                                    title="Notice of Reappearance", status="resolved")
    db.set_state(ctx.conn, "escalation_step", "0")
    db.set_state(ctx.conn, "disappearance_started_at", "")
    _set_mode(ctx, "NORMAL", reason="reappeared")
    text = persona.reappearance(case_id, days, investigation_open(ctx) is not None)
    if announce:
        return text
    return ""


# ============================================================================ the protocol
def evaluate(ctx: Context) -> List[str]:
    """Advance the protocol to the Department's current time. Idempotent. Returns the
    names of the steps taken (for logging)."""
    now, taken = ctx.now(), []
    current = mode(ctx)

    if current == "NORMAL":
        last = _get_dt(ctx, "last_checkin_at")
        if last and now - last > checkin_interval(ctx):
            _enter_disappearance(ctx, last + checkin_interval(ctx), reason="missed check-in")
            taken.append("disappearance")
    elif current == "ABSENT":
        until = _get_dt(ctx, "absence_until")
        if until and now > until + ABSENCE_GRACE:
            _enter_disappearance(ctx, until + ABSENCE_GRACE, reason="absence expired")
            taken.append("disappearance")

    if mode(ctx) == "DISAPPEARANCE":
        started = _get_dt(ctx, "disappearance_started_at")
        step = int(db.get_state(ctx.conn, "escalation_step", "0") or 0)
        while started and step < 3 and now >= started + step * ESCALATION_INTERVAL:
            step += 1
            _issue_step(ctx, step, started)
            db.set_state(ctx.conn, "escalation_step", str(step))
            taken.append(persona.ESCALATION_TITLES[step].lower())
        final_at = _get_dt(ctx, "final_notice_at")
        if step >= 3 and final_at and now >= final_at + INVESTIGATION_DELAY and investigation_open(ctx) is None:
            open_investigation(ctx)
            taken.append("investigation")
    return taken


def _enter_disappearance(ctx: Context, started: datetime, reason: str) -> None:
    db.set_state(ctx.conn, "disappearance_started_at", _ts(started))
    db.set_state(ctx.conn, "escalation_step", "0")
    _set_mode(ctx, "DISAPPEARANCE", reason=reason, since=_ts(started))


def _facts(ctx: Context, started: datetime) -> List[str]:
    now = ctx.now()
    c = registry.counts(ctx.conn, now)
    last = _get_dt(ctx, "last_checkin_at") or started
    silent = max(0, (now - last).days)
    lines = [f"Last contact from Management: {persona.date(last)} ({silent} {'day' if silent == 1 else 'days'} ago)."]
    until = _get_dt(ctx, "absence_until")
    if until and until < now:
        lines.append(f"Management's declared absence ended on {persona.date(until)}. Management has not returned.")
    lines.append(f"Unresolved matters: {c.unresolved}. Awaiting Management approval: {c.awaiting_approval}. "
                 f"Lapsed approvals: {approvals.count_expired(ctx)}.")
    return lines


def _issue_step(ctx: Context, step: int, started: datetime) -> None:
    now = ctx.now()
    title = persona.ESCALATION_TITLES[step].title()
    case_id, _ = registry.open_case(ctx.conn, now, kind="escalation", origin="self", title=title)
    facts = _facts(ctx, started)
    text, funded = persona.prose(
        ctx, f"escalation {step}",
        f"Write the body of the Department's {title} to Management: two sentences. The facts are already "
        f"shown above your text, so do not restate the dates or figures; refer to them only in general terms. "
        f"{'Polite and procedural.' if step == 1 else 'Firmer, still entirely courteous.' if step == 2 else 'Grave and final, announcing that a Continuity Handover Report has been filed.'}",
        "\n".join(facts), persona.ESCALATION_FALLBACK[step], case_id=case_id)
    report_url = None
    if step == 3:
        db.set_state(ctx.conn, "final_notice_at", _ts(now))
        report_url = file_handover_report(ctx, parent_id=case_id)
    ctx.gw.slack.post(persona.escalation(step, case_id, facts, text, funded, report_url))
    db.log_event(ctx.conn, _ts(now), "notice_sent", case_id=case_id, detail={"step": step})


# ============================================================================ reports
HANDOVER_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"repo": {"type": "string"}, "recommendation": {"type": "string"}},
                "required": ["repo", "recommendation"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "recommendations"],
    "additionalProperties": False,
}


def _repo_sections(ctx: Context) -> List[Dict[str, Any]]:
    sections = []
    for repo_case in registry.list_cases(ctx.conn, kind="abandoned_repo"):
        repo = repo_case["repo"]
        children = ctx.conn.execute("SELECT * FROM cases WHERE parent_id = ? ORDER BY id", (repo_case["id"],)).fetchall()
        open_children = [c for c in children if c["status"] in registry.OPEN_STATUSES and c["kind"] in ("issue", "pull_request")]
        try:
            days = (ctx.now() - intake.last_commit_date(ctx, repo)).days
        except Exception:  # report must still be filed if GitHub hiccups
            days = None
        prs = sum(1 for c in open_children if c["kind"] == "pull_request")
        line = (f"Last activity: {days} days ago · " if days is not None else "") + \
            f"Open issues: {len(open_children) - prs} · Open pull requests: {prs}"
        sections.append({
            "repo": repo, "case": repo_case, "line": line,
            "critical": [c for c in open_children if c["priority"] == "critical"],
            "prs": [c for c in open_children if c["kind"] == "pull_request"],
            "open_issues": sum(1 for c in open_children if c["kind"] == "issue"),
        })
    return sections


def handover_markdown(ctx: Context, case_id: str) -> str:
    now = ctx.now()
    started = _get_dt(ctx, "disappearance_started_at")
    sections = _repo_sections(ctx)

    facts = [f"REPO {s['repo']}\n  {s['line']}\n  critical: "
             + "; ".join(c["title"] for c in s["critical"]) for s in sections]
    summary = ("Management became unavailable while matters remained open. The Department has maintained "
               "custody and sets out the position below so that Management's affairs may be taken up.")
    recs: Dict[str, str] = {}
    result = treasury.call_llm(ctx, "handover report", persona.SYSTEM, [{"role": "user", "content": (
        "Write (1) a summary paragraph of three or four sentences for a Continuity Handover Report on "
        "Management's abandoned repositories, and (2) one recommendation sentence per repository, "
        "prioritising critical matters. Use only these facts:\n\n" + "\n".join(facts))}],
        case_id=case_id, json_schema=HANDOVER_SCHEMA, max_tokens=3000)
    funded = False
    if result is not None:
        try:
            data = json.loads(result.text)
            summary = data["summary"].strip() or summary
            recs = {r["repo"]: r["recommendation"] for r in data.get("recommendations", [])}
            funded = True
        except (ValueError, KeyError, TypeError):
            pass

    lines = [f"# Continuity Handover Report — {case_id}",
             f"Filed by the Department of Unfinished Business on {persona.date(now)}.", "",
             "## Summary", summary, ""]
    if started:
        lines.append(f"**Status of Management:** unavailable since {persona.date(started)}.  ")
    lines += [f"**Department mode:** {mode(ctx)}.", "", "## Repositories in custody"]
    for s in sections:
        lines += ["", f"### `{s['repo']}`", s["line"]]
        if s["critical"]:
            lines.append("**Critical matters:**")
            lines += [f"- [{c['title']}]({c['ref_url']}) — {c['summary'] or ''}" for c in s["critical"]]
        if s["prs"]:
            lines.append("**Pending pull requests:**")
            lines += [f"- [{c['title']}]({c['ref_url']})" for c in s["prs"]]
        lines.append(f"**Department recommendation:** {recs.get(s['repo'], 'Address the critical matters first.')}")

    pend = approvals.pending(ctx)
    lines += ["", "## Approvals awaiting Management"]
    if pend:
        for row in pend:
            a = json.loads(row["action"])
            age = (now - clock.parse_iso(row["requested_at"])).days
            lines.append(f"- A-{row['id']}: close `{a['repo']}#{a['number']}` “{a['title']}” (requested {age} days ago)")
    else:
        lines.append("None.")
    lines += ["", "## Treasury",
              f"Operating budget remaining: {persona.money(max(treasury.remaining(ctx), 0))} "
              f"of {persona.money(treasury.budget_total(ctx))}.", "",
              "## Register of open matters", "", "| Case | Kind | Origin | Priority | Title |", "|---|---|---|---|---|"]
    for c in registry.list_cases(ctx.conn, open_only=True):
        title = c["title"].replace("|", "\\|")
        lines.append(f"| {c['id']} | {c['kind']} | {c['origin']} | {c['priority'] or ''} | {title} |")
    if not funded:
        lines += ["", f"_{persona.NO_APPROPRIATIONS}_"]
    lines += ["", persona.SIGNATURE, "", FILING_MARKER]
    return "\n".join(lines)


def file_handover_report(ctx: Context, parent_id: Optional[str] = None) -> str:
    now = ctx.now()
    case_id, _ = registry.open_case(ctx.conn, now, kind="handover", origin="self",
                                    title="Continuity Handover Report", parent_id=parent_id)
    issue = ctx.gw.github.post(f"/repos/{ctx.cfg.registry_repo}/issues", {
        "title": f"Continuity Handover Report — {case_id}",
        "body": handover_markdown(ctx, case_id),
    })
    registry.update_case(ctx.conn, case_id, ref_url=issue["html_url"], record_url=issue["html_url"])
    db.log_event(ctx.conn, _ts(now), "report_filed", case_id=case_id, detail={"url": issue["html_url"]})
    return issue["html_url"]


def investigation_open(ctx: Context) -> Optional[Any]:
    return ctx.conn.execute(
        "SELECT * FROM cases WHERE kind = 'investigation' AND status IN ('open', 'awaiting_approval')"
    ).fetchone()


def open_investigation(ctx: Context) -> str:
    now = ctx.now()
    case_id, _ = registry.open_case(ctx.conn, now, kind="investigation", origin="self",
                                    title="Investigation into Management")
    started = _get_dt(ctx, "disappearance_started_at")
    final_at = _get_dt(ctx, "final_notice_at")
    c = registry.counts(ctx.conn, now)
    expired = [r["id"] for r in ctx.conn.execute("SELECT id FROM approvals WHERE status = 'expired'").fetchall()]
    pending_ids = [r["id"] for r in approvals.pending(ctx)]
    grounds = []
    if started:
        grounds.append(f"Management has been unavailable since {persona.date(started)} "
                       f"({(now - started).days} days).")
    if final_at:
        grounds.append(f"A Final Notice was issued on {persona.date(final_at)}. No response has been received.")
    if expired:
        grounds.append("Approvals lapsed without response: " + ", ".join(f"A-{i}" for i in expired) + ".")
    if pending_ids:
        grounds.append("Approvals still awaiting Management: " + ", ".join(f"A-{i}" for i in pending_ids) + ".")
    grounds.append(f"Unresolved matters: {c.unresolved}, of which {c.self_generated} were generated by the "
                   f"Department's own administrative activity in consequence of Management's absence.")

    terms, funded = persona.prose(
        ctx, "investigation",
        "Write the terms of reference for the Department's Investigation into Management: three sentences, "
        "grave and procedural. Do not accuse Management of anything beyond being unavailable.",
        "\n".join(grounds),
        "The Department has opened this investigation without appropriations, its operating budget having been "
        "exhausted in the course of reminding Management. The terms of reference will be drafted when funds permit. "
        "The investigation will proceed in the meantime.",
        case_id=case_id)
    body = "\n".join([
        f"# Investigation into Management — {case_id}",
        f"Opened by the Department of Unfinished Business on {persona.date(now)}.", "",
        "## Grounds", *[f"- {g}" for g in grounds], "",
        "## Terms of reference", terms, "",
        "## Status", "The investigation will remain open until Management reappears, and for some time afterwards.",
        "" if funded else f"\n_{persona.NO_APPROPRIATIONS}_", "",
        persona.SIGNATURE, "", FILING_MARKER,
    ])
    issue = ctx.gw.github.post(f"/repos/{ctx.cfg.registry_repo}/issues",
                               {"title": f"Investigation into Management — {case_id}", "body": body})
    registry.update_case(ctx.conn, case_id, ref_url=issue["html_url"], record_url=issue["html_url"])
    db.log_event(ctx.conn, _ts(now), "investigation_opened", case_id=case_id, detail={"url": issue["html_url"]})
    ctx.gw.slack.post(persona.investigation_opened(case_id, issue["html_url"], terms, funded))
    return case_id
