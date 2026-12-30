---
description: Full daily run after the US close - prices, stops, meeting, decision, memo
---

Run today's fund meeting as CIO. Follow `CLAUDE.md` and `RULES.md`. PAPER MONEY ONLY.

`<day>` below is the US trading day this run covers: SPY's `last_date` in the output of step 2. Use it in the event log, the
decision heading and the memo's name, even if the date is already different where the user lives.

1. **Fill pending orders:** `.venv/bin/python -m fund.portfolio fill-pending`
2. **Update prices:** `.venv/bin/python -m fund.data update`, then `.venv/bin/python -m fund.data universe-update` (the screen ranks on these).
   If data is stale or missing, say so in the memo and make no new trades on it.
3. **Check the books:** `.venv/bin/python -m fund.stops` (queues forced sells, raises trailing stops), then `.venv/bin/python -m fund.patrol`. Any ALERT goes in
   the memo and is dealt with in the meeting. Then the screen: `.venv/bin/python -m fund.signals --screen 25`.
4. **Meeting.** N = the last meeting number in `data/decisions.md` + 1 (1 if there is none). Start the log:
   `.venv/bin/python -m fund.events start --meeting N --date <day>`.
   a. **research-analyst** first. Give it the screen, plus the output of `.venv/bin/python -m fund.postmortem lessons <held and watchlist tickers>`.
   b. From each pitch, take the **checkable claims** (catalyst, "wrong if", numbers it relies on) and write a one-line thesis.
      Don't pass on the persuasive write-up. No pitches and nothing to sell? Go to step 5.
   c. Start these **three in parallel, in one message**. None of them sees another's output, or the lessons from step a:
      - **quant-analyst** gets the tickers and the claims
      - **devils-advocate** gets the tickers and the one-line thesis
      - **risk-manager** gets the tickers only
   d. Read all three. If they truly conflict (Risk approves, the Devil says BEAR:HIGH), log ONE `debate` event from cio to cio with
      each position.

   **Logging:** after each resident reports, save its real output to `data/events/_last.txt` (create the folder if needed) and run
   `.venv/bin/python -m fund.events add FROM TO TYPE "short text" --full-file data/events/_last.txt`
   Residents: cio research quant devil risk ops. Types: brief pitch data bear veto approve debate decision booking note.
   Keep the short text to 90 characters or fewer, and only restate the report.
5. **Decide** as CIO. No trade is a valid decision. The Risk Manager's VETO is final for this meeting.
6. **operations:** give it your decision and every role's call per ticker, and `<day>`. It queues orders, rebalances the SPY sleeve, logs the
   decision, updates the watchlist, stock notes and scorecard, and marks to market.
7. Log the decision (cio to ops, `decision`) and the result (ops to cio, `booking`) as events.
8. Write `memos/<day>.md`, 250 words at most, blunt. Start it with:
   ```
   ---
   type: memo
   date: <day>
   meeting: <N>
   tags: [memo]
   ---
   ```
   One line on the Degen at most, from `.venv/bin/python -m fund.degen_live status`. Don't run him.
   Optional: 1 to 3 short off-duty conversations in `data/chatter_extra.json`; the format is at the top of `fund/chatter.py`.
9. `.venv/bin/python -m fund.goals && .venv/bin/python -m fund.vault all && .venv/bin/python -m fund.dashboard`
10. Only if `auto_commit = true` in `town.toml`: commit the data and notes this run changed (no code), message "daily run <day>". Never push.

$ARGUMENTS
