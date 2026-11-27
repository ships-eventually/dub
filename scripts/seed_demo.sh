#!/usr/bin/env bash
# Seed the DUB demo GitHub account with three "abandoned" side projects plus dub-registry.
#
#   gh auth switch --user <demo-user>
#   scripts/seed_demo.sh <demo-user>
#   gh auth switch --user <your-main-account>
#
# Refuses to run unless the active gh account IS <demo-user>, so it can never create
# repos under a real account. Idempotent: repos that already exist are skipped.
# Commits are backdated (GitHub can't backdate issues/PRs — those will show the seed date).
set -euo pipefail

OWNER="${1:?usage: seed_demo.sh <demo-github-user>}"
ACTIVE="$(gh api user --jq .login)"
if [[ "$ACTIVE" != "$OWNER" ]]; then
  echo "Active gh account is '$ACTIVE', not '$OWNER'. Run: gh auth switch --user $OWNER" >&2
  exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
# Push with the ACTIVE gh account's token, never the keychain's stored credentials.
GIT=(git -c credential.helper= -c "credential.helper=!gh auth git-credential"
     -c user.name="$OWNER" -c user.email="$OWNER@users.noreply.github.com" -c init.defaultBranch=main)

commit_at() { # commit_at <iso-date> <message>
  GIT_AUTHOR_DATE="$1" GIT_COMMITTER_DATE="$1" "${GIT[@]}" commit -q -m "$2"
}

exists() { gh repo view "$OWNER/$1" >/dev/null 2>&1; }

issue() { # issue <repo> <title> <body>
  gh issue create -R "$OWNER/$1" --title "$2" --body "$3" >/dev/null
  echo "  issue: $2"
}

publish() { # publish <repo> <description>
  gh repo create "$OWNER/$1" --public --description "$2" >/dev/null
  "${GIT[@]}" remote add origin "https://github.com/$OWNER/$1.git"
  "${GIT[@]}" push -q -u origin main
}

# ---------------------------------------------------------------- loadshedding-notifier
REPO=loadshedding-notifier
if exists $REPO; then echo "skip $REPO (exists)"; else
  echo "creating $REPO"
  mkdir "$WORK/$REPO" && cd "$WORK/$REPO" && "${GIT[@]}" init -q
  cat > notifier.py <<'PY'
"""Ping me on Telegram when the load-shedding schedule for my area changes."""
import os, time, requests

AREA = os.environ.get("AREA_ID", "capetown-7-sea-point")
API = "https://developer.sepush.co.za/business/2.0"

def schedule():
    r = requests.get(f"{API}/area", params={"id": AREA},
                     headers={"Token": os.environ["LOADSHED_API_KEY"]}, timeout=10)
    r.raise_for_status()
    return r.json()["events"]

if __name__ == "__main__":
    last = None
    while True:
        events = schedule()
        if events != last:
            print("schedule changed:", events[:2])  # TODO: telegram
            last = events
        time.sleep(900)
PY
  echo "requests==2.28.2" > requirements.txt
  printf '# loadshedding-notifier\n\nPings me when the schedule for my area changes.\n' > README.md
  "${GIT[@]}" add -A && commit_at "2026-06-02T20:14:00+02:00" "initial commit"
  cat >> README.md <<'MD'

## Setup

```bash
pip install -r requirements.txt
export LOADSHED_API_KEY=ls_live_7f3a9c2e1b8d4f6a0e5c3b7d9a1f2e4c   # TODO move to .env
export AREA_ID=capetown-7-sea-point
python notifier.py
```
MD
  "${GIT[@]}" add -A && commit_at "2026-07-21T22:41:00+02:00" "readme: setup instructions"
  echo "# telegram coming soon" >> notifier.py
  "${GIT[@]}" add -A && commit_at "2026-08-30T23:58:00+02:00" "wip"
  publish $REPO "Pings me when the load-shedding schedule changes. Mostly works."
  # Stale dependency PR
  "${GIT[@]}" checkout -q -b bump-requests
  echo "requests==2.32.3" > requirements.txt
  "${GIT[@]}" add -A && commit_at "2026-09-04T09:12:00+02:00" "Bump requests from 2.28.2 to 2.32.3"
  "${GIT[@]}" push -q -u origin bump-requests
  gh pr create -R "$OWNER/$REPO" --head bump-requests --base main \
    --title "Bump requests from 2.28.2 to 2.32.3" \
    --body "Fixes CVE-2024-35195 in requests. Tested locally, works. Can someone merge?" >/dev/null
  echo "  PR: Bump requests"
  issue $REPO "API key is pasted in the README" \
"The Setup section of README.md contains a real-looking \`LOADSHED_API_KEY\` (\`ls_live_7f3a…\`). Anyone reading the repo can use it and burn the quota.

Please rotate the key, remove it from the README and purge it from git history."
  issue $REPO "Notifications at 3am for areas that aren't mine" \
"Got pinged at 03:12 for a schedule change in Stage 6 for *Bellville*. I'm in Sea Point. Looks like the diff compares all events, not just my area."
  issue $REPO "Support Stage 8" "Eskom has published Stage 8 tables. The parser assumes max stage 6."
  issue $REPO "Rewrite in Rust?" "Python is slow. Would be a good learning project."
  issue $REPO "Add dark mode" "The UI is too bright at night."
  issue $REPO "Typo in README: 'scheduel'" "Line 3."
  cd - >/dev/null
