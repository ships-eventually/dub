from fastapi.testclient import TestClient

from dub import admin, web
from dub.app import Context


def _client(ctx, monkeypatch, key="s3cret"):
    ctx.cfg.tick_key = key
    monkeypatch.setattr(web, "_ctx", ctx)
    return TestClient(web.app)


def test_status_page_needs_no_gateway(cfg, monkeypatch):
    from dub import db

    def boom():
        raise AssertionError("status page must not touch the network")

    ctx = Context(cfg, db.connect_memory(), boom)
    from dub.app import default_state
    db.ensure_defaults(ctx.conn, default_state(cfg))
    r = _client(ctx, monkeypatch).get("/")
    assert r.status_code == 200 and "Registry of the Department" in r.text


def test_tick_requires_the_key(ctx, monkeypatch):
    admin.init(ctx)
    client = _client(ctx, monkeypatch)
    assert client.post("/tick").status_code == 401
    assert client.post("/tick", headers={"X-DUB-Key": "wrong"}).status_code == 401
    ok = client.post("/tick", headers={"X-DUB-Key": "s3cret"})
    assert ok.status_code == 200 and "protocol" in ok.json()


def test_tick_refuses_when_no_key_configured(ctx, monkeypatch):
    client = _client(ctx, monkeypatch, key="")
    assert client.post("/tick", headers={"X-DUB-Key": ""}).status_code == 401


def test_running_server_sees_demo_reset(cfg, monkeypatch):
    """demo-reset empties the database in place, so a running server's connection stays valid."""
    from dub import __main__ as cli, db
    from dub.app import build
    from dub.gateway import fake_gateway

    monkeypatch.setattr(web, "_ctx", None)
    monkeypatch.setattr(web.Config, "from_env", classmethod(lambda cls: cfg))
    monkeypatch.setattr(cli, "build", lambda c: build(c, gw=fake_gateway(c.allowed_repos, c.slack_channel)))
    server = web.context()
    from dub import intake, triage
    from dub.app import build as build_ctx
    full = build_ctx(cfg, gw=fake_gateway(cfg.allowed_repos, cfg.slack_channel), conn=server.conn)
    intake.audit(full)
    triage.run(full)  # approvals referencing cases: the reset must cope with foreign keys
    assert server.conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] > 0
    db.set_state(server.conn, "marker", "before-reset")
    assert cli._demo_reset(cfg, yes=True) == 0
    assert web.context() is server                          # same connection, still valid
    assert db.get_state(server.conn, "marker") is None      # and it sees the empty database
    assert server.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 0
    db.set_state(server.conn, "marker", "after-reset")      # and can still write
