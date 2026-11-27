# DUB — Department of Unfinished Business

> *"I'm going on holiday. My side projects aren't. So I hired a bureaucracy."*

A personal agent that lives on a Fly.io Sprite, takes custody of your abandoned GitHub projects, processes them as official government cases, chases you for approvals over Slack, and — if you stop checking in — activates the **Disappearance Protocol** and files a continuity handover. Over time it accumulates its *own* administrative backlog and eventually opens an investigation into management (you).

Entry for Fly.io **Hacksgiving** (Nov 23–29, 2026). Requirements: a personal agent that runs on a Sprite and uses at least one Sprites Connector. Submission: a demo posted tagging @flydotio by **midnight PST Sunday 29 Nov** (= **10:00 Monday 30 Nov, South Africa time**).

---

## 0. Instructions for Claude Code

- This is a **3-day hackathon build**. Ship the P0 list working end-to-end before touching anything else. A small agent that works on camera beats a big one that half-works. **P0 is exactly what the demo script in §10 shows — nothing more.**
- **Slack is the on-camera interface.** Every demo beat must be drivable from Slack on a phone. The CLI exists for development and rehearsal only.
- **Read the Sprites docs first:** fetch `https://docs.fly.io/llms.txt` and the pages it lists for connectors, services, checkpoints and the `sprite-env` CLI. §2 records what the docs confirmed on 26 Nov; the items under "Still to confirm in M0" must be settled by experiment inside the Sprite before building on them.
- **Connector calls only work from inside a running Sprite.** Calls from a laptop or CI get `401`. So either develop inside the Sprite (`sprite console -s dub`), or run locally with `DUB_FAKE=1`, which swaps the gateway client for fixtures in `tests/fixtures/`. Build the fake from day one so the state machine is testable without the network.
- **Safety rules (non-negotiable):**
  - Only ever touch repos listed in `DUB_REPOS` plus the registry repo. Refuse anything else in code, not just in the prompt.
  - Never delete repos, branches or files, never change repo visibility, never force-push.
  - Creating issues and comments in allowlisted repos is allowed without approval. **Closing issues, adding labels, or anything else that changes state requires an approved Approval record.**
  - Never send messages to anyone except the owner's Slack channel in the MVP.
- Ask the human before: adding a new connector, making the Sprite URL public, or changing the data model in a way that breaks existing data.
- Keep dependencies minimal. Commit early and often; the repo is part of the submission.

---

## 1. Stack

| Thing | Choice |
|---|---|
| Runtime | One Fly.io Sprite named `dub` |
| Language | Python 3.11+ (`httpx`, `fastapi`, `uvicorn`, `anthropic`; stdlib `sqlite3`). *If the owner prefers Node/TypeScript, swap — keep the same architecture.* |
| Storage | SQLite at `$DUB_HOME/dub.db` (default `~/dub-data`) — lives on the Sprite's persistent disk |
| LLM | **Claude Haiku 5.5** (`claude-haiku-5-5`, $0.10 in / $0.50 out per 1M tokens) via the **built-in Anthropic connector**. Official `anthropic` Python SDK with `base_url` = the connector's gateway URL. No API key in the Sprite. |
| Integrations | **GitHub connector** (actions + public records), **Slack connector** (talking to the owner + approvals), **Anthropic connector** (the LLM) |
| Optional | Pushover community connector (phone escalations) |
| Interface | Slack channel `#dub` (primary, on camera) + CLI (`python -m dub …`, dev only) + one read-only HTTP status page on port 8080 |

No web dashboard. No child Sprites. No payments (except the optional Stretch item in §6).

---

## 2. Sprites facts we rely on

Checked against docs.fly.io/sprites on 26 Nov 2026 (M0). "Docs" = documented; "M0" = still to confirm by experiment in the Sprite.

