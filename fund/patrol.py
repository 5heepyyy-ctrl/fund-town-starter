"""The Risk Manager's patrol: a full rules check of the paper books.

Run every daily run (after `fund.stops`). Read-only: it never trades. It writes
data/patrol.json so the CIO, the memo and Fund Town (the Bastion's guard) can see it.

Checks (each ok / warn / alert, with the numbers that produced the verdict):
  stops       every stock has a stop; distance from close to stop (alert < 5%, warn < 10%)
  sizes       each stock <= 20% of equity at cost (alert if > 25% at market: trim due)
  cash        cash >= 10% of equity
  holdings    stock holdings <= 8; new positions this week <= 3
  orders      every pending BUY has a stop above 0 and below the last close
  data        every holding, pending ticker and SPY has a fresh close
  sleeve      SPY sleeve state matches the 200-day switch
  ledger      trades.csv and corporate_actions.csv replay to the same shares and cash as portfolio.csv / cash.json

CLI: python -m fund.patrol
"""

from __future__ import annotations

import json
import sys

import pandas as pd

from . import config as C
from . import data as D
from . import portfolio as P

F_PATROL = C.DATA / "patrol.json"


def ledger_gaps(trades, pos, cash: float, start: float, acts=None) -> list[str]:
    """Where the trade log and the books disagree (a fill interrupted between its file writes, or booked twice).
    acts: the splits and dividends (corporate_actions.csv), which change the books without a trade."""
    acts = P.read(P.F_ACTIONS) if acts is None else acts
    sign = trades.side.map({"BUY": 1, "SELL": -1})
    now = [r.shares * P.split_ratio(acts, r.ticker, r.date) for r in trades.itertuples()]  # in today's shares
    net = (pd.Series(now, index=trades.index, dtype=float) * sign).groupby(trades.ticker).sum()
    held = pos.groupby("ticker").shares.sum() if not pos.empty else net.iloc[:0]
    gaps = [
        f"{t}: trades say {net.get(t, 0):g} sh, books say {held.get(t, 0):g}"
        for t in sorted(set(net.index) | set(held.index))
        if abs(net.get(t, 0) - held.get(t, 0)) > 1e-4
    ]
    replay = start - (trades.value * sign).sum() + acts[acts.kind == "DIVIDEND"].value.sum()
    if abs(replay - cash) > 1.0:  # trade values are rounded to cents; $1 covers hundreds of fills
        gaps.append(f"cash: trades and dividends replay to ${replay:,.2f}, cash.json says ${cash:,.2f}")
    return gaps


