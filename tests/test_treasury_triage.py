import json

import pytest

from dub import admin, commands, db, engine, intake, persona, registry, treasury, triage
from dub.app import build
from dub.gateway import fake_gateway
from dub.llm import FakeLLM


def _ctx_with(cfg, llm):
    return build(cfg, gw=fake_gateway(cfg.allowed_repos, cfg.slack_channel, llm=llm), conn=db.connect_memory())


def test_ledger_records_real_cost(ctx):
    r = treasury.call_llm(ctx, "test", "sys", [{"role": "user", "content": "x" * 400}])
    row = ctx.conn.execute("SELECT * FROM ledger").fetchone()
    expected = r.input_tokens * ctx.cfg.price_in + r.output_tokens * ctx.cfg.price_out
    assert row["cost_usd"] == pytest.approx(expected)
    assert treasury.remaining(ctx) == pytest.approx(ctx.cfg.budget_usd - expected)


def test_budget_refusal_falls_back_to_template(ctx):
    db.set_state(ctx.conn, "budget_usd", "0")
    text, funded = persona.prose(ctx, "p", "instr", "facts", "FALLBACK")
    assert (text, funded) == ("FALLBACK", False)
    assert ctx.gw.llm.calls == []
    assert ctx.conn.execute("SELECT COUNT(*) AS n FROM events WHERE kind = 'budget_refused'").fetchone()["n"] == 1


def test_unfunded_escalation_says_so(ctx):
    admin.init(ctx)
    db.set_state(ctx.conn, "budget_usd", "0")
    ctx.gw.slack.owner_says("advance 49h", ctx.cfg.owner_slack_id)
    engine.tick(ctx)
    reminder = next(p for p in ctx.gw.slack.posted if p.startswith("*FIRST REMINDER*"))
    assert persona.ESCALATION_FALLBACK[1] in reminder
    assert persona.NO_APPROPRIATIONS in reminder


def test_llm_failure_falls_back(cfg):
    ctx = _ctx_with(cfg, FakeLLM(fail=True))
    text, funded = persona.prose(ctx, "p", "i", "f", "FALLBACK")
    assert (text, funded) == ("FALLBACK", False)
    assert ctx.conn.execute("SELECT COUNT(*) AS n FROM ledger").fetchone()["n"] == 0


def test_triage_invalid_json_means_routine(cfg):
    ctx = _ctx_with(cfg, FakeLLM(responder=lambda s, m, schema: "not json"))
    intake.audit(ctx)
    totals = triage.run(ctx)
    assert totals == {"critical": 0, "routine": 16, "abandon": 0}
    assert ctx.conn.execute("SELECT COUNT(*) AS n FROM approvals").fetchone()["n"] == 0


def test_pull_requests_are_never_abandoned(cfg):
    def abandon_everything(system, messages, schema):
        import re
        nums = re.findall(r"^#(\d+) ", messages[0]["content"], re.M)
        return json.dumps({"items": [{"number": int(n), "priority": "abandon", "reason": "r"} for n in nums]})

    ctx = _ctx_with(cfg, FakeLLM(responder=abandon_everything))
    intake.audit(ctx)
    triage.run(ctx)
    pr = registry.list_cases(ctx.conn, kind="pull_request")[0]
    assert pr["priority"] == "routine"
    assert ctx.conn.execute("SELECT COUNT(*) AS n FROM approvals").fetchone()["n"] == 15


@pytest.mark.parametrize("text,name,arg", [
    ("check in", "checkin", None), ("Check-in", "checkin", None),
    ("away 14 days", "away", 14 * 86400), ("away for 2 weeks", "away", 14 * 86400), ("away 36h", "away", 36 * 3600),
    ("back", "back", None), ("Status?", "status", None), ("report", "report", None),
    ("advance 17d", "advance", 17 * 86400), ("advance 1 day", "advance", 86400),
    ("approve 3", "approve", [3]), ("approve A-3, A-5", "approve", [3, 5]), ("approve all", "approve", "all"),
    ("deny 4", "deny", [4]), ("<@U123> audit", "audit", None),
])
def test_command_parsing(text, name, arg):
    cmd = commands.parse(text)
    assert cmd.name == name and cmd.arg == arg


def test_free_text_is_not_a_command():
    assert commands.parse("please fix the braai planner") is None
