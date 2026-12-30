"""Role scorecard: every call each role makes, and how it turned out vs SPY.

Calls are scored on the 20 trading days after the call date's close (before that: mark-to-market, pending):
  research-analyst  PITCH          right if the stock beats SPY since the call
  quant-analyst     PASS/FLAG/FAIL right if PASS/FLAG beat SPY, or FAIL lagged SPY
  devils-advocate   BEAR:high/medium/low (conviction against). Right if high/medium lagged SPY, or low beat it
  risk-manager      APPROVE/VETO   right if APPROVE beat SPY, or VETO lagged SPY (vetoed trades tracked on paper)
  cio               BUY/PASS/SELL  right if BUY beat SPY, PASS lagged, or SELL lagged SPY after the sale
A call is only scored once it is at least 20 trading days old; younger calls show 'pending'.

CLI:
  python -m fund.scorecard record ROLE TICKER CALL "detail"
  python -m fund.scorecard report
"""

from __future__ import annotations

import sys

import pandas as pd

from . import config as C
from . import data as D
from .portfolio import F_SCORE, read, write

MIN_DAYS = 20


def record(role: str, ticker: str, call: str, detail: str) -> None:
    sc = read(F_SCORE)
    row = {
        "date": D.last_session().isoformat(),  # the last close the caller could know
        "role": role,
        "ticker": D.yahoo_symbol(ticker),
        "call": call.upper(),
        "detail": detail,
        "outcome": "pending",
        "scored_on": "",
    }
    write(pd.concat([sc, pd.DataFrame([row])], ignore_index=True), F_SCORE)
    print(f"Recorded {role}: {call.upper()} {ticker}")


def _bullish(role: str, call: str) -> bool | None:
    c = call.upper()
    if role == "devils-advocate":
        return {"BEAR:LOW": True, "BEAR:MEDIUM": False, "BEAR:HIGH": False}.get(c)
    if role == "cio" and c == "PASS":  # the CIO's PASS means "no trade"; the Quant's means "the numbers hold up"
        return False
    return {
        "PITCH": True,
        "PASS": True,
        "FLAG": True,
        "APPROVE": True,
        "BUY": True,
        "FAIL": False,
        "VETO": False,
        "SELL": False,
        "NO-TRADE": False,
    }.get(c)


def score() -> pd.DataFrame:
    sc = read(F_SCORE)
    if sc.empty:
        return sc
    tick = sorted(set(sc.ticker) | {C.BENCHMARK})
    dfs = D.get(tick)
    spy = dfs.get(C.BENCHMARK)
    rel, outs = [], []
    for r in sc.itertuples():
        df = dfs.get(r.ticker)
        if df is None or spy is None:
            rel.append(None)
            outs.append("no data")
            continue
        a = df["Adj Close"]
        b = spy["Adj Close"]
        a0, b0 = a[a.index <= pd.Timestamp(r.date)], b[b.index <= pd.Timestamp(r.date)]
        if a0.empty or b0.empty:
            rel.append(None)
            outs.append("no data")
            continue
        after = a.index[a.index > pd.Timestamp(r.date)]
        age = len(after)
        end = (
            after[MIN_DAYS - 1] if age >= MIN_DAYS else a.index[-1]
        )  # fixed 20-day horizon once old enough, so a grade never flips
        x = (a.loc[end] / a0.iloc[-1] - 1) - (b[b.index <= end].iloc[-1] / b0.iloc[-1] - 1)
        rel.append(x)
        bull = _bullish(r.role, r.call)
        if age < MIN_DAYS or bull is None:
            outs.append("pending")
        else:
            outs.append("right" if (x > 0) == bull else "wrong")
    sc["vs_spy"] = rel
    sc["outcome"] = outs
    sc["scored_on"] = C.today().isoformat()
    write(sc, F_SCORE)
    return sc


def report() -> None:
    sc = score()
    if sc.empty:
        print("No calls recorded yet.")
        return
    g = sc.groupby("role").agg(
        calls=("call", "size"),
        scored=("outcome", lambda s: s.isin(["right", "wrong"]).sum()),
        right=("outcome", lambda s: (s == "right").sum()),
    )
    g["hit_rate"] = (g.right / g.scored).where(g.scored > 0)
    print(g.to_string())
    print(f"\nCalls younger than {MIN_DAYS} trading days are 'pending'. Small samples mean little.")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    if argv[0] == "record" and len(argv) >= 5:
        record(argv[1], argv[2], argv[3], " ".join(argv[4:]))
    elif argv[0] == "report":
        report()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
