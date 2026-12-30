---
description: Weekly fund review (weekend) - fund vs SPY, track records, screen, watchlist
---

Run the weekly review as CIO. Follow `CLAUDE.md` and `RULES.md`. PAPER MONEY ONLY. This is a health check: **no rule changes here.**
Read everything in step 1 and write everything in step 4, to save tokens.

1. **Read** `RULES.md` and, in parallel, run:
   ```bash
   .venv/bin/python -m fund.data update | tail -3; .venv/bin/python -m fund.portfolio mark | tail -3
   .venv/bin/python -m fund.tokens > /dev/null; echo "== BRIEF"; .venv/bin/python -m fund.brief
   echo "== PERIODS"; .venv/bin/python -m fund.review --periods
   echo "== WEEK"; .venv/bin/python -m fund.postmortem weekly
   echo "== SCREEN"; .venv/bin/python -m fund.signals --screen 12
   echo "== WATCHLIST"; cat data/watchlist.csv
   echo "== LAST WEEKLY"; grep -A2 "(weekly review)" data/decisions.md | tail -3
   echo "== DEGEN"; .venv/bin/python -m fund.degen_live report | head -60; .venv/bin/python -m fund.degen_live health
   echo "== MEETING"; grep -o "Meeting #[0-9]*" data/decisions.md | tail -1
   ```
2. **Judge** (no tool calls):
   - Fund vs SPY for the week, the month and since the start: return, volatility, biggest fall, Sharpe.
   - Which roles add value, and which don't? Calls younger than 20 trading days are still pending.
   - Closed trades, idle cash, any broken stop, size or exit rule.
   - Fund vs the plain rules (the shadow book). If the meetings keep costing money, say so.
   - The Degen: how he is doing and who is in jail. Report only; nobody steers him.
   - If the brief lists an early-review trigger, put it at the top of the memo and suggest `/quarterly-review`.
3. **Screen and watchlist:** look at the top 5 of the screen. A name already judged keeps its verdict unless its numbers changed a lot.
   Only for new names, start ONE **research-analyst** to check their quality. Keep the watchlist to 15 names or fewer; drop broken ideas.
   Verdicts start with WATCH, PASS, VETO or DROPPED (code reads the first word).
4. **Write:** the watchlist, then append to `data/decisions.md`
   `## <today>: Meeting #<N> (weekly review) · [[memos/<today>-weekly|<today> weekly]]` with one reason per name kept, dropped or passed.
   Then `memos/<today>-weekly.md` (300 words at most; frontmatter `type: memo`, `date: <today>`, `tags: [memo, weekly]`), then:
   ```bash
   .venv/bin/python -m fund.events start --meeting <N> --kind weekly
   .venv/bin/python -m fund.events add cio ops note "<fund vs SPY this week>"
   .venv/bin/python -m fund.events add cio ops decision "<watchlist: kept, dropped>"
   .venv/bin/python -m fund.goals && .venv/bin/python -m fund.vault all && .venv/bin/python -m fund.dashboard
   ```
5. Only if `auto_commit = true` in `town.toml`: commit the data and notes this run changed (no code), message "weekly review <today>". Never push.

$ARGUMENTS
