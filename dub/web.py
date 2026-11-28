"""HTTP face of the Department, on port 8080 (the Sprite URL routes there).

  GET  /        read-only "Registry of the Department" page (database only, no gateway calls)
  GET  /health  liveness
  POST /tick    run engine.tick(); requires header X-DUB-Key: $DUB_TICK_KEY
  POST /slack/events
                Slack Events API (the "DUB Inbox" app). Slack pushes each #dub message here,
                which wakes the Sprite; we verify the signature, queue the message, answer
                200 at once (Slack allows 3 s), then tick in the background.

Registered as a Sprite service, so an inbound request (e.g. the GitHub Actions
heartbeat) starts it after a cold wake.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import threading
import time
from typing import Optional

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse

from . import admin, commands, db, engine, sprite
from .app import Context, build
from .config import Config

app = FastAPI(title="Department of Unfinished Business", docs_url=None, redoc_url=None)
_lock = threading.Lock()
_ctx: Optional[Context] = None


_ctx_inode: Optional[int] = None


def _inode(path) -> Optional[int]:
    try:
        return path.stat().st_ino
    except FileNotFoundError:
        return None


def context() -> Context:
    """The process-wide Context. Safety net: if the database file is ever replaced (it
    shouldn't be; demo-reset empties it in place), reopen instead of writing to a
    deleted copy. That happened in rehearsal and a message vanished."""
    global _ctx, _ctx_inode
    if _ctx is not None and _inode(_ctx.cfg.db_path) != _ctx_inode:
        # Don't close the old connection: SQLite would remove the -wal file by name,
        # which may now belong to the new database.
        _ctx = None
    if _ctx is None:
        cfg = Config.from_env()
        conn = db.connect(cfg.db_path)
        # The gateway is resolved lazily by build(); a status page view never needs it.
        _ctx = build(cfg, conn=conn)
        _ctx_inode = _inode(cfg.db_path)
    return _ctx


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.post("/tick")
def tick(x_dub_key: str = Header(default="")) -> dict:
    ctx = context()
    if not ctx.cfg.tick_key or not hmac.compare_digest(x_dub_key, ctx.cfg.tick_key):
        raise HTTPException(status_code=401, detail="The Department does not recognise this authority.")
    with sprite.keep_awake("dub-heartbeat"), _lock:
        r = engine.tick(ctx)
    return {"messages": r.messages, "lapsed": r.lapsed, "triaged": r.triaged, "protocol": r.protocol}


def verify_slack(secret: str, timestamp: str, body: bytes, signature: str, now: Optional[float] = None) -> bool:
    """Slack request signing v0: HMAC-SHA256 over 'v0:{timestamp}:{body}', max 5 minutes old."""
    if not (secret and timestamp and signature):
        return False
    try:
        if abs((now or time.time()) - int(timestamp)) > 300:
            return False
    except ValueError:
        return False
    base = b"v0:" + timestamp.encode() + b":" + body
    expected = "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def _tick_from_event(hold_name: str) -> None:
    try:
        ctx = context()
        with _lock:
            engine.tick(ctx, poll_min_interval=commands.POLL_MIN_INTERVAL)
    finally:
        sprite.release(hold_name)


@app.post("/slack/events")
async def slack_events(request: Request, background: BackgroundTasks,
                       x_slack_request_timestamp: str = Header(default=""),
                       x_slack_signature: str = Header(default="")) -> dict:
    ctx = context()
    body = await request.body()
    if not verify_slack(ctx.cfg.slack_signing_secret, x_slack_request_timestamp, body, x_slack_signature):
        raise HTTPException(status_code=401, detail="Signature not recognised by the Department.")
    payload = json.loads(body)
    if payload.get("type") == "url_verification":
        return {"challenge": payload.get("challenge")}
    event = payload.get("event") or {}
    if (payload.get("type") == "event_callback" and event.get("type") == "message"
            and event.get("channel") == ctx.cfg.slack_channel
            and not event.get("subtype") and not event.get("bot_id")):
        with _lock:
            new = commands.enqueue(ctx, event["ts"], event.get("user"), event.get("text", ""), "event")
        if new:
            hold_name = "dub-event-" + event["ts"].replace(".", "-")
            sprite.hold(hold_name)  # before the 200 goes out: no gap for the Sprite to pause in
            background.add_task(_tick_from_event, hold_name)
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def registry_page() -> str:
    ctx = context()
    with _lock:
        status = html.escape(admin.status_text(ctx).replace("*", ""))
        events = ctx.conn.execute("SELECT ts, case_id, actor, kind, detail FROM events ORDER BY id DESC LIMIT 20").fetchall()
    rows = "".join(
        f"<tr><td>{html.escape(e['ts'])}</td><td>{html.escape(e['case_id'] or '')}</td>"
        f"<td>{html.escape(e['actor'])}</td><td>{html.escape(e['kind'])}</td>"
        f"<td><code>{html.escape(_short(e['detail']))}</code></td></tr>" for e in events)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Registry of the Department of Unfinished Business</title>
<style>
 body{{font:15px/1.5 Georgia,serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#222;background:#fbfaf6}}
 h1{{font-size:1.4rem;border-bottom:3px double #222;padding-bottom:.4rem;letter-spacing:.02em}}
 pre{{background:#fff;border:1px solid #ccc;padding:1rem;white-space:pre-wrap}}
 table{{border-collapse:collapse;width:100%;font-size:13px}} td{{border-top:1px solid #ddd;padding:.3rem .4rem;vertical-align:top}}
 code{{font-size:12px;color:#555}}
</style></head><body>
<h1>Registry of the Department of Unfinished Business</h1>
<pre>{status}</pre>
<h2 style="font-size:1.1rem">Permanent register — last 20 entries</h2>
<table>{rows}</table>
<p style="font-size:12px;color:#777">This register is maintained by the Department. Members of the public may not file matters here.</p>
</body></html>"""


def _short(detail: Optional[str]) -> str:
    if not detail:
        return ""
    try:
        text = json.dumps(json.loads(detail), ensure_ascii=False)
    except ValueError:
        text = detail
    return text if len(text) <= 160 else text[:157] + "..."
