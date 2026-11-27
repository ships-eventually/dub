from datetime import timedelta

import pytest

from dub import clock, registry
from tests.conftest import FROZEN


def test_case_ids_are_sequential_and_dedupe_on_ref_url(ctx):
    now = ctx.now()
    a, new_a = registry.open_case(ctx.conn, now, kind="issue", origin="inherited", title="A", ref_url="u1")
    b, new_b = registry.open_case(ctx.conn, now, kind="issue", origin="inherited", title="B", ref_url="u2")
    a2, new_a2 = registry.open_case(ctx.conn, now, kind="issue", origin="inherited", title="A again", ref_url="u1")
    assert (a, b) == ("DUB-2026-0001", "DUB-2026-0002")
    assert new_a and new_b and not new_a2 and a2 == a
    events = ctx.conn.execute("SELECT COUNT(*) AS n FROM events WHERE kind = 'case_opened'").fetchone()["n"]
    assert events == 2


def test_counts_split_by_origin(ctx):
    now = ctx.now()
    registry.open_case(ctx.conn, now, kind="issue", origin="inherited", title="x")
    registry.open_case(ctx.conn, now, kind="notice", origin="self", title="y")
    c, _ = registry.open_case(ctx.conn, now, kind="notice", origin="self", title="z")
    registry.update_case(ctx.conn, c, status="resolved")
    counts = registry.counts(ctx.conn, now)
    assert (counts.unresolved, counts.inherited, counts.self_generated) == (2, 1, 1)


def test_fake_clock_advances(ctx):
    assert ctx.now() == FROZEN
    clock.advance(ctx.conn, clock.parse_duration("17d"))
    assert ctx.now() == FROZEN + timedelta(days=17)
    clock.reset(ctx.conn)
    assert ctx.now() == FROZEN


@pytest.mark.parametrize("text,seconds", [("17d", 17 * 86400), ("36h", 36 * 3600), ("90m", 5400),
                                          ("2w", 14 * 86400), ("1d12h", 36 * 3600)])
def test_parse_duration(text, seconds):
    assert clock.parse_duration(text) == seconds


@pytest.mark.parametrize("bad", ["", "17", "17 days", "d17", "17x"])
def test_parse_duration_rejects(bad):
    with pytest.raises(ValueError):
        clock.parse_duration(bad)
