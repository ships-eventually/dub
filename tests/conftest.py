from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from dub import clock, db
from dub.app import Context, build
from dub.config import Config
from dub.gateway import fake_gateway

OWNER = "ships-eventually"
REPOS = [f"{OWNER}/loadshedding-notifier", f"{OWNER}/braai-planner", f"{OWNER}/budget-tracker"]
REGISTRY = f"{OWNER}/dub-registry"
CHANNEL = "C0TEST"
OWNER_SLACK = "U0OWNER"
FROZEN = datetime(2026, 11, 26, 15, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def frozen_time(monkeypatch):
    monkeypatch.setattr(clock, "real_now", lambda: FROZEN)
    return FROZEN


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    return Config(home=tmp_path, repos=list(REPOS), registry_repo=REGISTRY,
                  slack_channel=CHANNEL, owner_slack_id=OWNER_SLACK, fake=True)


@pytest.fixture
def ctx(cfg: Config) -> Context:
    gw = fake_gateway(cfg.allowed_repos, cfg.slack_channel)
    return build(cfg, gw=gw, conn=db.connect_memory())
