"""Keeping the Sprite awake while the Department is working.

A Sprite pauses ~30 s after it looks idle, and a paused Sprite freezes its processes.
When a Slack event arrives we answer 200 at once (Slack allows 3 s) and do the work
afterwards — at which point the Sprite looks idle and could be paused mid-task. Found in
rehearsal: a reply was frozen for a minute until something else woke the Sprite.

The Sprite's Tasks API (on /.sprite/api.sock) holds the current run awake: register a
task, do the work, delete the task. Outside a Sprite (laptop, tests) this is a no-op.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator

API_SOCKET = "/.sprite/api.sock"


@contextmanager
def keep_awake(name: str = "dub-work", expire: str = "10m") -> Iterator[None]:
    if not os.path.exists(API_SOCKET):
        yield
        return
    import httpx

    client = httpx.Client(transport=httpx.HTTPTransport(uds=API_SOCKET), base_url="http://sprite", timeout=5)
    held = False
    try:
        # Upsert: create or refresh the hold. The expiry is a backstop if we crash.
        held = client.put("/v1/tasks", json={"name": name, "expire": expire}).status_code < 300
    except httpx.HTTPError:
        pass  # never let the keep-awake machinery stop the Department working
    try:
        yield
    finally:
        if held:
            try:
                client.delete(f"/v1/tasks/{name}")
            except httpx.HTTPError:
                pass
        client.close()
