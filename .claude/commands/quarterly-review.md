---
description: Quarterly strategy verdict - the only routine that judges whether the strategy works
---

Run this on the first weekend after a quarter ends, or early when `fund.review` lists an early-review trigger.
Follow `CLAUDE.md` and `RULES.md`. PAPER MONEY ONLY.

1. Read `RULES.md` and the last quarterly memo, if there is one.
2. Numbers: `.venv/bin/python -m fund.review` (writes `data/review.json`), `.venv/bin/python -m fund.shadow`, `.venv/bin/python -m fund.scorecard report`.
3. **Verdict,** only if `verdict_ready` is true in `data/review.json` (at least 20 closed stock trades and a full quarter). Otherwise write
   "too early: report only" and go to step 5.
   - **KEEP:** the fund's Sharpe is at least SPY's, or within 0.2 of it with a smaller biggest fall, and the profit factor is above 1.
   - **WATCH:** more than 0.2 behind SPY on Sharpe, but the profit factor is above 1 and the rules were followed.
   - **PROPOSE CHANGE:** the profit factor is 1 or lower, or the fund is behind SPY on both Sharpe and biggest fall two quarters in a row.
   Compare with the backtest: `.venv/bin/python -m fund.backtest --start 2022-01-01`. A live result far outside it is a finding in itself.
4. **If PROPOSE CHANGE:** log the idea and test it in the Crucible:
   `.venv/bin/python -m fund.research add fund "<title>" --rules '{"lab_strategy": "S1 Momentum", "changes": {"<setting>": <value>}, "knob": "<setting>"}' --why "<one line>"`,
   then `.venv/bin/python -m fund.research record <id>`. The settings are in `BASE` in `fund/lab.py`. Ask **devils-advocate** to argue against it.
   A PASS is a proposal: **the user approves or rejects it.** If the honest answer is "just hold SPY", say that.
5. Write `memos/<year>-Q<n>-review.md` (300 words at most; frontmatter `type: memo`, `date: <today>`, `tags: [memo, quarterly]`): verdict,
   numbers, what worked, what didn't, any proposal. Append the verdict to `data/decisions.md` under
   `## <today>: Quarterly review Q<n>`.
6. `.venv/bin/python -m fund.goals && .venv/bin/python -m fund.vault all && .venv/bin/python -m fund.dashboard`
7. Only if `auto_commit = true` in `town.toml`: commit the data and notes this run changed (no code), message "quarterly review <year>-Q<n>". Never push.

$ARGUMENTS
