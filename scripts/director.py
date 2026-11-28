"""Demo director, Mac side: records each beat and drives Safari; Management's lines are sent
through the Sprite (scripts/director_remote.py, Slack (User) connector).

    python3 scripts/director.py prep            # reset the Department, bring the Slack window forward
    python3 scripts/director.py intake|clerk|approve|away|aftermath|persist|twist|close
    python3 scripts/director.py phone           # beat 5: no Mac recording; Slack tab parked so the phone gets the push

Only the Slack window's own rectangle is recorded, so nothing else on screen (other
Safari windows, other apps) can end up in a clip. Clips go to ~/Movies/DUB/.

Requires: Terminal allowed to record the screen (System Settings → Privacy & Security →
Screen & System Audio Recording), and permission for this terminal to control Safari.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path.home() / "Movies" / "DUB"
SPRITE = os.path.expanduser("~/.local/bin/sprite")
SLACK_HINT = "Department of Unfinished Business"  # matches the Slack window's title


def env(key: str) -> str:
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].split(" #")[0].strip()
    raise SystemExit(f"{key} missing from .env")


TEAM_URL = f"https://app.slack.com/client/{env('DUB_SLACK_TEAM')}/{env('DUB_SLACK_CHANNEL')}"


# ============================================================================ Sprite
def sprite(cmd: str, stdin: bytes = None, timeout: float = 300) -> str:
    args = [SPRITE, "exec", "--stdin" if stdin is not None else "--no-stdin", "-s", "dub", "--", "sh", "-c",
            f"cd ~/dub && . .venv/bin/activate && PYTHONPATH=. {cmd}"]
    r = subprocess.run(args, input=stdin, capture_output=True, timeout=timeout)
    return r.stdout.decode() + r.stderr.decode()


def remote(*args: str, timeout: float = 300) -> dict:
    out = sprite("python scripts/director_remote.py " + " ".join(shlex.quote(a) for a in args), timeout=timeout)
    for line in reversed(out.strip().splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    raise RuntimeError(f"no JSON from director_remote: {out[-500:]}")


def say(text: str, timeout: float = 120) -> None:
    print(f"  Management: {text}", flush=True)
    r = remote("say", text, str(timeout), timeout=timeout + 60)
    print(f"    -> {'done in %ss' % r['seconds'] if r.get('ok') else 'PROBLEM: ' + str(r)}", flush=True)


# ============================================================================ Safari
def osa(script: str) -> str:
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise RuntimeError(r.stderr.strip())
    return r.stdout.strip()


_FIND_SLACK_WINDOW = """tell application "Safari"
  repeat with w in windows
    repeat with t in tabs of w
      if URL of t starts with "https://app.slack.com" then return id of w
    end repeat
  end repeat
end tell"""


def _window() -> str:
    """The DUB Slack window, by id. Not by title: the title changes to the GitHub page's
    while we cut to it (that broke the first take)."""
    wid = osa(_FIND_SLACK_WINDOW)
    if not wid:
        raise RuntimeError("No Safari window has a Slack tab open")
    return f"window id {wid}"


SLACK_TAB = '(first tab whose URL starts with "https://app.slack.com")'


# Points to skip at the top of the window: Safari's toolbar and tab bar. They show other tabs
# (work email, dashboards), URLs and the profile name, none of which belong on camera.
CROP_TOP = 88


def front_slack() -> tuple:
    """Bring the DUB Slack window to the front; return the recording rectangle (points):
    the window's content area below the toolbar and tab bar."""
    win = _window()
    osa(f'tell application "Safari"\n set w to {win}\n set index of w to 1\n set current tab of w to (first tab of w whose URL starts with "https://app.slack.com")\n activate\nend tell')
    time.sleep(1.0)
    b = osa(f'tell application "Safari" to get bounds of {win}')
    left, top, right, bottom = (int(x) for x in b.split(", "))
    return left, top + CROP_TOP, right - left, bottom - top - CROP_TOP


def show_url(url: str, hold: float) -> None:
    """Open url in a new tab of the Slack window, linger, close it (back to Slack)."""
    print(f"  cut to {url}", flush=True)
    win = _window()
    osa(f'tell application "Safari"\n tell {win} to set current tab to (make new tab with properties {{URL:"{url}"}})\nend tell')
    time.sleep(hold)
    osa(f'tell application "Safari"\n tell {win}\n  close current tab\n  set current tab to (first tab whose URL starts with "https://app.slack.com")\n end tell\nend tell')
    time.sleep(1.0)


