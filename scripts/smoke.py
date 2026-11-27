"""M0 smoke test for DUB. Run INSIDE the Sprite (connector calls from anywhere else get 401).

    sprite console -s dub
    pip install -r requirements.txt
    DUB_SLACK_CHANNEL=C0123456789 python scripts/smoke.py

It makes one call per connector and prints what SPEC.md §2 still needs confirmed:
  1. gateway/list        -> which connectors exist and their base URLs
  2. GitHub              -> list a few repos
  3. Slack               -> post "hello" to #dub, print the granted OAuth scopes (§2 item 2)
  4. Anthropic           -> one Haiku 5.5 completion with token usage (§2 item 1)

Base URLs are auto-detected from gateway/list. If detection guesses wrong, override with
DUB_GITHUB_BASE / DUB_SLACK_BASE / DUB_ANTHROPIC_BASE.
"""

from __future__ import annotations

import json
import os
import sys

import anthropic
import httpx

GATEWAY_LIST = "https://api.sprites.dev/v1/gateway/list"
MODEL = os.environ.get("DUB_MODEL", "claude-haiku-5-5")
PRICE_IN = float(os.environ.get("DUB_PRICE_IN", "0.0000001"))
PRICE_OUT = float(os.environ.get("DUB_PRICE_OUT", "0.0000005"))

results: dict[str, str] = {}


def section(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(0, 60 - len(title)))


def find_base(listing: object, provider: str) -> str | None:
    """Find a connected provider's gateway_base_url. The exact shape of gateway/list is
    undocumented beyond its field names, so walk the JSON instead of assuming a schema."""
    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            base = node.get("gateway_base_url")
            names = " ".join(
                str(node.get(k, "")) for k in ("provider", "name", "id", "type", "slug")
            ).lower()
            if base and provider in (names + " " + str(base).lower()):
                found.append(str(base))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(listing)
    return found[0].rstrip("/") if found else None


def gateway_list(http: httpx.Client) -> object:
    section("1. gateway/list")
    r = http.get(GATEWAY_LIST)
    print(f"HTTP {r.status_code}")
    if r.status_code != 200:
        print(r.text[:1000])
        print("\nIf this is 401 you are not inside the Sprite. Run: sprite console -s dub")
        sys.exit(1)
    data = r.json()
    print(json.dumps(data, indent=2)[:4000])
    return data


def base_for(listing: object, provider: str, env: str) -> str | None:
    base = os.environ.get(env) or find_base(listing, provider)
    print(f"{provider}: {base or 'NOT FOUND'}" + (f"  (from ${env})" if os.environ.get(env) else ""))
    return base


def check_github(http: httpx.Client, base: str | None) -> None:
    section("2. GitHub")
    if not base:
        results["github"] = "FAIL - connector not found (connect GitHub in Fly dashboard)"
        return
    r = http.get(f"{base}/user/repos", params={"per_page": 5, "sort": "pushed"})
    print(f"GET /user/repos -> HTTP {r.status_code}")
    if r.status_code == 200:
        for repo in r.json():
            print(f"  {repo['full_name']:40} pushed {repo.get('pushed_at')}  open_issues={repo.get('open_issues_count')}")
        results["github"] = "OK"
    else:
        print(r.text[:500])
        results["github"] = f"FAIL - HTTP {r.status_code}"


def check_slack(http: httpx.Client, base: str | None) -> None:
    section("3. Slack")
    channel = os.environ.get("DUB_SLACK_CHANNEL")
    if not base:
        results["slack"] = "FAIL - connector not found (connect Slack in Fly dashboard)"
        return
    if not channel:
        results["slack"] = "SKIPPED - set DUB_SLACK_CHANNEL to the #dub channel ID"
        return
    r = http.post(
        f"{base}/chat.postMessage",
        json={"channel": channel, "text": "hello — DUB smoke test (M0)"},
    )
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    # Slack reports the token's scopes in this header on every Web API response.
    scopes = r.headers.get("x-oauth-scopes", "(header not passed through by gateway)")
    print(f"POST chat.postMessage -> HTTP {r.status_code}, ok={body.get('ok')}, error={body.get('error')}")
    print(f"Granted scopes: {scopes}")
    needed = {"chat:write", "reactions:read"}
    history = {"channels:history", "groups:history"}
    if "header not passed" not in scopes:
        have = {s.strip() for s in scopes.split(",")}
        missing = needed - have
        if not (have & history):
            missing.add("channels:history|groups:history")
        print(f"Missing for DUB: {sorted(missing) or 'none'}")
    if body.get("error") == "not_in_channel":
        print("-> Invite the connector's bot to #dub (/invite @<bot>) and re-run.")
    results["slack"] = "OK" if body.get("ok") else f"FAIL - {body.get('error') or r.status_code}"