def run() -> dict:
    pos, st = P.read(P.F_POS), P.cash_state()
    pend = P.read(P.F_PENDING)
    eq = P.equity(pos, st["cash"])
    stk = P.stocks(pos)
    checks = []

    def add(name, status, detail):
        checks.append({"check": name, "status": status, "detail": detail})

    # stops
    if stk.empty:
        add("stops", "ok", "No stock positions to guard.")
    for r in stk.itertuples():
        if not (r.stop and r.stop > 0):
            add("stops", "alert", f"{r.ticker} has NO stop.")
            continue
        d = r.stop / r.last_close - 1
        status = "alert" if d > -0.05 else "warn" if d > -0.10 else "ok"
        add("stops", status, f"{r.ticker}: close {r.last_close:.2f}, stop {r.stop:.2f} ({d:+.1%}).")
    # sizes
    for r in stk.itertuples():
        w_mkt, w_cost = r.shares * r.last_close / eq, r.shares * r.entry_price / eq
        status = "alert" if w_mkt > C.TRIM_POSITION_PCT else "warn" if w_cost > C.MAX_POSITION_PCT else "ok"
        add("sizes", status, f"{r.ticker}: {w_mkt:.1%} of equity at market ({w_cost:.1%} at cost).")
    # cash
    cp = st["cash"] / eq if eq else 0
    add("cash", "ok" if cp >= C.MIN_CASH_PCT else "alert", f"Cash ${st['cash']:,.2f} = {cp:.1%} of equity (floor 10%).")
    # holdings + weekly new
    nw = P.new_positions_this_week()
    add(
        "holdings",
        "ok" if len(stk) <= C.MAX_HOLDINGS else "alert",
        f"{len(stk)} stock holdings (max {C.MAX_HOLDINGS}).",
    )
    add(
        "holdings",
        "ok" if nw <= C.MAX_NEW_PER_WEEK else "alert",
        f"{nw} new positions this week (max {C.MAX_NEW_PER_WEEK}).",
    )
    # pending orders
    tick = sorted(set(pos.ticker) | set(pend.ticker) | {C.BENCHMARK})
    dfs = {t: D.load(t) for t in tick}
    if pend.empty:
        add("orders", "ok", "No pending orders.")
    for o in pend.itertuples():
        if o.side == "BUY" and o.ticker != C.SLEEVE:
            df = dfs.get(o.ticker)
            last = float(df["Close"].iloc[-1]) if df is not None else None
            if not (o.stop and o.stop > 0):
                add("orders", "alert", f"Pending BUY {o.ticker} has no stop.")
            elif last is not None and o.stop >= last:
                add("orders", "alert", f"Pending BUY {o.ticker}: stop {o.stop} is above the last close {last:.2f}.")
            else:
                add("orders", "ok", f"Pending BUY {int(o.shares)} {o.ticker}, stop {o.stop} (last close {last:.2f}).")
        else:
            add("orders", "ok", f"Pending {o.side} {int(o.shares)} {o.ticker}.")
    # data freshness
    fr = D.freshness({k: v for k, v in dfs.items() if v is not None}, tick)
    bad = fr[fr.status.isin(["MISSING", "STALE"])]
    add(
        "data",
        "alert" if len(bad) else "ok",
        f"Stale/missing: {', '.join(bad.ticker)}."
        if len(bad)
        else f"All {len(fr)} tickers fresh (last close {fr.last_date.max()}).",
    )
    # sleeve switch
    spy = dfs.get(C.BENCHMARK)
    if spy is not None and len(spy) >= C.SMA_SLOW:
        a = D.adjusted(spy)["Close"]
        on = bool(a.iloc[-1] > a.rolling(C.SMA_SLOW).mean().iloc[-1]) or not C.SLEEVE_TREND_GATE
        held = float(pos.loc[pos.ticker == C.SLEEVE, "shares"].sum()) if not pos.empty else 0.0
        queued = (not pend.empty) and (pend.ticker == C.SLEEVE).any()
        consistent = (on and (held > 0 or queued)) or (not on and held == 0)
        add(
            "sleeve",
            "ok" if consistent else "warn",
            f"{'Sleeve always on (no 200-day gate)' if not C.SLEEVE_TREND_GATE else 'SPY above its 200-day' if on else 'SPY below its 200-day'}: sleeve should be {'ON' if on else 'OFF'}; "
            f"held {held:.0f} sh{', order queued' if queued else ''}.",
        )
    else:
        add("sleeve", "alert", "SPY data missing: cannot check the sleeve switch.")
    # ledger
    tr = P.read(P.F_TRADES)
    gaps = ledger_gaps(tr, pos, st["cash"], st["starting_capital"])
    add(
        "ledger",
        "alert" if gaps else "ok",
        "; ".join(gaps) if gaps else f"{len(tr)} trades replay to the books (shares and cash).",
    )

    worst = (
        "alert"
        if any(c["status"] == "alert" for c in checks)
        else "warn"
        if any(c["status"] == "warn" for c in checks)
        else "ok"
    )
    doc = {
        "time": C.now().replace(tzinfo=None).isoformat(timespec="seconds"),
        "status": worst,
        "summary": {s: sum(c["status"] == s for c in checks) for s in ("ok", "warn", "alert")},
        "checks": checks,
    }
    F_PATROL.write_text(json.dumps(doc, indent=2))
    return doc


if __name__ == "__main__":
    d = run()
    print(f"PATROL {d['time']}: {d['status'].upper()}  ({d['summary']})")
    for c in d["checks"]:
        print(f"  [{c['status'].upper():5}] {c['check']:8} {c['detail']}")
    sys.exit(0)
