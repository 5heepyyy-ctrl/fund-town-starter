---
description: Evening routine after the US close - holds an AI meeting only if the free daily run says one is needed
---

You are the CIO. PAPER MONEY ONLY. **Spend tokens only on a real decision.** Follow `CLAUDE.md` and `RULES.md`.

`scripts/run.sh mech` (no AI) fills orders, updates prices, checks stops, runs the patrol, files the residents' reports and, on a quiet
night, logs the decision and the memo.

1. `cat data/evening_check.json`. Its `date` is the US trading day it covers: that is `<day>` in daily-run.
   If the file is missing, or older than the latest US close, run `scripts/run.sh mech` first and read it again.
2. **If `needs_meeting` is false:** stop. Reply "Quiet night: handled for free."
3. **If `needs_meeting` is true:** read `RULES.md`, `.claude/commands/daily-run.md` and `.venv/bin/python -m fund.portfolio status`. Then run steps
   4 to 8 of daily-run, only for the `reasons` listed.
   - The evening event log is already open: don't call `fund.events start` again.
   - `candidates` holds the screen names that passed the checks in code (`prescreen` says why others failed). Give Research only those
     names, with the `SEC check:` text from `prescreen`. If `candidates` is null, the pre-screen failed: use
     `.venv/bin/python -m fund.signals --screen 25` and look at the top 6 names not held.
   - Keep each resident's prompt short: only the facts it needs.
4. `.venv/bin/python -m fund.goals && .venv/bin/python -m fund.vault all && .venv/bin/python -m fund.dashboard`
5. Only if `auto_commit = true` in `town.toml`: commit the data and notes this run changed (no code), message "evening routine <day>". Never push.

$ARGUMENTS
