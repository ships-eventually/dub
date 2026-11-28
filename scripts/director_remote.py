"""Sprite side of the demo director (see scripts/director.py, which runs on the Mac).

  python scripts/director_remote.py say "<text>" [timeout]
      Post <text> to #dub *as Management* (Slack (User) connector), then wait until the
      Department has finished handling it. Completion is read from the Department's own
      database, never from Slack history: Slack's small read allowance is shared with the
      Department, and spending it here would slow the Department down.
  python scripts/director_remote.py urls
      Print the GitHub URLs the director cuts to (notices, closed issue, reports).

Prints one JSON line.
"""

import json
import sys
import time

import httpx

from dub import db
from dub.config import Config
from dub.gateway import resolve_bases


def _bases(h):
    return resolve_bases(h.get("https://api.sprites.dev/v1/gateway/list").json())


def say(text: str, timeout: float) -> dict:
    cfg = Config.from_env()
    conn = db.connect(cfg.db_path)
    baseline = conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
    with httpx.Client(timeout=30) as h:
        sent = h.post(f"{_bases(h)['slack']}/chat.postMessage",
                      json={"channel": cfg.slack_channel, "text": text}).json()
    if not sent.get("ok"):
        return {"ok": False, "error": sent.get("error")}
    ts, t0 = sent["ts"], time.time()
    while time.time() - t0 < timeout:
        time.sleep(1)
        row = conn.execute("SELECT processed FROM inbox WHERE ts = ?", (ts,)).fetchone()
        done = conn.execute("SELECT detail FROM events WHERE id > ? AND kind = 'tick' ORDER BY id DESC LIMIT 1",
                            (baseline,)).fetchone()
        if row and row["processed"] and done:
            return {"ok": True, "seconds": round(time.time() - t0, 1), "tick": json.loads(done["detail"])}
    return {"ok": False, "error": f"no completed tick within {timeout:g}s", "seconds": round(time.time() - t0, 1)}


def urls() -> dict:
    cfg = Config.from_env()
    conn = db.connect(cfg.db_path)

    def one(sql, *args):
        row = conn.execute(sql, args).fetchone()
        return row[0] if row else None

    approval = conn.execute("SELECT action FROM approvals WHERE status = 'executed' ORDER BY id LIMIT 1").fetchone()
    closed = None
    if approval:
        a = json.loads(approval["action"])
        closed = f"https://github.com/{a['repo']}/issues/{a['number']}"
    return {
        "notice": one("SELECT ref_url FROM cases WHERE kind = 'notice' AND repo LIKE '%loadshedding%' ORDER BY id DESC LIMIT 1"),
        "closed_issue": closed,
        "handover": one("SELECT ref_url FROM cases WHERE kind = 'handover' ORDER BY id DESC LIMIT 1"),
        "investigation": one("SELECT ref_url FROM cases WHERE kind = 'investigation' ORDER BY id DESC LIMIT 1"),
    }


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "say":
        out = say(sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 60)
    elif cmd == "urls":
        out = urls()
    else:
        raise SystemExit(f"unknown command {cmd}")
    print(json.dumps(out))
