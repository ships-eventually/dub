"""Configuration from environment variables (and an optional .env file).

No credentials live here: GitHub, Slack and Anthropic credentials are held by the
Sprite connectors and attached by the gateway.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Mapping, Optional


def load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=value lines, '#' comments, real env vars win."""
    if not path.is_file():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip()
        os.environ.setdefault(key.strip(), value)


def _split(value: str) -> List[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


@dataclass
class Config:
    home: Path
    repos: List[str]
    registry_repo: str
    slack_channel: str
    owner_slack_id: str
    stale_days: int = 30
    model: str = "claude-haiku-5-5"
    price_in: float = 0.0000001  # $ per input token  ($0.10 / 1M)
    price_out: float = 0.0000005  # $ per output token ($0.50 / 1M)
    budget_usd: float = 0.03
    tick_key: str = ""
    slack_signing_secret: str = ""
    fake: bool = False
    fake_fixture: Optional[Path] = None

    @property
    def db_path(self) -> Path:
        return self.home / "dub.db"

    @property
    def allowed_repos(self) -> List[str]:
        """Every repo the Department may touch: the custody list plus the registry."""
        return self.repos + [self.registry_repo]

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Config":
        if env is None:
            load_dotenv(Path.cwd() / ".env")
            env = os.environ
        fixture = env.get("DUB_FAKE_FIXTURE")
        return cls(
            home=Path(env.get("DUB_HOME", "~/dub-data")).expanduser(),
            repos=_split(env.get("DUB_REPOS", "")),
            registry_repo=env.get("DUB_REGISTRY_REPO", ""),
            slack_channel=env.get("DUB_SLACK_CHANNEL", ""),
            owner_slack_id=env.get("DUB_OWNER_SLACK_ID", ""),
            stale_days=int(env.get("DUB_STALE_DAYS", "30")),
            model=env.get("DUB_MODEL", "claude-haiku-5-5"),
            price_in=float(env.get("DUB_PRICE_IN", "0.0000001")),
            price_out=float(env.get("DUB_PRICE_OUT", "0.0000005")),
            budget_usd=float(env.get("DUB_BUDGET_USD", "0.03")),
            tick_key=env.get("DUB_TICK_KEY", ""),
            slack_signing_secret=env.get("DUB_SLACK_SIGNING_SECRET", ""),
            fake=env.get("DUB_FAKE", "0") == "1",
            fake_fixture=Path(fixture) if fixture else None,
        )

    def validate(self) -> List[str]:
        problems = []
        if not self.repos:
            problems.append("DUB_REPOS is empty")
        if not self.registry_repo:
            problems.append("DUB_REGISTRY_REPO is not set")
        if not self.slack_channel:
            problems.append("DUB_SLACK_CHANNEL is not set")
        if not self.owner_slack_id:
            problems.append("DUB_OWNER_SLACK_ID is not set")
        return problems
