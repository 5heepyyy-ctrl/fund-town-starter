"""Daily stop check on closes (run after the US close).

1. Marks the book to market (prices, dividends, splits).
2. Any position whose latest close is at or below its stop gets a mandatory
   SELL queued for the next open. The Risk Manager cannot block these.
3. Otherwise the trailing stop is raised (never lowered).
4. The SPY sleeve is skipped here; its 200-day switch runs in `portfolio sleeve`.
5. Positions above 25% of equity get a trim back to 20% queued.

CLI: python -m fund.stops
"""

from __future__ import annotations

import math
import sys

import pandas as pd

from . import config as C
from . import data as D
from . import portfolio as P
from . import rules as R


def run() -> int:
    pos = P.mark(quiet=True)
    if pos.empty:
        print("No positions: nothing to check.")
        return 0
    st = P.cash_state()
    eq = P.equity(pos, st["cash"])
    pend = P.read(P.F_PENDING)
    pending_sells = set(pend[pend.side == "SELL"].ticker) if not pend.empty else set()
    triggered = 0
    for i, p in pos.iterrows():
        if p.ticker == C.SLEEVE:
            continue  # sleeve's stop is the 200-day switch (python -m fund.portfolio sleeve)
        df = D.load(p.ticker)
        if df is None or pd.isna(p.last_close):
            print(f"{p.ticker}: NO DATA, cannot check stop. Flag to the CIO.")
            continue
        close, stop = float(p.last_close), float(p.stop)
        if close <= stop:
            triggered += 1
            print(f"STOP HIT {p.ticker}: close {close:.2f} <= stop {stop:.2f} on {p.last_date}.")
            if p.ticker not in pending_sells:
                P.queue("SELL", p.ticker, float(p.shares), None, f"stop hit: close {close:.2f} <= {stop:.2f}")
            continue
        atr = float(R.atr(df).iloc[-1])
        new = R.trail_stop(stop, float(p.highest_close), atr)
        if new > stop + 1e-9:
            pos.loc[i, "stop"] = round(new, 2)
            print(f"{p.ticker}: stop raised {stop:.2f} -> {new:.2f} (close {close:.2f}, {new / close - 1:+.1%})")
        else:
            print(f"{p.ticker}: OK close {close:.2f}, stop {stop:.2f} ({stop / close - 1:+.1%})")
        w = float(p.shares) * close / eq
        if w > C.TRIM_POSITION_PCT and p.ticker not in pending_sells:
            sell = math.ceil(float(p.shares) - C.MAX_POSITION_PCT * eq / close)
            P.queue("SELL", p.ticker, sell, None, f"trim: weight {w:.1%} > {C.TRIM_POSITION_PCT:.0%}")
    P.write(pos, P.F_POS)
    print(f"\n{triggered} stop(s) triggered.")
    return 0


if __name__ == "__main__":
    sys.exit(run())
