# Demo runbook

Everything on camera happens in **Safari**: Slack `#dub` + GitHub (`ships-eventually`). No terminal on screen.

## Before each take (terminal, off camera)

```bash
sprite console -s dub
cd ~/dub && . .venv/bin/activate
python -m dub demo-reset --yes       # closes the Department's filings, reopens anything it closed, wipes DB
python -m dub init                   # founding message in #dub
python -m dub budget 0.003           # full run ~$0.0015 + one Clerk question ~$0.001: money runs out at the investigation (beat 7). Tune after a rehearsal.
python -m dub watch                  # keep this running: replies arrive within ~3 s; the open console keeps the Sprite awake
```

## The script (typed in Slack as Management)

| Beat | Type in `#dub` | What appears |
|---|---|---|
| 1 Hook | — | Title card: "I'm going on holiday. My side projects aren't. So I hired a bureaucracy." |
| 2 Intake | `audit` | INTAKE COMPLETE + a FORM DUB-27b Notice of Abandonment on each repo (cut to GitHub) |
| 3 Triage | (same tick) | SCHEDULE OF PROPOSED CLOSURES with the junk issues |
| 3b Ask | `what's the most urgent thing in my repos?` | REPLY FROM THE CLERK: looks up the records and names the exposed API key, with case numbers |
| 3 Approve | `approve 1` | DECISION RECORDED; the issue closes on GitHub with the Department's comment (cut to GitHub) |
| 4 Leaving | `away 14 days` | APPLICATION RECEIVED … "abandon your responsibilities for 14 days" |
| 5 Time passes | `advance 17d` | Calendar advanced → lapsed approvals → FIRST REMINDER → SECOND NOTICE → FINAL NOTICE + Continuity Handover Report (cut to dub-registry: critical API-key issue flagged). Phone buzzes. |
| 6 Persistence | (terminal off camera: stop `watch`, `sprite-env services restart dub` or let it sleep) then `status` | Same cases, same history. "It lives on a Sprite. It remembers." |
| 7 Twist | `advance 1d` then `status` | INVESTIGATION INTO MANAGEMENT filed in dub-registry; status shows self-generated matters, lapsed approvals, budget low |
| 8 Close | `check in` | NOTICE OF REAPPEARANCE … "Reappearance is not, in itself, an explanation." |

Other commands: `check in`, `back`, `status`, `report`, `approve all`, `deny 3`, `tick`. Anything else goes to the Clerk, which answers from the records (or, without budget, APPLICATION RECEIVED with a case number).

## Recording checklist
- Safari only; Slack at 125% zoom; dark mode; banners dismissed; profile panel closed (it shows the email).
- Phone: Slack mobile signed into the DUB workspace; record its screen via QuickTime → New Movie Recording → iPhone.
- Record beat by beat; `demo-reset` between full rehearsals.
