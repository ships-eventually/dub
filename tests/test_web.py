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
