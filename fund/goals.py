"""Fund goals, computed only from data/ (never typed in by hand).

  G1 process:     20 meetings, zero rule breaks (data/incidents.md: one "- " line per break)
  G2 risk:        fund max drawdown smaller than SPY's since inception (needs >= 20 trading days)
  G3 performance: fund Sharpe >= SPY Sharpe since inception (needs >= 126 trading days, ~6 months)

CLI: python -m fund.goals    (writes data/goals.json and prints it)
"""

from __future__ import annotations

import json
import re
import sys

import numpy as np
import pandas as pd

from . import config as C

F_GOALS = C.DATA / "goals.json"
F_INCIDENTS = C.DATA / "incidents.md"


def _meetings() -> int:
    p = C.DATA / "decisions.md"
    return len(re.findall(r"^## .*Meeting #\d+", p.read_text(), flags=re.M)) if p.exists() else 0


def _incidents() -> int:
    if not F_INCIDENTS.exists():
        return 0
    return sum(1 for line in F_INCIDENTS.read_text().splitlines() if line.startswith("- "))


def _nav() -> pd.DataFrame:
    p = C.DATA / "nav.csv"
    if not p.exists() or p.stat().st_size == 0:
        return pd.DataFrame()
    return pd.read_csv(p, parse_dates=["date"]).sort_values("date")


def compute() -> dict:
    nav = _nav()
    n_days = len(nav)
    m, inc = _meetings(), _incidents()
    g1 = {
        "id": 1,
        "kind": "process",
        "title": "Run 20 meetings with zero rule breaks",
        "current": m,
        "target": 20,
        "unit": "meetings",
        "rule_breaks": inc,
        "progress": round(min(1.0, m / 20), 3),
        "status": "failed" if inc else ("done" if m >= 20 else "in progress"),
    }

    def mdd(s):
        return float((s / s.cummax() - 1).min())

    if n_days >= 20:
        f, b = mdd(nav.nav), mdd(nav.spy_nav)
        g2 = {
            "current_fund_dd": round(f, 4),
            "current_spy_dd": round(b, 4),
            "status": "on track" if f >= b else "behind",
            "progress": 1.0 if f >= b else 0.0,
        }
    else:
        g2 = {"status": f"needs 20 trading days (have {n_days})", "progress": round(n_days / 20, 3)}
    g2.update({"id": 2, "kind": "risk", "title": "Smaller max drawdown than SPY"})

    if n_days >= 126:
        rf, rb = nav.nav.pct_change().dropna(), nav.spy_nav.pct_change().dropna()
        sf = rf.mean() / rf.std() * np.sqrt(252) if rf.std() else float("nan")
        sb = rb.mean() / rb.std() * np.sqrt(252) if rb.std() else float("nan")
        g3 = {
            "fund_sharpe": round(float(sf), 2),
            "spy_sharpe": round(float(sb), 2),
            "status": "on track" if sf >= sb else "behind",
            "progress": 1.0 if sf >= sb else 0.0,
        }
    else:
        g3 = {"status": f"needs 126 trading days (have {n_days})", "progress": round(n_days / 126, 3)}
    g3.update({"id": 3, "kind": "performance", "title": "Match or beat SPY's Sharpe (6+ months)"})

    doc = {
        "updated": C.today().isoformat(),
        "trading_days": n_days,
        "current_goal": 1 if g1["status"] == "in progress" else (2 if n_days < 126 else 3),
        "goals": [g1, g2, g3],
    }
    F_GOALS.write_text(json.dumps(doc, indent=2))
    return doc


if __name__ == "__main__":
    print(json.dumps(compute(), indent=2))
    sys.exit(0)
