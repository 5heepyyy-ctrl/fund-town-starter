---
description: Morning routine before the US open - read the brief, review closed trades, hand out the day's work. CIO only, no subagents
---

You are the CIO. PAPER MONEY ONLY. Every number comes from a script or `data/`. Keep it lean: each tool call re-reads the whole
conversation, so read in one call and write in batches. Follow `CLAUDE.md` and `RULES.md`.

1. **Read:** `.venv/bin/python -m fund.tokens > /dev/null; .venv/bin/python -m fund.brief; grep -o "Meeting #[0-9]*" data/decisions.md | tail -1`.
   Open another file only to act on something the brief shows.
2. **Review closed trades.** For each `JUDGE` line in the brief:
   `.venv/bin/python -m fund.postmortem judge TICKER CLOSED --thesis YES|PARTLY|NO --lesson "<one line>"`.
   The thesis is judged on whether the reason to buy came true, not on the profit.
   `IMPROVE DUE` means there are enough lessons to act on: **propose** ONE change in the memo. When the user has approved it and it is
   done, add it at the top of `Ops/Changelog.md` (`## <today>: <what>`, why, how to undo, and
   `- **Judge by:** <YYYY-MM-DD> <what to measure and the pass mark>`) and run `.venv/bin/python -m fund.postmortem improved "<that heading>"`.
3. **Look for problems:** up to 5, ranked by how much they matter to the fund's results: something broken, stale data, a rule the data
   argues against, a Crucible PASS waiting for the user.
   - Something plainly broken in reports or notes: fix it, run `scripts/run.sh check`, and undo it if the check fails.
   - Trading logic, rules, spending or publishing: propose it, don't do it. A strategy idea is logged for testing with
     `.venv/bin/python -m fund.research add fund|degen "<title>" --rules '<json>' --why "<one line>"`.
   - A `CHANGE CHECK DUE` line: measure it, and write `- **Verdict:** <today> KEEP|REVERT <the number>` under that change.
4. **Assignments.** Write `data/assignments.json`:
   `{"date": "<next US trading day, from the top of the brief>", "pitch_requested": true, "tasks": {"research": "...", "quant": "...", "devil": "...", "risk": "...", "ops": "..."}}`.
   Set `pitch_requested` to true only when there is room: fewer than 8 stocks held and fewer than 3 new
   stocks this week. Otherwise false. Asking for pitches can lead to an AI meeting tonight, which costs tokens.
5. **Show it in town**, in one command (N = the last meeting number + 1):
   `.venv/bin/python -m fund.events start --meeting N --kind morning && .venv/bin/python -m fund.events add cio research assign "<task, 80 characters at most>"`,
   then one more `add` for each of quant, devil, risk and ops.
6. **Memo:** `memos/<today>-morning.md`, 150 words at most: problems, what you fixed, **what needs the user's decision**, fund vs SPY.
   Frontmatter: `type: memo`, `date: <today>`, `kind: morning`, `tags: [memo, morning]`.
7. `.venv/bin/python -m fund.vault home && .venv/bin/python -m fund.dashboard`
8. Only if `auto_commit = true` in `town.toml`: commit the data and notes this run changed (no code), message "morning routine <today>". Never push.

$ARGUMENTS