def check_anthropic(base: str | None) -> None:
    section("4. Anthropic connector")
    if not base:
        results["anthropic"] = "FAIL - connector not found (add Anthropic in Fly dashboard → Sprites → Connectors)"
        return
    # The gateway injects the real x-api-key. The SDK insists on sending one, so we pass a
    # placeholder; §2 item 1a is whether the gateway overwrites it rather than forwarding it.
    client = anthropic.Anthropic(base_url=base, api_key="injected-by-sprites-gateway", max_retries=0)
    try:
        msg = client.messages.create(
            model=MODEL,
            max_tokens=200,
            system=(
                "You are the Department of Unfinished Business, a deadpan government "
                "department. Reply in at most two formal sentences."
            ),
            messages=[{"role": "user", "content": "Confirm that the Department is in session."}],
        )
    except anthropic.AuthenticationError as e:
        print(f"SDK path: 401 — gateway did not replace the placeholder key ({e.message})")
        raw_fallback(base)
        return
    except anthropic.APIStatusError as e:
        print(f"SDK path: HTTP {e.status_code} — {e.message}")
        results["anthropic"] = f"FAIL - HTTP {e.status_code}"
        return
    except anthropic.APIConnectionError as e:
        print(f"SDK path: connection error — {e}")
        results["anthropic"] = "FAIL - connection error"
        return

    text = "".join(b.text for b in msg.content if b.type == "text")
    cost = msg.usage.input_tokens * PRICE_IN + msg.usage.output_tokens * PRICE_OUT
    print(f"stop_reason={msg.stop_reason}")
    print(f"reply: {text}")
    print(f"usage: in={msg.usage.input_tokens} out={msg.usage.output_tokens} -> ${cost:.6f}")
    results["anthropic"] = "OK (SDK path works; §2 item 1 a/b/c pass)"


def raw_fallback(base: str) -> None:
    """Diagnostic only: same request without any x-api-key header, to tell whether the
    gateway works when the client sends no key at all. If this passes, gateway.py must
    call the API without the SDK's key header (see SPEC.md §2 item 1)."""
    r = httpx.post(
        f"{base}/v1/messages",
        headers={"anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={
            "model": MODEL,
            "max_tokens": 100,
            "messages": [{"role": "user", "content": "Say: the Department is in session."}],
        },
        timeout=60,
    )
    print(f"Raw path (no key header): HTTP {r.status_code}")
    print(r.text[:800])
    results["anthropic"] = (
        "PARTIAL - raw path works, SDK placeholder key is forwarded; use raw HTTP in gateway.py"
        if r.status_code == 200
        else f"FAIL - raw path HTTP {r.status_code}"
    )


def main() -> None:
    with httpx.Client(timeout=30) as http:
        listing = gateway_list(http)
        section("Resolved base URLs")
        gh = base_for(listing, "github", "DUB_GITHUB_BASE")
        sl = base_for(listing, "slack", "DUB_SLACK_BASE")
        an = base_for(listing, "anthropic", "DUB_ANTHROPIC_BASE")
        check_github(http, gh)
        check_slack(http, sl)
    check_anthropic(an)

    section("Summary")
    for k in ("github", "slack", "anthropic"):
        print(f"{k:10} {results.get(k, 'not run')}")
    print("\nNext: write the answers into SPEC.md §2 'Still to confirm in M0', then start M1.")
    sys.exit(0 if all(v.startswith("OK") for v in results.values()) else 1)


if __name__ == "__main__":
    main()
