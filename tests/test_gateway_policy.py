"""The safety rules are enforced in code (SPEC §0). These must never regress."""

import pytest

from dub.gateway import FakeSlack, PolicyError
from tests.conftest import CHANNEL, REGISTRY, REPOS


def test_allowed_reads_and_filings(ctx):
    gh = ctx.gw.github
    assert gh.get(f"/repos/{REPOS[0]}")["full_name"] == REPOS[0]
    gh.post(f"/repos/{REGISTRY}/issues", {"title": "t", "body": "b"})
    gh.patch(f"/repos/{REPOS[0]}/issues/1", {"state": "closed"}, authority="approval:1")


def test_closing_needs_an_authority(ctx):
    with pytest.raises(PolicyError):
        ctx.gw.github.patch(f"/repos/{REPOS[0]}/issues/1", {"state": "closed"})


@pytest.mark.parametrize("repo", ["someone-else/production-app", "ships-eventually/not-in-custody", "other/dub-registry"])
def test_refuses_repos_outside_custody(ctx, repo):
    with pytest.raises(PolicyError):
        ctx.gw.github.get(f"/repos/{repo}")
    with pytest.raises(PolicyError):
        ctx.gw.github.post(f"/repos/{repo}/issues", {"title": "x"})


@pytest.mark.parametrize("method,path", [
    ("DELETE", f"/repos/{REPOS[0]}"),
    ("PATCH", f"/repos/{REPOS[0]}"),                    # repo settings / visibility
    ("PUT", f"/repos/{REPOS[0]}/contents/README.md"),   # file writes
    ("POST", f"/repos/{REPOS[0]}/git/refs"),            # branches
    ("PUT", f"/repos/{REPOS[0]}/pulls/1/merge"),        # merging
    ("POST", "/user/repos"),                            # creating repos
])
def test_refuses_destructive_endpoints(ctx, method, path):
    with pytest.raises(PolicyError):
        ctx.gw.github.check(method, path, {})


def test_patch_may_only_change_state(ctx):
    with pytest.raises(PolicyError):
        ctx.gw.github.patch(f"/repos/{REPOS[0]}/issues/1", {"state": "closed", "title": "renamed"},
                            authority="approval:1")


def test_slack_only_talks_in_dub_channel():
    slack = FakeSlack(CHANNEL)
    slack.post("hello")
    with pytest.raises(PolicyError):
        slack._call("chat.postMessage", {"channel": "C0SOMEONEELSE", "text": "hi"})