- **Gateway:** `https://api.sprites.dev/v1/gateway/<provider>/<connection_id>/<path>`. No `Authorization` header; the gateway identifies the Sprite by Fly's request signature, so calls only work from inside a running Sprite (else `401`).
- **Discovery:** `curl -s https://api.sprites.dev/v1/gateway/list` → `{"available": [{provider, display_name, description, default_scopes}], "connections": [...]}` (observed in the Sprite on 26 Nov). Connections carry `gateway_base_url` and `usage_snippet`; missing scopes point to `request_scopes_url`. **Resolve base URLs at startup; never hard-code connection IDs.**
- **Provider IDs we use:** `github` (scopes `repo`, `read:org`), `slack_bot` (Slack (Bot)), `anthropic`, optional `pushover` (built in, not community).
- **Slack (Bot) default scopes are `chat:write, channels:read, channels:history, users:read, team:read` — no `reactions:read`.** When connecting, add `reactions:read` in the scopes editor if offered. If not, F4 uses its text fallback (`approve 12` / `deny 12` in `#dub`) — build that path first, reactions second.
- **Access policy:** deny-by-default. In the dashboard, turn off "Allow all sprites" and set Name Prefix `dub`. Via API: `PUT /v1/oauth/connections/<id>` with `access_policy: {name_prefix, sprite_labels, allowed_endpoints, blocked_endpoints}` (block rules win).
- **Anthropic is a built-in connector** (dashboard → Sprites → Connectors → Add connector → Anthropic, paste a key from the Anthropic Console). Only the Messages API (incl. token counting, batches) and `/v1/models` are forwarded. No custom connector needed.
- **Lifecycle:** a Sprite pauses about 30 s after it goes idle. *Warm* pause: VM suspended, processes frozen, compute billing stops, next HTTP request wakes it in 100–500 ms. If idle long enough it goes *cold*: process state dropped, services restart fresh (1–2 s). Timers inside the Sprite therefore cannot be relied on → **the GitHub Actions heartbeat is required.** (A Tasks API on `/.sprite/api.sock` can hold a Sprite awake for up to 1 h at a time; we don't use it.)
- **Service (auto-start):** inside the Sprite:
  `sprite-env services create dub --cmd <venv>/bin/uvicorn --args "dub.web:app,--host,0.0.0.0,--port,8080" --http-port 8080 --dir <repo dir>`
  Services start at boot, restart on crash, and `--http-port` makes an incoming request start them. Services do **not** keep the Sprite awake. Logs: `/.sprite/logs/services/dub.log`. Manage with `sprite-env services list|restart|stop|delete dub`.
- **URL:** `https://dub-<org-id>.sprites.app` (`sprite url` prints it), routed to port 8080. `sprite url update --auth public` makes it public; `--auth sprite` reverts.
- **Checkpoints:** laptop: `sprite checkpoint create -s dub --comment "..."` → `v3`; `sprite checkpoint list -s dub`; `sprite restore -s dub v3` (async; terminates active sessions). Inside: `sprite-env checkpoints create --comment "..."`. Creation takes 10–30 s and pauses running processes. Restore rewinds files, not processes — so Appeals restore **from the laptop**, never from inside a running tick.
- **Billing:** DUB runs in the owner's existing paid org (shared with the owner's production app), so Sprite usage is simply billed; it is torn down after 1 Dec (§11). For reference: the Free plan only applies to the *personal* org: $5 usage/month (plus a one-off $30 Sprites credit for new free orgs). **Past $5 there is no hard stop** — the org moves to Pay As You Go and the whole month is billed from the first cent. Fly has **no billing alerts** yet. Sprites bill CPU ($0.0385/CPU-h, actual use) and memory ($0.021875/GB-h) only while awake; warm/cold Sprites cost only storage (≈$0.02/GB-month cold). Bandwidth isn't metered.

**M0 results (smoke test inside the Sprite, 26 Nov):**

