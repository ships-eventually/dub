"""tick(): the one loop that does all the work (SPEC §4).

Every entry point — the GitHub Actions heartbeat (POST /tick), `dub tick`, `dub watch`
during a demo — calls this. It reads Slack, the clock and the database, does whatever
is due, and logs it. Running it twice in a row is safe.
"""

from __future__ import annotations

import fcntl
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator, List

from . import approvals, clock, commands, db, protocol, triage
from .app import Context


@dataclass
class TickResult:
    messages: int = 0
    lapsed: List[int] = field(default_factory=list)
    triaged: dict = field(default_factory=dict)
    protocol: List[str] = field(default_factory=list)

    def eventful(self) -> bool:
        return bool(self.messages or self.lapsed or any(self.triaged.values()) or self.protocol)


@contextmanager
def _exclusive(ctx: Context) -> Iterator[None]:
    """One tick at a time across processes (web heartbeat + `dub watch`)."""
    ctx.cfg.home.mkdir(parents=True, exist_ok=True)
    with open(ctx.cfg.home / "tick.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def tick(ctx: Context, poll: bool = True, poll_min_interval: float = 0.0) -> TickResult:
    """Event-driven ticks pass poll_min_interval so their catch-up read of #dub (for any
    event Slack failed to deliver) stays within Slack's small read allowance."""
    with _exclusive(ctx):
        result = TickResult()
        result.messages = commands.process_slack(ctx, poll=poll, min_interval=poll_min_interval)
        result.lapsed = approvals.expire_stale(ctx)
        result.triaged = triage.run(ctx)
        result.protocol = protocol.evaluate(ctx)
        if result.eventful():
            db.log_event(ctx.conn, clock.iso(ctx.now()), "tick", actor="system", detail={
                "messages": result.messages, "lapsed": result.lapsed,
                "triaged": result.triaged, "protocol": result.protocol})
        return result


def watch(ctx: Context, interval: float = 3.0, echo=print) -> None:
    """Tick continuously — used during demos so Slack replies arrive within seconds.
    Run it inside `sprite console`; the open session keeps the Sprite awake."""
    echo(f"Watching #dub every {interval:g}s. Ctrl-C to stop.")
    while True:
        try:
            r = tick(ctx)
            if r.eventful():
                echo(f"{clock.iso(ctx.now())} messages={r.messages} lapsed={r.lapsed} "
                     f"triaged={r.triaged} protocol={r.protocol}")
        except KeyboardInterrupt:
            raise
        except Exception as e:  # keep watching through transient gateway errors
            echo(f"tick failed: {e!r}")
        time.sleep(interval)
