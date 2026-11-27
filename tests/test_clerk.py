"""The Clerk's tool loop, driven by a scripted model that really emits tool_use blocks."""

import json
from typing import List

from dub import admin, clerk, db, engine, intake, registry, triage
from dub.app import build
from dub.gateway import fake_gateway
from dub.llm import LLMResult


class ScriptedLLM:
    """Returns the queued turns in order; records what it was sent."""

    def __init__(self, turns: List[LLMResult]):
        self.turns = list(turns)
        self.calls = []

    def complete(self, **kw):
        self.calls.append(kw)
        return self.turns.pop(0)


def tool_turn(name, args, call_id="tu_1"):
    return LLMResult(text="", input_tokens=500, output_tokens=40, stop_reason="tool_use", model="m",
                     content=[{"type": "thinking", "thinking": "", "signature": "sig", "extra": None},
                              {"type": "tool_use", "id": call_id, "name": name, "input": args}])


def text_turn(text):
    return LLMResult(text=text, input_tokens=600, output_tokens=60, stop_reason="end_turn", model="m",
                     content=[{"type": "text", "text": text, "citations": None}])


def make(cfg, turns):
    llm = ScriptedLLM(turns)
    ctx = build(cfg, gw=fake_gateway(cfg.allowed_repos, cfg.slack_channel, llm=llm), conn=db.connect_memory())
    return ctx, llm


def test_clerk_looks_things_up_before_answering(cfg):
    ctx, llm = make(cfg, [tool_turn("repo_summary", {"repo": "ships-eventually/loadshedding-notifier"}),
                          text_turn("The most urgent matter is the exposed API key.")])
    intake.audit(ctx)
    reply = clerk.answer(ctx, "what is most urgent?", "DUB-2026-0099")
    assert reply == "The most urgent matter is the exposed API key."
    second = llm.calls[1]["messages"]
    assert second[1]["role"] == "assistant"
    assert second[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig"}  # replayed, nulls stripped
    result = json.loads(second[2]["content"][0]["content"])
    assert result["repo"] == "ships-eventually/loadshedding-notifier" and result["open_matters"]
    assert ctx.conn.execute("SELECT COUNT(*) AS n FROM ledger WHERE purpose = 'clerk'").fetchone()["n"] == 2


def test_clerk_can_only_propose_closures(cfg):
    ctx, _ = make(cfg, [])
    intake.audit(ctx)
    issue = next(c for c in registry.list_cases(ctx.conn, kind="issue") if c["title"] == "Add dark mode")
    ctx.gw.llm.turns = [tool_turn("request_approval", {"case_id": issue["id"], "reason": "No interface exists."}),
                        text_turn("A-1 awaits Management's approval.")]
    clerk.answer(ctx, "close the dark mode issue", "DUB-2026-0099")
    row = ctx.conn.execute("SELECT status, action FROM approvals").fetchone()
    assert row["status"] == "pending" and json.loads(row["action"])["title"] == "Add dark mode"
    gh_issue = next(i for i in ctx.gw.github.world["repos"]["ships-eventually/loadshedding-notifier"]["issues"]
                    if i["title"] == "Add dark mode")
    assert gh_issue["state"] == "open"  # nothing closed without `approve`
    assert ctx.gw.slack.posted[-1].startswith("*SCHEDULE OF PROPOSED CLOSURES*")


def test_request_approval_refuses_pull_requests(ctx):
    intake.audit(ctx)
    pr = registry.list_cases(ctx.conn, kind="pull_request")[0]
    assert "error" in clerk.run_tool(ctx, "request_approval", {"case_id": pr["id"], "reason": "r"})
    assert ctx.conn.execute("SELECT COUNT(*) AS n FROM approvals").fetchone()["n"] == 0


def test_runaway_tool_loop_gives_up(cfg):
    ctx, _ = make(cfg, [tool_turn("department_status", {}, f"tu_{i}") for i in range(clerk.MAX_ROUNDS)])
    assert clerk.answer(ctx, "status please", "DUB-2026-0099") is None


def test_tools_are_read_only_views(ctx):
    intake.audit(ctx)
    triage.run(ctx)
    before = ctx.conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"]
    clerk.run_tool(ctx, "list_cases", {"kind": "issue", "priority": "critical", "open_only": True})
    clerk.run_tool(ctx, "get_case", {"case_id": "DUB-2026-0001"})
    clerk.run_tool(ctx, "department_status", {})
    clerk.run_tool(ctx, "repo_summary", {"repo": "ships-eventually/braai-planner"})
    assert ctx.conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"] == before
    assert "error" in clerk.run_tool(ctx, "repo_summary", {"repo": "someone-else/production-app"})
    assert "error" in clerk.run_tool(ctx, "delete_everything", {})