1. ✅ **Anthropic:** the official SDK (`anthropic` 2.14.0 on the Sprite) works with `base_url=<gateway_base_url>` and a placeholder `api_key`. The gateway replaces the key and `anthropic-version` passes through. `usage.input_tokens` / `output_tokens` come back normally (a 56-in/63-out call cost $0.000037).
2. ✅ **GitHub:** `GET /user/repos` returns the 4 `ships-eventually` repos. Note that `pushed_at` is the seed day, which confirms F2 must use commit dates.
3. ✅ **Slack (Bot):** `chat.postMessage` to `#dub` works after `/invite @Sprites Bot`. Messages post as **"Sprites Bot"**. Granted scopes are the defaults (`chat:write,channels:read,channels:history,users:read,team:read`), so there's **no `reactions:read`**: F4 approvals use `approve 12` / `deny 12` text commands, reading `conversations.history`. Adding `reactions:read` / `chat:write.customize` later via the connector's scope editor is optional polish.
4. **Access policy:** the dashboard saved "Allow all sprites" rather than a `dub` prefix. That's acceptable because `dub` is the org's only Sprite (the owner's other apps run on Fly Machines, which can't use connectors), and the connectors are deleted at teardown.
5. **Connect latency:** `sprite exec` into a cold Sprite took up to ~2 min during a Fly incident on 26 Nov, and ~5 s afterwards (documented: 1–2 s). For on-camera beats, wake the Sprite first.
6. Still open: the `sprite-env services create` line works with uvicorn (M1).

---

## 3. Concept & personality

DUB is a small, deeply serious government department. It is never sarcastic and never winks. The comedy comes from treating trivial things with total procedural gravity — and from the fact that its procedures **really happen** (real GitHub issues, real Slack messages, real numbers).

Voice rules:
- Formal civil-service English. Passive voice welcome. Refers to itself as "the Department", to the owner as "the Owner" or "Management".
- Everything has a case number (`DUB-2026-0001`) and a form number (`Form DUB-27b: Notice of Abandonment`).
- Short. A notice is 3–6 sentences, not an essay.
- Notices posted on GitHub appear under the owner's own account (the connector acts as `ships-eventually`). Make this part of the joke: GitHub notices end with *"The Department regrets that this notice is filed under Management's own credentials, as no appropriation was made for a separate identity."*
- It is genuinely helpful underneath: the triage, summaries and handover report must be accurate and useful.
- Every bureaucratic action it takes creates more administration for itself (self-generated cases). It is aware of this and regrets it.

Examples (style targets, not fixed copy):

```
APPLICATION RECEIVED.
Your request has been assigned case number DUB-2026-0014.
The Department notes your intention to abandon your responsibilities for 14 days.
A continuity assessment has been initiated. No action is required from you at this time.
```

```
FORM DUB-27b — NOTICE OF ABANDONMENT
Repository: sipho/budget-tracker
Last activity: 83 days ago. Open issues: 6. Unmerged pull requests: 1.
The Department has assumed custody of this repository pending further instruction.
Case DUB-2026-0003 has been opened. Please do not panic. Panic is not a recognised form.
```

```
STATUS OF THE DEPARTMENT
Unresolved matters: 47
  Inherited from Management: 32
  Generated by the Department's own administrative activity: 11
  Awaiting Management approval: 4 (oldest: 3 days)
Operating budget remaining: $0.0041 of $0.03.
The Department is considering opening an investigation into Management.
```

All persona text goes through `dub/persona.py`, which has an LLM path **and a template fallback** for every message type (so the demo still works if the LLM fails or the Treasury refuses to pay).

---

## 4. Architecture

