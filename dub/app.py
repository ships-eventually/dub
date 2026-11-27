"""Wiring: one Context object holds config, database and gateway for every entry point."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Callable, Optional

from . import clock, db
from .config import Config
from .gateway import Gateway, fake_gateway


class Context:
    """Config + database + gateway. The gateway is resolved on first use, so read-only
    paths (the status page) never touch the network."""

    def __init__(self, cfg: Config, conn: sqlite3.Connection, gw_factory: Callable[[], Gateway]):
        self.cfg = cfg
        self.conn = conn
        self._gw_factory = gw_factory
        self._gw: Optional[Gateway] = None

    @property
    def gw(self) -> Gateway:
        if self._gw is None:
            self._gw = self._gw_factory()
        return self._gw

    def now(self) -> datetime:
        return clock.now(self.conn)


def default_state(cfg: Config) -> dict:
    return {
        "mode": "NORMAL",
        "checkin_interval_hours": "48",
        "clock_offset_seconds": "0",
        "budget_usd": f"{cfg.budget_usd}",
        "next_case_seq": "1",
    }


def build(cfg: Config, gw: Optional[Gateway] = None, conn: Optional[sqlite3.Connection] = None) -> Context:
    conn = conn or db.connect(cfg.db_path)
    db.ensure_defaults(conn, default_state(cfg))
    if gw is not None:
        factory: Callable[[], Gateway] = lambda: gw  # noqa: E731
    elif cfg.fake:
        factory = lambda: fake_gateway(cfg.allowed_repos, cfg.slack_channel, cfg.fake_fixture,  # noqa: E731
                                       state_dir=cfg.home)
    else:
        factory = lambda: Gateway.from_sprite(cfg.allowed_repos, cfg.slack_channel)  # noqa: E731
    return Context(cfg, conn, factory)
