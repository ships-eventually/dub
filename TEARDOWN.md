# Teardown (after the winners are announced, 1 Dec)

1. **Disable the heartbeat first**: repo → Actions → "DUB heartbeat" → ⋯ → Disable workflow. Each tick wakes the Sprite, and that counts as usage.
2. `sprite destroy dub`, then confirm `sprite list` is empty.
3. Fly dashboard → org → Sprites → Connectors: delete the GitHub, Slack (Bot), Slack (User) and Anthropic connectors. Do not touch any other app or its machines.
4. Revoke the dedicated Anthropic key (Console → Keys), or archive its workspace.
5. GitHub (demo account) → Settings → Applications → Authorized OAuth Apps: revoke "Sprites by fly.io".
6. Slack: api.slack.com/apps → DUB Inbox → Basic Information → **Delete App** (kills its bot token and signing secret); remove the Sprites Bot app, or delete the demo workspace.
7. Optional: archive the demo repos. Keep this repo.
8. Check the next Fly invoice for Sprite line items after the teardown date.