```
            ┌───────────── Owner ─────────────┐
            │  Slack #dub   ·   CLI   ·   browser (status page)
            └───────┬─────────────────┬───────┘
                    │                 │
  external wake-up  │                 │
  (GH Actions cron, │                 │
   or manual)  ──► POST /tick         │
                    ▼                 ▼
 ┌──────────────────── Sprite "dub" ─────────────────────┐
 │  FastAPI :8080  ── /, /tick, /health                  │
 │  dub.engine     ── tick(): the one loop that does work │
 │    ├ registry   (cases, events — the permanent record) │
 │    ├ intake     (GitHub audit → cases)                 │
 │    ├ triage     (LLM classifies issues → proposals)    │
 │    ├ approvals  (Slack reactions → approved actions)   │
 │    ├ protocol   (check-ins, Disappearance Protocol)    │
 │    ├ treasury   (budget, ledger, model choice)         │
 │    └ persona    (LLM + templates)                      │
 │  SQLite  $DUB_HOME/dub.db                              │
 │  gateway client ── https://api.sprites.dev/v1/gateway  │
 └───────────────┬───────────────┬───────────────┬────────┘
                 ▼               ▼               ▼
              GitHub           Slack     Anthropic (Haiku 5.5,
                                          connector)
```

**The single most important design decision:** all work happens in one idempotent function, `engine.tick(now)`. Every entry point (HTTP `/tick`, CLI `dub tick`, Slack command processing) just calls it. `tick` reads the clock, the database and Slack, decides what's due, does it, logs it. Running it twice in a row must be safe.

**Clock:** all time goes through `dub.clock.now()`, which returns real UTC time plus `state.clock_offset`. `dub clock advance 15d` adds to the offset. This is how the demo fast-forwards through a two-week absence on camera. Tests use the same mechanism.

---

## 5. Data model (SQLite)

```sql
CREATE TABLE cases (
  id          TEXT PRIMARY KEY,        -- 'DUB-2026-0001'
  kind        TEXT NOT NULL,           -- 'abandoned_repo' | 'issue' | 'pull_request' | 'absence' | 'notice' | 'investigation' | 'handover' | 'owner_request'
  origin      TEXT NOT NULL,           -- 'inherited' (from the owner's work) | 'self' (Department's own admin) | 'owner' (owner asked)
  title       TEXT NOT NULL,
  status      TEXT NOT NULL,           -- 'open' | 'awaiting_approval' | 'resolved' | 'dismissed'
  priority    TEXT,                    -- 'critical' | 'routine' | 'abandon'
  repo        TEXT,                    -- 'owner/name'
  ref_url     TEXT,                    -- GitHub URL of the thing this case is about
  record_url  TEXT,                    -- GitHub issue in the registry repo, if filed
  parent_id   TEXT REFERENCES cases(id),
  opened_at   TEXT NOT NULL,
  due_at      TEXT,
  resolved_at TEXT,
  summary     TEXT
);

CREATE TABLE events (                  -- append-only permanent register
  id       INTEGER PRIMARY KEY,
  ts       TEXT NOT NULL,
  case_id  TEXT,
  actor    TEXT NOT NULL,              -- 'department' | 'owner' | 'system'
  kind     TEXT NOT NULL,              -- 'case_opened' | 'notice_sent' | 'approval_requested' | 'approved' | 'denied' | 'action_executed' | 'mode_changed' | 'budget_refused' | ...
  detail   TEXT                        -- JSON
);

CREATE TABLE approvals (
  id            INTEGER PRIMARY KEY,
  case_id       TEXT NOT NULL REFERENCES cases(id),
  action        TEXT NOT NULL,         -- JSON: {"type":"close_issue","repo":"...","number":12,"comment":"..."}
  status        TEXT NOT NULL,         -- 'pending' | 'approved' | 'denied' | 'expired' | 'executed' | 'failed'
  slack_channel TEXT,
  slack_ts      TEXT,                  -- message whose reactions we read
  requested_at  TEXT NOT NULL,
  resolved_at   TEXT
);

CREATE TABLE ledger (                  -- Treasury
  id        INTEGER PRIMARY KEY,
  ts        TEXT NOT NULL,
  case_id   TEXT,
  purpose   TEXT NOT NULL,
  model     TEXT,
  tokens_in INTEGER, tokens_out INTEGER,
  cost_usd  REAL NOT NULL
);

CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- mode: 'NORMAL' | 'ABSENT' | 'DISAPPEARANCE'
-- last_checkin_at, checkin_interval_hours (default 48), absence_until,
-- clock_offset_seconds, budget_usd (default 0.03 — see F7), slack_cursor, next_case_seq
```

