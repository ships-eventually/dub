"""Intake audit (SPEC F2): find abandoned repos, take custody, file Notices of Abandonment.

A repo is abandoned when its latest commit on the default branch is older than
DUB_STALE_DAYS (by the Department's clock). We use the commit date, not `pushed_at`,
because the demo repos were seeded with backdated commits on a recent day.

Idempotent: cases dedupe on ref_url, and a repo that already has an open Department
notice never gets a second one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from . import clock, db, persona, registry
from .app import Context
from .gateway import FILING_MARKER


@dataclass
class AuditResult:
    abandoned: List[str] = field(default_factory=list)  # repos newly taken into custody
    inherited: int = 0  # new inherited issue/PR cases
    notices: List[str] = field(default_factory=list)  # notice case ids filed this run
    skipped_active: List[str] = field(default_factory=list)


def is_department_filing(issue: Dict[str, Any]) -> bool:
    return FILING_MARKER in (issue.get("body") or "")


def last_commit_date(ctx: Context, repo: str):
    commits = ctx.gw.github.get(f"/repos/{repo}/commits", {"per_page": 1})
    return clock.parse_iso(commits[0]["commit"]["committer"]["date"])


def audit(ctx: Context) -> AuditResult:
    gh, conn, now = ctx.gw.github, ctx.conn, ctx.now()
    result = AuditResult()

    for repo in ctx.cfg.repos:
        meta = gh.get(f"/repos/{repo}")
        days = (now - last_commit_date(ctx, repo)).days
        if days < ctx.cfg.stale_days:
            result.skipped_active.append(repo)
            continue

        issues = gh.get(f"/repos/{repo}/issues", {"state": "open", "per_page": 100})
        own = [i for i in issues if not is_department_filing(i)]
        existing_notice = next((i for i in issues if is_department_filing(i)
                                and i["title"].startswith("FORM DUB-27b")), None)
        open_prs = sum(1 for i in own if "pull_request" in i)
        open_issues = len(own) - open_prs

        case_id, created = registry.open_case(
            conn, now, kind="abandoned_repo", origin="inherited",
            title=f"Abandoned repository: {repo}", repo=repo, ref_url=meta["html_url"],
            summary=f"Last activity {days} days ago; {open_issues} open issues; {open_prs} open PRs.",
        )
        if created:
            result.abandoned.append(repo)

        for item in own:
            kind = "pull_request" if "pull_request" in item else "issue"
            _, new = registry.open_case(
                conn, now, kind=kind, origin="inherited", title=item["title"], repo=repo,
                ref_url=item["html_url"], parent_id=case_id,
            )
            result.inherited += int(new)

        case = registry.get_case(conn, case_id)
        if case["record_url"]:
            continue  # already filed
        if existing_notice:
            # A notice exists on GitHub but not in our records (e.g. DB was reset): adopt it.
            registry.update_case(conn, case_id, record_url=existing_notice["html_url"])
            continue

        notice_id, _ = registry.open_case(
            conn, now, kind="notice", origin="self",
            title=f"Notice of Abandonment for {repo}", repo=repo, parent_id=case_id,
        )
        issue = gh.post(f"/repos/{repo}/issues", {
            "title": persona.notice_title(case_id),
            "body": persona.notice_body(repo=repo, days=days, open_issues=open_issues,
                                        open_prs=open_prs, case_id=case_id, notice_id=notice_id),
        })
        # The notice stays OPEN until Management acknowledges it: the Department's own
        # paperwork is itself unresolved business (the running joke, counted in `status`).
        registry.update_case(conn, notice_id, ref_url=issue["html_url"],
                             summary="Awaiting acknowledgement by Management.")
        registry.update_case(conn, case_id, record_url=issue["html_url"])
        db.log_event(conn, clock.iso(now), "notice_sent", case_id=notice_id,
                     detail={"repo": repo, "url": issue["html_url"]})
        result.notices.append(notice_id)

    if result.abandoned or result.notices:
        ctx.gw.slack.post(persona.intake_summary(
            repos=result.abandoned, inherited=result.inherited, notices=result.notices))
    db.log_event(conn, clock.iso(now), "audit_completed", detail={
        "abandoned": result.abandoned, "inherited": result.inherited,
        "notices": result.notices, "active": result.skipped_active})
    return result
