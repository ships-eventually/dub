"""Clients for the Sprites connector gateway: GitHub, Slack, Anthropic.

Calls go to https://api.sprites.dev/v1/gateway/<provider>/<connection_id>/<path>, and the
gateway attaches the stored credential. Only works from inside a running Sprite.

SAFETY RULES LIVE HERE, IN CODE, not in a prompt (SPEC §0):
  * GitHub: only repos in DUB_REPOS + the registry; only the endpoints in _GITHUB_RULES;
    PATCH on an issue may only change its state. No deletes, no repo settings, ever.
  * Slack: only posts to and reads from the owner's #dub channel.
Closing an issue additionally requires an approved Approval record — enforced by the
approvals module (M2), which is the only caller allowed to send state changes.

DUB_FAKE=1 swaps the HTTP layer for in-memory fakes that run through the SAME checks.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

GATEWAY_LIST = "https://api.sprites.dev/v1/gateway/list"

# Every Department filing carries this marker, so demo-reset can tell the Department's
# issues apart from the owner's — both are authored by the same GitHub account.
FILING_MARKER = "<!-- dub:filing -->"


class PolicyError(Exception):
    """The Department attempted something it is not permitted to do."""


class GatewayError(Exception):
    """A connector call failed."""


class SlackRateLimited(GatewayError):
    def __init__(self, retry_after: float):
        super().__init__(f"Slack rate limited; retry after {retry_after:g}s")
        self.retry_after = retry_after


# (method, path regex). {repo} is replaced by an owner/name pattern and checked against
# the allowlist separately.
_REPO = r"/repos/(?P<owner>[\w.-]+)/(?P<name>[\w.-]+)"
_GITHUB_RULES: List[Tuple[str, "re.Pattern[str]"]] = [
    ("GET", re.compile(r"^/user$")),
    ("GET", re.compile(rf"^{_REPO}$")),
    ("GET", re.compile(rf"^{_REPO}/commits$")),
    ("GET", re.compile(rf"^{_REPO}/issues$")),
    ("GET", re.compile(rf"^{_REPO}/issues/\d+$")),
    ("GET", re.compile(rf"^{_REPO}/issues/\d+/comments$")),
    ("GET", re.compile(rf"^{_REPO}/pulls$")),
    ("POST", re.compile(rf"^{_REPO}/issues$")),
    ("POST", re.compile(rf"^{_REPO}/issues/\d+/comments$")),
    ("PATCH", re.compile(rf"^{_REPO}/issues/\d+$")),
]
_PATCH_ALLOWED_KEYS = {"state", "state_reason"}


class GitHub:
    def __init__(self, base_url: str, allowed_repos: List[str], http: Any = None):
        self.base_url = base_url.rstrip("/")
        self.allowed = {r.lower() for r in allowed_repos}
        self._http = http
        self._login: Optional[str] = None

    # -- policy -------------------------------------------------------------
    def check(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> None:
        path = path.split("?", 1)[0]
        for rule_method, pattern in _GITHUB_RULES:
            m = pattern.match(path)
            if rule_method == method and m:
                if "owner" in m.groupdict():
                    repo = f"{m.group('owner')}/{m.group('name')}".lower()
                    if repo not in self.allowed:
                        raise PolicyError(f"Repository {repo} is not in the Department's custody list")
                if method == "PATCH":
                    extra = set(body or {}) - _PATCH_ALLOWED_KEYS
                    if extra:
                        raise PolicyError(f"The Department may only change an issue's state, not {sorted(extra)}")
                return
        raise PolicyError(f"{method} {path} is not a permitted Department action")

    # -- public API ---------------------------------------------------------
    def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        self.check("GET", path)
        return self._request("GET", path, params=params)

    def post(self, path: str, body: Dict[str, Any]) -> Any:
        self.check("POST", path, body)
        return self._request("POST", path, body=body)

    def patch(self, path: str, body: Dict[str, Any], *, authority: str = "") -> Any:
        """Change an issue's state. Requires an authority: 'approval:<id>' (an approved
        Approval record, checked by the approvals module) or 'demo-reset'."""
        if not (authority.startswith("approval:") or authority == "demo-reset"):
            raise PolicyError("Changing an issue's state requires an approved Approval record")
        self.check("PATCH", path, body)
        return self._request("PATCH", path, body=body)

    def login(self) -> str:
        if self._login is None:
            self._login = self.get("/user")["login"]
        return self._login

    # -- transport (overridden by FakeGitHub) ---------------------------------
    def _request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
                 body: Optional[Dict[str, Any]] = None) -> Any:
        r = self._http.request(method, self.base_url + path, params=params, json=body,
                               headers={"Accept": "application/vnd.github+json"})
        if r.status_code >= 400:
            raise GatewayError(f"GitHub {method} {path} -> HTTP {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None


class Slack:
    def __init__(self, base_url: str, channel: str, http: Any = None):
        self.base_url = base_url.rstrip("/")
        self.channel = channel
        self._http = http

    def post(self, text: str) -> str:
        """Post to #dub. Returns the message ts."""
        data = self._call("chat.postMessage", {"channel": self.channel, "text": text})
        return data["ts"]

    def history(self, oldest: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        """Messages in #dub newer than `oldest`, oldest first."""
        payload: Dict[str, Any] = {"channel": self.channel, "limit": limit}
        if oldest:
            payload["oldest"] = oldest
        data = self._call("conversations.history", payload)
        return list(reversed(data.get("messages", [])))

    def _call(self, method: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if payload.get("channel") != self.channel:
            raise PolicyError("The Department only corresponds with Management in #dub")
        data = self._request(method, payload)
        if not data.get("ok"):
            if data.get("error") == "ratelimited":
                raise SlackRateLimited(float(data.get("_retry_after") or 60))
            raise GatewayError(f"Slack {method} failed: {data.get('error')}")
        return data

    def _request(self, method: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        r = self._http.post(f"{self.base_url}/{method}", json=payload)
        data = r.json()
        if r.headers.get("retry-after"):
            data["_retry_after"] = r.headers["retry-after"]
        return data


class Gateway:
    """The three connector clients, resolved from gateway/list."""

    def __init__(self, github: GitHub, slack: Slack, llm: Any = None):
        self.github = github
        self.slack = slack
        self.llm = llm  # AnthropicLLM | FakeLLM | None

    @classmethod
    def from_sprite(cls, allowed_repos: List[str], slack_channel: str) -> "Gateway":
        import httpx

        http = httpx.Client(timeout=30)
        r = http.get(GATEWAY_LIST)
        if r.status_code == 401:
            raise GatewayError("gateway/list returned 401: connectors only work inside the Sprite (sprite console -s dub)")
        r.raise_for_status()
        bases = resolve_bases(r.json())
        missing = [p for p in ("github", "slack_bot", "anthropic") if p not in bases]
        if missing:
            raise GatewayError(f"Connectors not available to this Sprite: {missing}. "
                               "Add them in Fly dashboard → Sprites → Connectors and grant access.")
        from .llm import AnthropicLLM

        return cls(
            GitHub(bases["github"], allowed_repos, http),
            Slack(bases["slack_bot"], slack_channel, http),
            AnthropicLLM(bases["anthropic"]),
        )


def resolve_bases(listing: Dict[str, Any]) -> Dict[str, str]:
    """{provider: gateway_base_url} for every connection this Sprite can use."""
    out: Dict[str, str] = {}
    for conn in listing.get("connections", []):
        provider, base = conn.get("provider"), conn.get("gateway_base_url")
        if provider and base and provider not in out:
            out[provider] = base.rstrip("/")
    return out


# ============================================================================ fakes
DEFAULT_FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "demo_world.json"


class FakeGitHub(GitHub):
    """In-memory GitHub with the same policy checks. Optionally persists to a JSON file
    so the CLI can be exercised across runs with DUB_FAKE=1."""

    def __init__(self, world: Dict[str, Any], allowed_repos: List[str], save_path: Optional[Path] = None):
        super().__init__("https://fake.github", allowed_repos)
        self.world = world
        self.save_path = save_path
        self.calls: List[Tuple[str, str]] = []

    @classmethod
    def from_fixture(cls, fixture: Path, allowed_repos: List[str], save_path: Optional[Path] = None) -> "FakeGitHub":
        source = save_path if save_path and save_path.exists() else fixture
        return cls(json.loads(source.read_text()), allowed_repos, save_path)

    def _save(self) -> None:
        if self.save_path:
            self.save_path.parent.mkdir(parents=True, exist_ok=True)
            self.save_path.write_text(json.dumps(self.world, indent=1))

    def _repo(self, owner: str, name: str) -> Dict[str, Any]:
        repo = self.world["repos"].get(f"{owner}/{name}")
        if repo is None:
            raise GatewayError(f"GitHub 404: {owner}/{name}")
        return repo

    def _request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
                 body: Optional[Dict[str, Any]] = None) -> Any:
        self.calls.append((method, path))
        login = self.world["login"]
        if path == "/user":
            return {"login": login}
        m = re.match(rf"^{_REPO}(?P<rest>/.*)?$", path)
        assert m, path
        full = f"{m.group('owner')}/{m.group('name')}"
        repo = self._repo(m.group("owner"), m.group("name"))
        rest = m.group("rest") or ""
        url = f"https://github.com/{full}"

        if method == "GET" and rest == "":
            return {"full_name": full, "html_url": url, "pushed_at": repo.get("pushed_at")}
        if method == "GET" and rest == "/commits":
            return [{"commit": {"committer": {"date": repo["last_commit"]}}}]
        if method == "GET" and rest == "/issues":
            state = (params or {}).get("state", "open")
            items = [i for i in repo["issues"] if state == "all" or i["state"] == state]
            return copy.deepcopy(items)
        if method == "POST" and rest == "/issues":
            number = max([i["number"] for i in repo["issues"]] + [0]) + 1
            issue = {"number": number, "title": body["title"], "body": body.get("body", ""),
                     "state": "open", "user": {"login": login},
                     "html_url": f"{url}/issues/{number}", "comments": []}
            repo["issues"].append(issue)
            self._save()
            return copy.deepcopy(issue)
        n = re.match(r"^/issues/(\d+)(/comments)?$", rest)
        if n:
            issue = next((i for i in repo["issues"] if i["number"] == int(n.group(1))), None)
            if issue is None:
                raise GatewayError(f"GitHub 404: {full}#{n.group(1)}")
            if method == "GET" and not n.group(2):
                return copy.deepcopy(issue)
            if method == "POST" and n.group(2):
                comment = {"body": body["body"], "user": {"login": login}}
                issue.setdefault("comments", []).append(comment)
                self._save()
                return comment
            if method == "PATCH":
                issue.update(body)
                self._save()
                return copy.deepcopy(issue)
        raise GatewayError(f"FakeGitHub: unhandled {method} {path}")


class FakeSlack(Slack):
    def __init__(self, channel: str, save_path: Optional[Path] = None):
        super().__init__("https://fake.slack", channel)
        self.save_path = save_path
        self.ratelimit_next = 0  # test hook: refuse the next N history reads
        self.history_calls = 0
        self.messages: List[Dict[str, Any]] = []
        if save_path and save_path.exists():
            self.messages = json.loads(save_path.read_text())

    @property
    def posted(self) -> List[str]:
        return [m["text"] for m in self.messages if m.get("bot_id")]

    def owner_says(self, text: str, user: str) -> str:
        """Test helper: a message from Management in #dub."""
        return self._append({"text": text, "user": user})

    def _append(self, msg: Dict[str, Any]) -> str:
        ts = f"{1700000000 + len(self.messages)}.000100"
        msg["ts"] = ts
        self.messages.append(msg)
        if self.save_path:
            self.save_path.parent.mkdir(parents=True, exist_ok=True)
            self.save_path.write_text(json.dumps(self.messages, indent=1))
        return ts

    def _request(self, method: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if method == "chat.postMessage":
            return {"ok": True, "ts": self._append({"text": payload["text"], "bot_id": "BDUB"})}
        if method == "conversations.history":
            self.history_calls += 1
            if self.ratelimit_next > 0:
                self.ratelimit_next -= 1
                return {"ok": False, "error": "ratelimited", "_retry_after": "60"}
            oldest = float(payload.get("oldest") or 0)
            msgs = [m for m in self.messages if float(m["ts"]) > oldest]
            return {"ok": True, "messages": list(reversed(msgs))}
        return {"ok": False, "error": f"fake_unhandled:{method}"}


def fake_gateway(allowed_repos: List[str], slack_channel: str, fixture: Optional[Path] = None,
                 state_dir: Optional[Path] = None, llm: Any = None) -> Gateway:
    from .llm import FakeLLM

    gh = FakeGitHub.from_fixture(fixture or DEFAULT_FIXTURE, allowed_repos,
                                 state_dir / "fake_github.json" if state_dir else None)
    slack = FakeSlack(slack_channel, state_dir / "fake_slack.json" if state_dir else None)
    return Gateway(gh, slack, llm if llm is not None else FakeLLM())


GatewayFactory = Callable[[], Gateway]