Case IDs: `DUB-<year>-<4-digit seq>` from `state.next_case_seq`. Every write to `cases`/`approvals`/`state.mode` also appends an `events` row.

---

## 6. Features

### P0 — must work on camera

**F1. Bootstrap — `dub init`**
- Create DB and default state; call `gateway/list`, cache base URLs for `github`, `slack` and `anthropic`; fail loudly with the `setup_url` if any is missing.
- Ensure the **registry repo** (`$DUB_REGISTRY_REPO`, e.g. `<owner>/dub-registry`) exists. If it doesn't, print instructions for the human to create it (don't create repos automatically).
- Post the founding message to Slack: "The Department of Unfinished Business is now in session."

**F2. Intake audit — `dub audit`** (manual only: CLI or the Slack command `audit`; no automatic daily audit)
- For each repo in `DUB_REPOS`: fetch repo metadata, open issues, open PRs.
- A repo whose **latest commit on the default branch** is older than `DUB_STALE_DAYS` (default 30) → case `abandoned_repo`, origin `inherited`. Use the commit's committer date, not `pushed_at`: demo repos are seeded with backdated commits (`scripts/seed_demo.sh`) but GitHub sets `pushed_at` to the seed day.
- Each open issue/PR in an abandoned repo → child case, origin `inherited`.
- For each new abandoned-repo case: open a **"FORM DUB-27b — Notice of Abandonment"** GitHub issue *in that repo* (allowed without approval), and record it. Each notice also creates a `notice` case with origin `self` — this is the joke and the mechanism.
- Dedupe: never open a second case for the same `ref_url`.

**F3. Triage**
- For open issue/PR cases with no priority: one LLM call per repo (batch the issues) returning JSON `[{number, priority: critical|routine|abandon, reason, proposed_action}]`. Validate the JSON; on failure, fall back to `routine`.
- `abandon` items generate an **approval request** to close the issue with a polite Department comment.
- `critical` items are listed in the handover report and the status summary.

**F4. Approvals over Slack**
- Each approval request is one Slack message in `#dub`: what, why, case number, and "React ✅ to approve or ❌ to deny."
- On tick: for each pending approval, read reactions on its message (`reactions.get`). ✅ → execute the action via the GitHub connector, mark `executed`, post confirmation. ❌ → `denied`, case `dismissed`. Pending longer than 72h (fake-clock time) → `expired` and counts against Management.
- **Text path is primary-safe:** always also accept channel messages `approve 12` / `deny 12` (owner only), since Slack (Bot) lacks `reactions:read` by default.

**F5. Check-ins & owner commands (Slack + CLI)**
- On tick, read new messages in `#dub` since `state.slack_cursor`. Recognised commands (case-insensitive, also via CLI):
  - `check in` → update `last_checkin_at`; if in DISAPPEARANCE, return to NORMAL and post a "Notice of Reappearance".
  - `away 14 days` / `back` → set ABSENT with `absence_until`, open an `absence` case (owner).
  - `status` → the status report (see §3 example). Numbers come from SQL, never the LLM.
  - `report` → regenerate the handover report.
  - `audit` → run the intake audit (F2).
  - `tick` → run `engine.tick()` now.
  - `advance <dur>` (e.g. `advance 17d`) → move the fake clock forward, then tick. This is how the demo fast-forwards a two-week absence on camera without touching a terminal.
  - Only messages from the owner's Slack user ID (`DUB_OWNER_SLACK_ID`) are treated as commands; the Department's own messages are ignored.
- Anything else → `owner_request` case, acknowledged with "APPLICATION RECEIVED." (P1: the Clerk answers it properly.)

