"""Slack events (push) and the polling fallback's rate-limit backoff."""

import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient

from dub import admin, commands, db, engine, web
from tests.conftest import CHANNEL, OWNER_SLACK

SECRET = "test-signing-secret"


def signed(body: dict, secret=SECRET, ts=None):
    raw = json.dumps(body).encode()
    ts = str(int(ts if ts is not None else time.time()))
    sig = "v0=" + hmac.new(secret.encode(), b"v0:" + ts.encode() + b":" + raw, hashlib.sha256).hexdigest()
    return raw, {"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig, "Content-Type": "application/json"}


def event(text, user=OWNER_SLACK, ts="1800000000.000100", **extra):
    return {"type": "event_callback", "event": {"type": "message", "channel": CHANNEL, "user": user,
                                                "text": text, "ts": ts, **extra}}


def client(ctx, monkeypatch):
    ctx.cfg.slack_signing_secret = SECRET
    monkeypatch.setattr(web, "_ctx", ctx)
    return TestClient(web.app)


def test_url_verification(ctx, monkeypatch):
    raw, headers = signed({"type": "url_verification", "challenge": "abc123"})
    r = client(ctx, monkeypatch).post("/slack/events", content=raw, headers=headers)
    assert r.json() == {"challenge": "abc123"}


def test_rejects_bad_or_stale_signatures(ctx, monkeypatch):
    c = client(ctx, monkeypatch)
    raw, headers = signed(event("status"), secret="wrong")
    assert c.post("/slack/events", content=raw, headers=headers).status_code == 401
    raw, headers = signed(event("status"), ts=time.time() - 3600)
    assert c.post("/slack/events", content=raw, headers=headers).status_code == 401
    assert c.post("/slack/events", content=b"{}").status_code == 401


def test_event_is_handled_with_at_most_one_catch_up_read(ctx, monkeypatch):
    admin.init(ctx)
    c = client(ctx, monkeypatch)
    for i in range(3):  # three quick messages
        raw, headers = signed(event("status", ts=f"18000000{i:02d}.000100"))
        assert c.post("/slack/events", content=raw, headers=headers).status_code == 200
    assert sum(p.startswith("*STATUS OF THE DEPARTMENT*") for p in ctx.gw.slack.posted) == 3
    assert ctx.gw.slack.history_calls == 1  # catch-up reads are throttled to one per 20 s


def test_lost_event_is_caught_up_by_the_next_one(ctx, monkeypatch):
    admin.init(ctx)
    ctx.gw.slack.owner_says("away 14 days", OWNER_SLACK)  # Slack never delivered this event
    ts = ctx.gw.slack.owner_says("status", OWNER_SLACK)
    raw, headers = signed(event("status", ts=ts))
    client(ctx, monkeypatch).post("/slack/events", content=raw, headers=headers)
    posted = ctx.gw.slack.posted
    assert any(p.startswith("*APPLICATION RECEIVED.*") for p in posted)  # the lost one, recovered
    assert sum(p.startswith("*STATUS OF THE DEPARTMENT*") for p in posted) == 1


def test_slack_retries_are_not_processed_twice(ctx, monkeypatch):
    admin.init(ctx)
    c = client(ctx, monkeypatch)
    for _ in range(3):  # Slack re-delivers when it doesn't hear back in time
        raw, headers = signed(event("away 14 days"))
        c.post("/slack/events", content=raw, headers=headers)
    assert sum(p.startswith("*APPLICATION RECEIVED.*") for p in ctx.gw.slack.posted) == 1


def test_ignores_bots_strangers_other_channels_and_edits(ctx, monkeypatch):
    admin.init(ctx)
    c = client(ctx, monkeypatch)
    n = len(ctx.gw.slack.posted)
    for body in (event("status", user="U0STRANGER", ts="1800000000.1"),
                 event("status", user="U0DEPTBOT", ts="1800000000.2", bot_id="B1"),  # the Department itself
                 event("status", ts="1800000000.3", subtype="message_changed"),
                 {"type": "event_callback", "event": {"type": "message", "channel": "C0OTHER",
                                                      "user": OWNER_SLACK, "text": "status", "ts": "1800000000.4"}}):
        raw, headers = signed(body)
        assert c.post("/slack/events", content=raw, headers=headers).status_code == 200
    assert len(ctx.gw.slack.posted) == n


def test_polling_backs_off_when_rate_limited(ctx):
    admin.init(ctx)
    ctx.gw.slack.owner_says("status", OWNER_SLACK)
    ctx.gw.slack.ratelimit_next = 1
    r = engine.tick(ctx)
    assert r.messages == 0 and ctx.gw.slack.history_calls == 1
    engine.tick(ctx)  # still inside retry-after: Slack is not asked again
    assert ctx.gw.slack.history_calls == 1
    db.set_state(ctx.conn, "slack_backoff_until", "0")  # retry-after has passed
    assert engine.tick(ctx).messages == 1
    assert ctx.gw.slack.posted[-1].startswith("*STATUS OF THE DEPARTMENT*")


def test_event_then_poll_does_not_duplicate(ctx, monkeypatch):
    admin.init(ctx)
    ts = ctx.gw.slack.owner_says("status", OWNER_SLACK)  # the message exists in history too
    raw, headers = signed(event("status", ts=ts))
    client(ctx, monkeypatch).post("/slack/events", content=raw, headers=headers)
    engine.tick(ctx)  # a heartbeat poll later must not answer it again
    assert sum(p.startswith("*STATUS OF THE DEPARTMENT*") for p in ctx.gw.slack.posted) == 1


def test_owner_message_sent_through_an_app_is_obeyed(ctx, monkeypatch):
    """Slack (User) connector posts carry a bot_id but Management's user ID."""
    admin.init(ctx)
    raw, headers = signed(event("status", bot_id="BSPRITES"))
    client(ctx, monkeypatch).post("/slack/events", content=raw, headers=headers)
    assert ctx.gw.slack.posted[-1].startswith("*STATUS OF THE DEPARTMENT*")
