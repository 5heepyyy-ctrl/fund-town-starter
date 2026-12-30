"""Shadow book: do the AI meetings add value over the plain rules?

Runs the fund's mechanical core (fund.lab S1 Momentum: same universe, stops, risk sizing, costs and a SPY sleeve rebalanced
daily like live) from the fund's first day on the same money, and compares it with the real paper fund (data/nav.csv), which
the residents' meetings steer. Judge it at the quarterly review, not daily: a few weeks is noise.

  python -m fund.shadow
"""

from __future__ import annotations

import json
import sys

import pandas as pd

from . import config as C

# When you change a trading rule, the lab must keep the old rule for the days before it. Put the OLD values in
# RULES_BEFORE and the new ones here under the first US close whose decisions used them, for example:
#   RULES_BEFORE = dict(risk=0.02, max_new=3, sleeve_gate="always")
#   DATED = {"2030-01-31": dict(risk=0.01, max_new=2)}
RULES_BEFORE: dict = {}
DATED: dict = {}


def strategy() -> dict:
    from . import lab

    return dict(lab.STRATEGIES["S1 Momentum"], **{"daily_sleeve": True, **RULES_BEFORE, "dated": DATED})


def compare() -> dict:
    from . import lab

    p = C.DATA / "nav.csv"
    real = pd.read_csv(p, parse_dates=["date"]).set_index("date").nav if p.exists() else pd.Series(dtype=float)
    if len(real) < 2:
        return {"line": "Shadow book: needs 2+ days of NAV."}
    if not lab.ready():
        return {"line": "Shadow book: needs the stock list's prices. Run python -m fund.data universe-update."}
    cap = float(json.loads((C.DATA / "cash.json").read_text())["starting_capital"])
    res = lab.run(strategy(), real.index[0], None, capital=cap)
    rules = res["nav"]["nav"]
    a, end = rules.index[0], min(rules.index[-1], real.index[-1])
    ret = lambda s: float(s.loc[:end].iloc[-1] / s.loc[:a].iloc[-1] - 1)
    r_ret, f_ret = ret(rules), ret(real)
    line = (
        f"Shadow book since {a:%Y-%m-%d} (to {end:%Y-%m-%d}): fund {f_ret:+.2%} vs plain rules {r_ret:+.2%}, "
        f"meetings add {f_ret - r_ret:+.2%}. Judge quarterly."
    )
    return {
        "start": f"{a:%Y-%m-%d}",
        "end": f"{end:%Y-%m-%d}",
        "rules": r_ret,
        "fund": f_ret,
        "edge": f_ret - r_ret,
        "rules_trades": len(res["trades"]),
        "line": line,
    }


def main() -> int:
    print(compare()["line"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