**F6. Disappearance Protocol**
- On tick: if mode NORMAL and `now - last_checkin_at > checkin_interval`, **or** mode ABSENT and `now > absence_until + grace`, switch to DISAPPEARANCE.
- Escalation ladder, one step per elapsed interval (fake clock):
  1. *First Reminder* (Slack)
  2. *Second Notice* (Slack, slightly sterner; Pushover if configured — otherwise the Slack mobile push is the on-camera "phone buzz")
  3. *Final Notice* + **Continuity Handover Report** filed as an issue in the registry repo and posted to Slack.
- The handover report (markdown) contains: summary of mode and dates; per repo: last activity, critical issues with links, pending PRs, the Department's recommendation; pending approvals; budget position; full case list. Facts come from the DB; the LLM only writes the short summary paragraphs.
- Every step is a `self` case. Never assume the owner is dead; the wording is "unavailable".

**F7. Treasury** (deliberately simple)
- `state.budget_usd` is the Department's operating budget. Every LLM call goes through `treasury.call_llm(purpose, messages, case_id)`.
- **Demo budget is $0.03.** At Haiku 5.5 prices a $1.00 budget would never run low; $0.03 makes the budget refusal happen for real during the demo. Tune the exact figure in rehearsal so it runs out around beat 7.
- Before calling: if `remaining <= 0`, refuse: log `budget_refused`, use the persona template instead, and add the line "This message was produced without appropriations." No pre-call estimate.
- After calling: cost = `usage.input_tokens × DUB_PRICE_IN + usage.output_tokens × DUB_PRICE_OUT` (per-token prices in `config.py`, defaults from Haiku 5.5's $0.10 / $0.50 per 1M). Record it in `ledger`.
- No automatic model downgrade. One model.
- `status` shows the budget. Running low is a legitimate plot point on camera.

**F8. Persistence & wake-up**
- FastAPI on `0.0.0.0:8080`: `GET /` → plain HTML page "Registry of the Department" (mode, counts, last 20 events, budget). `GET /health`. `POST /tick` requires header `X-DUB-Key: $DUB_TICK_KEY`.
- Register the server as a Sprite **service** so it restarts on wake (`sprite-env services create`, see §2).
- `.github/workflows/dub-tick.yml` in this repo: cron `*/30 * * * *` that does `curl -X POST -H "X-DUB-Key: ..." $DUB_URL/tick`. The key is stored as a GitHub Actions secret. This is the external heartbeat that wakes the Sprite. Disabled first at teardown (§11).
- Demo of persistence: stop the server / let the Sprite sleep, wake it, run `status`, show the same case history.

**F9. Investigation into Management** (P0 — it is the demo's punchline)
- When pending+expired approvals ≥ 3 or the owner has been in DISAPPEARANCE ≥ 2 escalation steps, open an `investigation` case (origin `self`) and file "Investigation into Management — DUB-2026-00xx" in the registry repo, citing real evidence (approval IDs, days ignored). Only one open investigation at a time.

### P1 — in this order, only once P0 is solid (target: Sunday morning)

1. **The Clerk:** free-text Slack messages get one tool-calling pass on Haiku 5.5 with read-only tools `list_cases`, `get_case`, `repo_summary`, `budget`, and one write tool `request_approval(action)` — the Clerk can propose actions but never execute them directly. Use `tool_choice: auto` (forced tool choice is not supported on current models) and `strict: true` tool schemas. This is the most visibly "agentic" moment in the demo.
2. **Appeals (Sprite checkpoints):** before each Final Notice / investigation ruling, create a Sprite checkpoint with a comment naming the case. On camera the owner runs `sprite restore <version>` **from the laptop** ("filing an appeal"), then `status` shows the ruling rescinded. Demonstrates a Sprites-only feature in-character. Commands in §2.
3. **Pushover escalations** for Second/Final Notice via the community connector (check how it injects the user key).

### Stretch — only if everything above is done

- **Supplementary Appropriations:** when the Treasury is exhausted, the Department requests a top-up through Fly's HTTP 402 + Link flow, approved with a tap. On-theme use of a brand-new Fly feature, but it spends real money, so it comes last.

---

## 7. Project layout

```
dub/
  __init__.py
  __main__.py        # CLI: init, audit, tick, checkin, away, back, status, report,
                     #      approve <id>, deny <id>, clock advance <dur>, clock reset, serve
  config.py          # env vars, model prices
  clock.py
  db.py              # schema, migrations, helpers, event logging
  gateway.py         # resolve base URLs via /gateway/list; GitHub/Slack/Anthropic clients; Fake for DUB_FAKE=1
  registry.py        # case creation, numbering, queries, counts
  intake.py
  triage.py
  approvals.py
  protocol.py        # modes, check-ins, escalation ladder, handover report
  treasury.py
  persona.py         # system prompt + templates per message type
  engine.py          # tick()
  web.py             # FastAPI app
tests/
  fixtures/          # canned GitHub/Slack/Anthropic responses
  test_engine.py     # NORMAL → missed check-in → 3 escalations → handover → investigation, with fake clock
  test_treasury.py
  test_approvals.py
scripts/smoke.py     # M0: one call each to GitHub, Slack, Anthropic through the gateway
.github/workflows/dub-tick.yml
README.md            # what it is, the demo GIF, setup, architecture diagram
TEARDOWN.md          # §11 — run after the winners email (1 Dec)
```

Environment variables:

```
DUB_HOME=~/dub-data
DUB_REPOS=owner/repo-a,owner/repo-b,owner/repo-c
DUB_REGISTRY_REPO=owner/dub-registry
DUB_SLACK_CHANNEL=C0123456789   # channel ID of #dub
DUB_OWNER_SLACK_ID=U0123456789  # only this user's messages are commands
DUB_STALE_DAYS=30
DUB_MODEL=claude-haiku-5-5
DUB_PRICE_IN=0.0000001          # $ per input token  ($0.10 / 1M)
DUB_PRICE_OUT=0.0000005         # $ per output token ($0.50 / 1M)
DUB_BUDGET_USD=0.03
DUB_TICK_KEY=<random string>
DUB_FAKE=0
```

No provider credentials in env or code — those live in the connectors. The Anthropic key stored in the connector is a **new, dedicated key with a low spend limit**, not any existing production key.

---

## 8. Human setup checklist (the owner does these; Claude Code should print them in the README)

1. Sign up for Fly.io (Free Plan) and install the Sprites CLI: `curl https://sprites.dev/install.sh | bash`, then `sprite login`.
2. `sprite create dub`.
3. In the Fly dashboard → Sprites → Connectors: connect **GitHub** and **Slack**. Access policy: Sprite name prefix `dub`. Optionally restrict GitHub to `/repos/<owner>/*` and `/user/*`.
3b. Create a new Anthropic API key (console.anthropic.com) named `dub-hacksgiving` with a low monthly spend limit, and add it as the **Anthropic** connector (Sprites → Connectors → Add connector). Access policy: Name Prefix `dub`.
4. Create 3 demo repos on GitHub (a demo user/org, not a work account) with realistic abandoned-project content: a few open issues (one genuinely critical, e.g. "API key exposed in README" — fake key!, a few trivial ones), one stale PR. Create the `dub-registry` repo.
5. Create a **clean demo Slack workspace** (nothing from real work visible on camera) with channel `#dub`; invite the connector's bot if required. Note the channel ID and your user ID.
6. `sprite console -s dub`, clone this repo, install, `python -m dub init`.
7. `sprite url update --auth public` (needed for the GitHub Actions heartbeat; `/tick` is protected by `DUB_TICK_KEY`).
8. Add `DUB_URL` and `DUB_TICK_KEY` as GitHub Actions secrets in this repo.

---

## 9. Build plan

| When (SAST) | Milestone | Done when |
|---|---|---|
| Thu evening | **M0 Smoke test** | Inside the Sprite: `gateway/list` shows GitHub, Slack and Anthropic; `scripts/smoke.py` lists repos, posts "hello" in `#dub`, gets one Haiku 5.5 completion with token usage. The four "still to confirm" items in §2 settled and written back. Demo repos created. |
| Fri | **M1 Registry + intake** | `init`, `audit`, `status`, `demo-reset` work; Notices of Abandonment appear on GitHub; cases in SQLite; fake gateway + tests passing. |
| Sat | **M2 The protocol** | Triage, Slack approvals, Slack commands incl. `advance`, fake clock, full Disappearance ladder, handover report, Investigation, Treasury. `test_engine.py` covers the whole ladder. **Record a rough backup take Saturday night.** |
| Sun morning | **P1** | Clerk, then Appeals, then Pushover — only what is solid. |
| Sun afternoon | **M3 Ship** | Heartbeat workflow live, README with diagram, TEARDOWN.md, demo rehearsed twice from a clean DB, video recorded, **posted by ~20:00 SAST** tagging @flydotio. |
| **Mon 10:00 SAST** | Hard deadline | buffer only |

Add `python -m dub demo-reset` early: wipes the DB, closes DUB-created issues in demo repos (only issues the Department itself opened), resets clock. You'll need it for rehearsals.

---

## 10. Demo script (target: under 2 minutes)

1. **Hook (0:00–0:10)** — "I'm going on holiday. My side projects aren't. So I hired a bureaucracy." Show `#dub` and the Sprite.
2. **Intake (0:10–0:35)** — `audit` in Slack. Cut to GitHub: Notices of Abandonment appearing on real repos.
3. **Triage + approval (0:35–0:55)** — Slack approval request for a junk issue; react ✅; issue closes on GitHub with the Department's comment.
4. **Leaving (0:55–1:05)** — In Slack: "away 14 days". APPLICATION RECEIVED.
5. **Time passes (1:05–1:30)** — `advance 17d` in Slack. First Reminder → Second Notice (phone buzzes on the lock screen) → Final Notice → Continuity Handover Report filed in `dub-registry` with the critical issue flagged.
6. **Persistence (1:30–1:40)** — Let the Sprite sleep / restart the service; `status` — same cases, same history. "It lives on a Sprite. It remembers."
7. **The twist (1:40–1:55)** — `status`: the backlog breakdown, budget running low, then "Investigation into Management" appears in the registry.
8. **Close (1:55–2:00)** — "Department of Unfinished Business. Your unfinished business is now our problem."

Every number and link shown on screen must be real output from the system.

**Recording notes:** 90–120 s, 1920×1080, uploaded natively to X (free accounts cap at 2:20), captions burned in (X autoplays muted). Record each beat separately with `demo-reset` between rehearsals, then stitch; cut every wait. Slack at 125% zoom beside GitHub, dark mode, notifications off except the phone shot. Phone: record the iPhone screen over cable with QuickTime → New Movie Recording → iPhone. Post: hook line + video + @flydotio + #Hacksgiving + repo link; reply thread with the architecture diagram, the connectors used, how checkpoints become appeals, and a screenshot of a real handover issue.

---

## 11. After the hackathon — tear everything down

DUB runs in the owner's existing Fly org (the one that also runs the owner's production app), so its usage lands on that bill. After the winners email (1 Dec) — judges may look at the live agent until then — follow `TEARDOWN.md`:

1. Disable the GitHub Actions heartbeat workflow **first** (each wake-up is billed usage).
2. `sprite destroy dub`; confirm `sprite list` is empty.
3. Fly dashboard → personal org → Sprites → Connectors: delete the GitHub, Slack and Anthropic connectors. **Do not touch any other app or its machines.**
4. Revoke the `dub-hacksgiving` Anthropic key; revoke the Fly OAuth app on the demo GitHub user; uninstall the Slack app / delete the demo Slack workspace.
5. Keep the public `dub` repo (portfolio). Archive or delete the demo GitHub user's repos if you like.
6. Next Fly invoice: confirm no Sprite line items after the teardown date.

During the hackathon, check the Fly dashboard's usage page once (Sunday) to see what the week cost.
