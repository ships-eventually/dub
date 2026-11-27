"""Command line for development and rehearsal. On camera, Slack is the interface.

    python -m dub init
    python -m dub audit
    python -m dub status
    python -m dub cases
    python -m dub clock advance 17d | clock reset | clock show
    python -m dub demo-reset --yes
    python -m dub tick                 # one pass: Slack commands, approvals, triage, protocol
    python -m dub watch [--interval 3] # tick continuously (demo mode; run inside sprite console)
    python -m dub say "away 14 days"   # issue an owner command from the terminal
    python -m dub budget 0.005         # set the Treasury's operating budget (USD)
    python -m dub serve                # web server on :8080 (normally run as a Sprite service)

Set DUB_FAKE=1 to run against the in-memory fakes (state kept in $DUB_HOME).
"""

from __future__ import annotations

import argparse
import sys

from . import admin, clock, commands, db, engine, intake, registry
from .app import build
from .config import Config


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="dub", description="The Department of Unfinished Business")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create the database and post the founding message")
    sub.add_parser("audit", help="intake audit: take custody of abandoned repos")
    sub.add_parser("status", help="print the status report")
    sub.add_parser("cases", help="list all cases")
    c = sub.add_parser("clock", help="the Department's clock")
    c.add_argument("action", choices=["advance", "reset", "show"])
    c.add_argument("duration", nargs="?", help="e.g. 17d, 36h, 90m")
    r = sub.add_parser("demo-reset", help="wipe the DB and undo the Department's GitHub filings")
    r.add_argument("--yes", action="store_true", help="really do it")
    sub.add_parser("tick", help="run one engine tick")
    w = sub.add_parser("watch", help="tick continuously")
    w.add_argument("--interval", type=float, default=3.0)
    s = sub.add_parser("say", help="issue an owner command, as if typed in #dub")
    s.add_argument("text", nargs="+")
    b = sub.add_parser("budget", help="set the operating budget in USD")
    b.add_argument("amount", type=float)
    v = sub.add_parser("serve", help="run the web server")
    v.add_argument("--port", type=int, default=8080)
    args = p.parse_args(argv)

    cfg = Config.from_env()

    if args.cmd == "serve":
        import uvicorn

        uvicorn.run("dub.web:app", host="0.0.0.0", port=args.port)
        return 0

    if args.cmd == "demo-reset":
        return _demo_reset(cfg, args.yes)

    ctx = build(cfg)
    if args.cmd == "init":
        for line in admin.init(ctx):
            print(line)
    elif args.cmd == "audit":
        res = intake.audit(ctx)
        print(f"Abandoned (new): {res.abandoned or 'none'}")
        print(f"Inherited matters (new): {res.inherited}")
        print(f"Notices filed: {res.notices or 'none'}")
        if res.skipped_active:
            print(f"Still active (not abandoned): {res.skipped_active}")
    elif args.cmd == "status":
        print(admin.status_text(ctx))
    elif args.cmd == "cases":
        for row in registry.list_cases(ctx.conn):
            print(f"{row['id']}  {row['status']:<17} {row['origin']:<9} {row['kind']:<15} {row['title'][:60]}")
    elif args.cmd == "tick":
        r = engine.tick(ctx)
        print(f"messages={r.messages} lapsed={r.lapsed} triaged={r.triaged} protocol={r.protocol}")
    elif args.cmd == "watch":
        try:
            engine.watch(ctx, args.interval)
        except KeyboardInterrupt:
            print("\nThe Department has stopped watching. It continues to exist.")
    elif args.cmd == "say":
        reply = commands.execute(ctx, " ".join(args.text))
        if reply:
            ctx.gw.slack.post(reply)
            print(reply)
        r = engine.tick(ctx)
        print(f"(tick: lapsed={r.lapsed} triaged={r.triaged} protocol={r.protocol})")
    elif args.cmd == "budget":
        db.set_state(ctx.conn, "budget_usd", f"{args.amount}")
        print(admin.status_text(ctx))
    elif args.cmd == "clock":
        if args.action == "advance":
            if not args.duration:
                p.error("clock advance needs a duration, e.g. 17d")
            clock.advance(ctx.conn, clock.parse_duration(args.duration))
        elif args.action == "reset":
            clock.reset(ctx.conn)
        print(f"Department time: {clock.iso(ctx.now())} (offset {clock.offset_seconds(ctx.conn)}s)")
    return 0


def _demo_reset(cfg: Config, yes: bool) -> int:
    if not yes:
        print("This wipes the Department's database and closes its GitHub filings. Re-run with --yes.")
        return 1
    # Always sweep GitHub, even if the DB is already gone: filings are found by marker.
    ctx = build(cfg)
    res = admin.demo_reset_github(ctx)
    ctx.conn.close()
    print(f"Closed Department filings: {res.closed or 'none'}")
    print(f"Reopened issues the Department had closed: {res.reopened or 'none'}")
    for suffix in ("", "-wal", "-shm"):
        path = cfg.db_path.with_name(cfg.db_path.name + suffix)
        if path.exists():
            path.unlink()
    if cfg.fake:
        for name in ("fake_github.json", "fake_slack.json"):
            path = cfg.home / name
            if path.exists():
                path.unlink()
    print(f"Database wiped: {cfg.db_path}. Run `python -m dub init` to reconvene.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