def park_slack() -> str:
    """Navigate the Slack tab away so Slack treats the desktop as inactive and pushes to the
    phone. Returns the window reference for unpark_slack (the tab can't be found by URL then)."""
    win = _window()
    osa(f'tell application "Safari"\n tell {win}\n  set t to (first tab whose URL starts with "https://app.slack.com")\n  set current tab to t\n  set URL of t to "about:blank"\n end tell\nend tell')
    return win


def unpark_slack(win: str) -> None:
    osa(f'tell application "Safari" to set URL of current tab of {win} to "{TEAM_URL}"')
    time.sleep(10)  # let Slack load before any recording starts


# ============================================================================ recording
def rec_start(name: str) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    x, y, w, h = front_slack()
    path = OUT / f"{name}.mov"
    if path.exists():
        path.rename(OUT / f"{name}.{time.strftime('%H%M%S')}.old.mov")
    script = OUT / ".rec.command"
    script.write_text(f'#!/bin/zsh\nscreencapture -v -x -R{x},{y},{w},{h} {shlex.quote(str(path))}\nexit\n')
    script.chmod(0o755)
    subprocess.run(["open", "-g", "-a", "Terminal", str(script)], check=True)
    time.sleep(2.5)  # recorder spin-up
    front_slack()
    print(f"  ● recording {path.name}  ({w}x{h} at {x},{y})", flush=True)
    return path


def rec_stop(path: Path) -> None:
    subprocess.run(["pkill", "-INT", "-x", "screencapture"])
    for _ in range(20):
        time.sleep(0.5)
        if path.exists() and path.stat().st_size > 0 and not subprocess.run(
                ["pgrep", "-x", "screencapture"], capture_output=True).stdout:
            break
    size = path.stat().st_size / 1e6 if path.exists() else 0
    print(f"  ■ saved {path} ({size:.1f} MB)", flush=True)


def beat(name: str, body) -> None:
    print(f"== {name}", flush=True)
    path = rec_start(name)
    try:
        time.sleep(2)
        body()
        time.sleep(1)
    finally:
        rec_stop(path)


def urls() -> dict:
    return remote("urls")


# ============================================================================ beats
def prep() -> None:
    print(sprite("python -m dub demo-reset --yes && python -m dub init && python -m dub budget 0.003 | tail -1"))
    front_slack()
    print("Department reset; Slack window in front.")


BEATS = {
    "intake": ("02-intake", lambda: (say("audit", 150), time.sleep(6), show_url(urls()["notice"], 9))),
    "clerk": ("03b-clerk", lambda: (say("what's the most urgent thing in my repos?", 90), time.sleep(9))),
    "approve": ("03c-approve", lambda: (say("approve 1", 60), time.sleep(4), show_url(urls()["closed_issue"], 9))),
    "away": ("04-away", lambda: (say("away 14 days", 60), time.sleep(5))),
    "aftermath": ("05b-aftermath", lambda: (time.sleep(5), show_url(urls()["handover"], 14))),
    "persist": ("06-persistence", lambda: (say("status", 60), time.sleep(7))),
    "twist": ("07-twist", lambda: (say("advance 1d", 120), time.sleep(5), show_url(urls()["investigation"], 12),
                                    say("status", 60), time.sleep(7))),
    "close": ("08-close", lambda: (say("check in", 60), time.sleep(7))),
}


def phone() -> None:
    print("== 05-phone (record on the Samsung)", flush=True)
    front_slack()
    win = park_slack()
    time.sleep(20)  # let Slack see the desktop go quiet
    say("advance 17d", 180)
    print("  notices sent: stop the phone recording when the last banner has landed", flush=True)
    time.sleep(10)
    unpark_slack(win)


if __name__ == "__main__":
    stage = sys.argv[1] if len(sys.argv) > 1 else ""
    if stage == "prep":
        prep()
    elif stage == "phone":
        phone()
    elif stage in BEATS:
        name, body = BEATS[stage]
        beat(name, body)
    else:
        raise SystemExit(f"stages: prep, phone, {', '.join(BEATS)}")
