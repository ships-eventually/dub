"""Print what the Department posted in #dub since it was founded, plus the Treasury ledger.
Run inside the Sprite from the repo dir:  python scripts/dump.py"""

from dub import db
from dub.app import build
from dub.config import Config

ctx = build(Config.from_env())
since = db.get_state(ctx.conn, "founding_message_ts")
for m in ctx.gw.slack.history(oldest=str(float(since) - 1) if since else None, limit=200):
    who = "DEPARTMENT" if m.get("bot_id") else ("MANAGEMENT" if m.get("user") == ctx.cfg.owner_slack_id else m.get("user"))
    print(f"──── {who}")
    print(m.get("text", ""))

print("\n════ LEDGER")
total = 0.0
for r in ctx.conn.execute("SELECT purpose, tokens_in, tokens_out, cost_usd FROM ledger ORDER BY id"):
    total += r["cost_usd"]
    print(f"{r['purpose']:<40} in={r['tokens_in']:>6} out={r['tokens_out']:>5}  ${r['cost_usd']:.6f}")
print(f"{'TOTAL':<40} {'':>22}  ${total:.6f}")
for e in ctx.conn.execute("SELECT kind, detail FROM events WHERE kind IN ('llm_failed','llm_refused','budget_refused','triage_invalid','command_failed','action_failed')"):
    print("!!", e["kind"], e["detail"])
