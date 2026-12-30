**What changed, and why:**

**How I tested it:**

- [ ] `scripts/run.sh check` ends with `CHECK OK`
- [ ] Paper money only: nothing connects to a broker or places real orders
- [ ] No books (`data/`), notes, PINs or keys are included
- [ ] If a trading rule changed: the backtest is here (after costs, on data it was not tuned on)
- [ ] If a number in `fund/config.py` changed: `RULES.md` changed too
- [ ] If I added art: I have the right to share it under the MIT licence

The owner reviews and merges. Security problem? Don't open a pull request: see `SECURITY.md`.