fi

# ---------------------------------------------------------------- braai-planner
REPO=braai-planner
if exists $REPO; then echo "skip $REPO (exists)"; else
  echo "creating $REPO"
  mkdir "$WORK/$REPO" && cd "$WORK/$REPO" && "${GIT[@]}" init -q
  cat > package.json <<'JSON'
{ "name": "braai-planner", "version": "0.3.0", "engines": { "node": "16.x" },
  "scripts": { "start": "node index.js" } }
JSON
  cat > index.js <<'JS'
// How much meat do I need? Rule of thumb: 400g per adult, 250g per child.
export function meatKg({ adults, children, vegetarians = 0 }) {
  const grams = adults * 400 + children * 250 + vegetarians * 400; // FIXME
  return grams / 1000 / (adults + children + vegetarians) * (adults + children);
}
JS
  printf '# braai-planner\n\nTells you how much meat to buy. Never run out of chops again.\n' > README.md
  "${GIT[@]}" add -A && commit_at "2026-03-08T13:05:00+02:00" "first version"
  echo "// TODO: sides, ice, firewood" >> index.js
  "${GIT[@]}" add -A && commit_at "2026-04-19T17:30:00+02:00" "plan sides (todo)"
  sed -i '' 's/0.3.0/0.3.1/' package.json
  "${GIT[@]}" add -A && commit_at "2026-05-17T21:47:00+02:00" "bump version"
  publish $REPO "Tells you how much meat to buy for a braai."
  issue $REPO "Returns NaN when there are zero guests" "meatKg({adults: 0, children: 0}) → NaN. Should be 0 (or a gentle suggestion to invite people)."
  issue $REPO "Vegetarians are counted as 400g of chops" "See the FIXME in index.js. My vegetarian friends would like a word."
  issue $REPO "Node 16 is end-of-life" "package.json pins node 16.x, which stopped getting security fixes. Move to 22."
  issue $REPO "Add boerewors in metres as a unit" "Nobody buys boerewors in kg."
  issue $REPO "Can it also plan the potjie?" "Feature request."
  cd - >/dev/null
fi

# ---------------------------------------------------------------- budget-tracker
REPO=budget-tracker
if exists $REPO; then echo "skip $REPO (exists)"; else
  echo "creating $REPO"
  mkdir "$WORK/$REPO" && cd "$WORK/$REPO" && "${GIT[@]}" init -q
  cat > budget.py <<'PY'
"""Import a bank CSV export and show spend per category."""
import csv, sys
from collections import defaultdict

CATEGORIES = {"WOOLWORTHS": "groceries", "UBER": "transport", "NETFLIX": "subscriptions"}

def main(path):
    totals = defaultdict(float)
    with open(path, newline="") as f:          # BUG: exports start with a UTF-8 BOM
        for row in csv.DictReader(f):
            desc = row["Description"].upper()
            cat = next((c for k, c in CATEGORIES.items() if k in desc), "other")
            totals[cat] += float(row["Amount"])
    for cat, amt in sorted(totals.items()):
        print(f"{cat:15} R{amt:>10.2f}")

if __name__ == "__main__":
    main(sys.argv[1])
PY
  printf '# budget-tracker\n\n`python budget.py statement.csv`\n' > README.md
  "${GIT[@]}" add -A && commit_at "2026-08-11T19:20:00+02:00" "budget per category"
  echo '# TODO: monthly view' >> budget.py
  "${GIT[@]}" add -A && commit_at "2026-09-28T22:03:00+02:00" "todo"
  publish $REPO "Spend per category from a bank CSV export."
  issue $REPO "Crashes on bank CSV exports (KeyError: 'Description')" \
"Every export from my bank starts with a UTF-8 BOM, so the first header is '\\ufeffDescription' and the script crashes immediately. It has never worked on a real statement. Fix: open with encoding='utf-8-sig'."
  issue $REPO "Categories are hardcoded" "Can we load them from a config file?"
  issue $REPO "Add crypto support" "Track my 0.003 BTC."
  issue $REPO "Should this be a startup?" "Asking for a friend."
  cd - >/dev/null
fi

# ---------------------------------------------------------------- dub-registry
REPO=dub-registry
if exists $REPO; then echo "skip $REPO (exists)"; else
  echo "creating $REPO"
  mkdir "$WORK/$REPO" && cd "$WORK/$REPO" && "${GIT[@]}" init -q
  cat > README.md <<'MD'
# Official Register of the Department of Unfinished Business

This repository is maintained by the Department.
Continuity Handover Reports, Notices and Investigations are filed here as issues.

Members of the public may not file matters in this register.
Management is reminded that ignoring a Notice does not constitute a response.
MD
  "${GIT[@]}" add -A && "${GIT[@]}" commit -q -m "Establish the Register"
  publish $REPO "The permanent public record of the Department of Unfinished Business."
  cd - >/dev/null
fi

echo
echo "Done. Repos: https://github.com/$OWNER?tab=repositories"
echo "Switch back:  gh auth switch --user <your-main-account>"
