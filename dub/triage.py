"""Triage (SPEC F3): classify inherited issues as critical / routine / abandon.

One LLM call per repo, with structured output so the reply is guaranteed JSON. Anything
invalid or missing falls back to 'routine'. Only *issues* may be proposed for closure;
pull requests are never abandoned by the Department.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from . import approvals, clock, db, persona, registry, treasury
from .app import Context

PRIORITIES = ("critical", "routine", "abandon")

SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "number": {"type": "integer"},
                    "priority": {"type": "string", "enum": list(PRIORITIES)},
                    "reason": {"type": "string"},
                },
                "required": ["number", "priority", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}

INSTRUCTION = """Triage the open matters in the repository below. For each one, assign exactly one priority:
- critical: a security exposure (for example a leaked credential), data loss, or a defect that breaks the core function for every user.
- abandon: safe to close without further work: speculative or joke feature requests, requests outside the project's purpose, or matters with no realistic prospect of action.
- routine: everything else, including defects of limited impact and dependency updates.
Pull requests are never "abandon".
For each, give the grounds as one short formal clause of at most 12 words, without a subject such as "The Department notes" (for example: "Outside the project's stated purpose; no realistic prospect of action."). Return every matter listed."""


def _number_from_url(url: str) -> int:
    return int(url.rstrip("/").rsplit("/", 1)[-1])


def run(ctx: Context) -> Dict[str, int]:
    """Triage every untriaged inherited issue/PR. Returns counts by priority."""
    conn, gh = ctx.conn, ctx.gw.github
    untriaged = conn.execute(
        """SELECT * FROM cases WHERE kind IN ('issue', 'pull_request') AND priority IS NULL
           AND status IN ('open', 'awaiting_approval') ORDER BY repo, id"""
    ).fetchall()
    totals = {p: 0 for p in PRIORITIES}
    if not untriaged:
        return totals

    by_repo: Dict[str, List[Any]] = {}
    for row in untriaged:
        by_repo.setdefault(row["repo"], []).append(row)

    proposals: List[approvals.Proposal] = []
    for repo, rows in by_repo.items():
        bodies = {i["number"]: (i.get("body") or "") for i in
                  gh.get(f"/repos/{repo}/issues", {"state": "open", "per_page": 100})}
        listing = []
        cases_by_number = {}
        for row in rows:
            number = _number_from_url(row["ref_url"])
            cases_by_number[number] = row
            body = " ".join(bodies.get(number, "").split())[:500]
            listing.append(f"#{number} [{row['kind']}] {row['title']}\n    {body or '(no description)'}")
        prompt = f"{INSTRUCTION}\n\nRepository: {repo}\n\n" + "\n".join(listing)

        result = treasury.call_llm(ctx, f"triage {repo}", persona.SYSTEM,
                                   [{"role": "user", "content": prompt}], json_schema=SCHEMA, max_tokens=4000)
        verdicts: Dict[int, Dict[str, str]] = {}
        if result is not None:
            try:
                for item in json.loads(result.text).get("items", []):
                    if item.get("number") in cases_by_number and item.get("priority") in PRIORITIES:
                        verdicts[item["number"]] = item
            except (ValueError, AttributeError):
                db.log_event(conn, clock.iso(ctx.now()), "triage_invalid", detail={"repo": repo})

        for number, row in cases_by_number.items():
            v = verdicts.get(number, {"priority": "routine",
                                      "reason": "Triage could not be completed; the matter is treated as routine."})
            priority = v["priority"]
            if priority == "abandon" and row["kind"] != "issue":
                priority = "routine"
            registry.update_case(conn, row["id"], priority=priority, summary=v["reason"])
            totals[priority] += 1
            if priority == "abandon":
                proposals.append(approvals.Proposal(row["id"], repo, number, row["title"], v["reason"]))

        db.log_event(conn, clock.iso(ctx.now()), "triaged", detail={"repo": repo, "n": len(rows),
                                                                     "llm": result is not None})
    approvals.propose(ctx, proposals)
    return totals
