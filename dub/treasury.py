"""The Treasury (SPEC F7). Every LLM call goes through call_llm().

Deliberately simple: refuse when the budget is spent, otherwise call and record the real
cost from the token counts. A refused or failed call returns None, and callers fall back
to the persona templates — the demo never depends on the model answering.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import clock, db
from .app import Context
from .llm import LLMError, LLMResult


def budget_total(ctx: Context) -> float:
    return float(db.get_state(ctx.conn, "budget_usd", str(ctx.cfg.budget_usd)))


def spent(ctx: Context) -> float:
    return ctx.conn.execute("SELECT COALESCE(SUM(cost_usd), 0) AS s FROM ledger").fetchone()["s"]


def remaining(ctx: Context) -> float:
    return budget_total(ctx) - spent(ctx)


def call_llm(ctx: Context, purpose: str, system: str, messages: List[Dict[str, Any]], *,
             case_id: Optional[str] = None, max_tokens: int = 4000,
             json_schema: Optional[Dict[str, Any]] = None,
             tools: Optional[List[Dict[str, Any]]] = None) -> Optional[LLMResult]:
    ts = clock.iso(ctx.now())
    if ctx.gw.llm is None:
        return None
    if remaining(ctx) <= 0:
        db.log_event(ctx.conn, ts, "budget_refused", case_id=case_id,
                     detail={"purpose": purpose, "remaining": round(remaining(ctx), 6)})
        return None
    try:
        result = ctx.gw.llm.complete(model=ctx.cfg.model, system=system, messages=messages,
                                     max_tokens=max_tokens, json_schema=json_schema, tools=tools)
    except LLMError as e:
        db.log_event(ctx.conn, ts, "llm_failed", case_id=case_id, detail={"purpose": purpose, "error": str(e)})
        return None
    cost = result.input_tokens * ctx.cfg.price_in + result.output_tokens * ctx.cfg.price_out
    ctx.conn.execute(
        "INSERT INTO ledger(ts, case_id, purpose, model, tokens_in, tokens_out, cost_usd) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ts, case_id, purpose, result.model, result.input_tokens, result.output_tokens, cost),
    )
    if result.stop_reason == "refusal":
        db.log_event(ctx.conn, ts, "llm_refused", case_id=case_id, detail={"purpose": purpose})
        return None
    return result
