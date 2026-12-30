"""Risk X-ray of the current book, with skfolio's risk measures. Plain code, no AI.

For the Risk Manager and the brief: how much the book as it stands today could lose, and where that risk sits.
  CVaR 95%        average 1-day loss on the worst 5% of the last year's days, replaying today's weights (historical)
  risk share      each holding's share of the book's volatility (weight x covariance with the book / book vol)
  effective N     how many equal-sized independent bets the weights amount to (skfolio effective_number_assets)
Weights are of NAV, cash counts as a zero-risk holding.

  python -m fund.riskx
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd
from skfolio.measures import cvar, effective_number_assets

from . import data as D
from . import portfolio as P


def xray() -> dict:
    pos = P.read(P.F_POS)
    if pos.empty:
        return {"line": "Risk X-ray: no holdings (all cash)."}
    nav = P.latest_nav()
    w = pd.Series((pos.shares * pos.last_close).values / nav, index=pos.ticker)
    rets = (
        pd.DataFrame({t: D.adjusted(D.load(t))["Close"].pct_change(fill_method=None) for t in w.index})
        .dropna()
        .iloc[-252:]
    )
    book = rets @ w
    cov = rets.cov()
    share = w * (cov @ w) / float(w @ cov @ w)
    out = {
        "cvar95": float(cvar(book.to_numpy(), beta=0.95)),
        "vol": float(book.std() * np.sqrt(252)),
        "eff_n": float(effective_number_assets(w.to_numpy() / w.sum())),
        "share": share.round(3).to_dict(),
        "invested": float(w.sum()),
    }
    out["line"] = (
        f"Risk X-ray (skfolio): invested {out['invested']:.0%}; 1-day CVaR 95% {out['cvar95']:.2%} of NAV; "
        f"book vol {out['vol']:.1%}/yr; effective N {out['eff_n']:.1f}; risk share "
        + ", ".join(f"{t} {s:.0%}" for t, s in share.sort_values(ascending=False).items())
    )
    return out


def main() -> int:
    print(xray()["line"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
