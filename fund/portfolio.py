"""Paper portfolio book. PAPER MONEY ONLY: nothing here talks to a broker.

The scripts are the only writers of portfolio.csv, trades.csv, cash.json,
pending_orders.csv and nav.csv.

CLI:
  python -m fund.portfolio init                       create empty books (starting cash from town.toml)
  python -m fund.portfolio status                     positions, cash, rule checks
  python -m fund.portfolio size TICKER                size + stop for a new buy, by the rules
  python -m fund.portfolio queue BUY TICKER SHARES --stop X --reason "..."
  python -m fund.portfolio queue SELL TICKER SHARES --reason "..."
  python -m fund.portfolio fill-pending               fill queued orders at the next open
  python -m fund.portfolio mark                       mark to market, dividends, splits, nav.csv
  python -m fund.portfolio sleeve                     queue SPY-sleeve rebalance (run after the meeting's orders)
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date

import pandas as pd

from . import config as C
from . import data as D
from . import rules as R

F_POS = C.DATA / "portfolio.csv"
F_TRADES = C.DATA / "trades.csv"
F_CASH = C.DATA / "cash.json"
F_PENDING = C.DATA / "pending_orders.csv"
F_NAV = C.DATA / "nav.csv"
F_WATCH = C.DATA / "watchlist.csv"
F_SCORE = C.DATA / "scorecard.csv"
F_ACTIONS = C.DATA / "corporate_actions.csv"  # splits and dividends booked by mark() and fill_pending()

COLS = {
    F_POS: [
        "ticker",
        "shares",
        "entry_date",
        "entry_price",
        "stop",
        "highest_close",
        "last_close",
        "last_date",
        "reason",
    ],
    F_TRADES: ["date", "ticker", "side", "shares", "price", "slippage_bps", "value", "cash_after", "reason"],
    F_PENDING: ["created", "ticker", "side", "shares", "stop", "reason"],
    F_NAV: ["date", "cash", "positions_value", "nav", "spy_close", "spy_nav", "n_positions"],
    F_WATCH: ["ticker", "added", "thesis", "catalyst", "wrong_if", "verdict", "updated"],
    F_SCORE: ["date", "role", "ticker", "call", "detail", "outcome", "scored_on"],
    F_ACTIONS: ["date", "ticker", "kind", "value"],  # value: the split ratio, or the dividend in dollars
}


# ---------------------------------------------------------------- io
def read(path) -> pd.DataFrame:
    if path.exists() and path.stat().st_size > 0:
        return pd.read_csv(path)
    return pd.DataFrame(columns=COLS[path])


def write(df: pd.DataFrame, path) -> None:
    df[COLS[path]].to_csv(path, index=False)


def nav() -> pd.DataFrame:
    return read(F_NAV).assign(date=lambda d: pd.to_datetime(d.date))


def cash_state() -> dict:
    if not F_CASH.exists():  # a new town: start.books() makes empty books
        from .start import books

        books()
    return json.loads(F_CASH.read_text())


def save_cash(state: dict) -> None:
    F_CASH.write_text(json.dumps(state, indent=2))


def init() -> None:
    if F_CASH.exists():
        print("Books already exist; refusing to overwrite.")
        return
    from .start import books

    books()
    print(f"Initialized paper books with ${C.STARTING_CAPITAL:,.2f} cash.")


# ---------------------------------------------------------------- valuation
def equity(pos: pd.DataFrame, cash: float) -> float:
    if pos.empty:
        return cash
    return cash + float((pos.shares * pos.last_close).sum())


def stocks(pos: pd.DataFrame) -> pd.DataFrame:
    """Stock holdings only (excludes the SPY sleeve)."""
    return pos[pos.ticker != C.SLEEVE]


def sleeve_value(pos: pd.DataFrame) -> float:
    s = pos[pos.ticker == C.SLEEVE]
    return float((s.shares * s.last_close).sum()) if not s.empty else 0.0


def latest_nav() -> float:
    return equity(read(F_POS), cash_state()["cash"])


def new_positions_this_week(today: date | None = None) -> int:
    today = today or D.next_session()  # the week an order queued now would fill in
    wk = today.isocalendar()[:2]
    n = 0
    for df, col in [(read(F_TRADES), "date"), (read(F_PENDING), "created")]:
        if df.empty:
            continue
        b = df[(df.side == "BUY") & (df.ticker != C.SLEEVE)]  # the SPY sleeve doesn't count
        n += sum(pd.Timestamp(d).date().isocalendar()[:2] == wk for d in b[col])
    return n


def _actions(pos, st, i, df, acts: list, upto=None) -> float:
    """Apply the splits and dividends of holding i after its last_date (up to `upto`) and add them to `acts`, the rows for
    corporate_actions.csv: the trade log only replays to the books with them. Returns the split ratio applied."""
    p, total = pos.loc[i], 1.0
    since = df[df.index > pd.Timestamp(p.last_date)] if pd.notna(p.last_date) else df.iloc[0:0]
    if upto is not None:
        since = since[since.index <= upto]
    for d, r in since.iterrows():
        ratio, dv = r["Stock Splits"], r["Dividends"]
        if ratio and ratio > 0:
            total *= ratio
            pos.loc[i, "shares"] = pos.loc[i, "shares"] * ratio
            for col in ("entry_price", "stop", "highest_close", "last_close"):
                pos.loc[i, col] = pos.loc[i, col] / ratio
            acts.append({"date": d.date().isoformat(), "ticker": p.ticker, "kind": "SPLIT", "value": ratio})
            print(f"SPLIT {p.ticker} {ratio}:1 on {d.date()}")
        if dv and dv > 0:  # cash credited on the ex-date
            amt = round(float(dv) * float(pos.loc[i, "shares"]), 4)
            st["cash"] += amt
            acts.append({"date": d.date().isoformat(), "ticker": p.ticker, "kind": "DIVIDEND", "value": amt})
            print(f"DIVIDEND {p.ticker} ${dv:.4f}/sh on {d.date()}: +${amt:,.2f}")
    if len(since):
        pos.loc[i, "last_date"] = since.index[-1].date().isoformat()
    return total


def _save_actions(acts: list) -> None:
    if acts:
        write(pd.concat([read(F_ACTIONS), pd.DataFrame(acts)], ignore_index=True), F_ACTIONS)


def split_ratio(acts: pd.DataFrame, ticker: str, after: str, upto: str = "9999") -> float:
    """What one share bought on `after` became by `upto` (ISO dates)."""
    s = acts[(acts.kind == "SPLIT") & (acts.ticker == ticker) & (acts.date > after) & (acts.date <= upto)]
    return float(s.value.prod()) if len(s) else 1.0


def mark(quiet: bool = False) -> pd.DataFrame:
    """Refresh prices for holdings + SPY; apply splits/dividends; append nav row."""
    st = cash_state()
    pos = read(F_POS)
    tickers = sorted(set(pos.ticker) | {C.BENCHMARK})
    dfs = D.get(tickers, refresh=True)
    fresh = D.freshness(dfs, tickers)
    problems = fresh[fresh.status.isin(["MISSING", "STALE"])]
    acts = []
    for i, p in pos.iterrows():
        df = dfs.get(p.ticker)
        if df is None:
            continue
        _actions(pos, st, i, df, acts)
        pos.loc[i, "last_close"] = float(df["Close"].iloc[-1])
        pos.loc[i, "last_date"] = df.index[-1].date().isoformat()
        if pd.Timestamp(p.entry_date) <= df.index[-1]:
            hc = df.loc[df.index >= pd.Timestamp(p.entry_date), "Close"].max()
            pos.loc[i, "highest_close"] = max(float(p.highest_close or 0), float(hc))
    _save_actions(acts)
    save_cash(st)
    write(pos, F_POS)

    spy = dfs.get(C.BENCHMARK)
    if spy is not None:
        nav = read(F_NAV)
        d = spy.index[-1].date().isoformat()
        incep = pd.Timestamp(st["inception"])
        base = spy.loc[spy.index <= incep, "Adj Close"]
        base = base.iloc[-1] if not base.empty else spy["Adj Close"].iloc[0]
        row = {
            "date": d,
            "cash": round(st["cash"], 2),
            "positions_value": round(float((pos.shares * pos.last_close).sum()) if not pos.empty else 0.0, 2),
            "nav": round(equity(pos, st["cash"]), 2),
            "spy_close": round(float(spy["Close"].iloc[-1]), 2),
            "spy_nav": round(st["starting_capital"] * float(spy["Adj Close"].iloc[-1]) / float(base), 2),
            "n_positions": len(pos),
        }
        nav = pd.concat([nav[nav.date != d], pd.DataFrame([row])], ignore_index=True)
        write(nav, F_NAV)
        if not quiet:
            print(f"NAV {d}: ${row['nav']:,.2f}  (SPY-equivalent ${row['spy_nav']:,.2f})")
    if not problems.empty:
        print(f"WARNING: missing/stale data: {', '.join(problems.ticker)}")
    return pos


# ---------------------------------------------------------------- orders
def size(ticker: str) -> dict:
    t = D.yahoo_symbol(ticker)
    df = D.get([t], refresh=True).get(t)
    if df is None or len(df) < C.SMA_SLOW:
        return {"ticker": t, "error": "insufficient data: cannot size"}
    pos, st = read(F_POS), cash_state()
    eq = equity(pos, st["cash"])
    px = float(df["Close"].iloc[-1])
    atr = float(R.atr(df).iloc[-1])
    est_fill = R.buy_fill(px)
    stop = R.initial_stop(est_fill, atr)
    funding = st["cash"] + sleeve_value(pos)  # the SPY sleeve is sold to fund stock buys
    sh = R.position_size(eq, funding, est_fill, stop)
    stk, pend = stocks(pos), read(F_PENDING)
    sold = {
        o.ticker for o in pend.itertuples() if o.side == "SELL" and o.shares >= pos[pos.ticker == o.ticker].shares.sum()
    }
    after = (set(stk.ticker) - sold) | (set(pend[pend.side == "BUY"].ticker) - {C.SLEEVE}) | {t}
    checks = {
        "uptrend": bool(R.uptrend(D.adjusted(df)["Close"]).iloc[-1]),
        f"holdings_after<={C.MAX_HOLDINGS}": len(after) <= C.MAX_HOLDINGS,
        f"new_this_week<{C.MAX_NEW_PER_WEEK}": new_positions_this_week() < C.MAX_NEW_PER_WEEK,
        "shares>0": sh > 0,
    }
    cost = sh * est_fill
    return {
        "ticker": t,
        "last_close": round(px, 2),
        "data_date": df.index[-1].date().isoformat(),
        "atr14": round(atr, 2),
        "est_fill": round(est_fill, 2),
        "stop": round(stop, 2),
        "stop_pct": round(stop / est_fill - 1, 4),
        "shares": sh,
        "est_cost": round(cost, 2),
        "pct_equity": round(cost / eq, 4) if eq else None,
        "risk_dollars": round(sh * (est_fill - stop), 2),
        "cash_plus_sleeve_after_pct": round((funding - cost) / eq, 4) if eq else None,
        "equity": round(eq, 2),
        "checks": checks,
        "all_pass": all(checks.values()),
        "note": "Estimate from last close; actual fill is next open + 10 bps.",
    }


def broken_rules(t: str, shares: float, stop: float) -> list[str]:
    """RULES.md sections 2 and 3 for a stock buy. The size cap and the cash floor are applied again at the fill."""
    z = size(t)
    if "error" in z:
        return [z["error"]]
    why = [f"{k} is not met" for k, ok in z["checks"].items() if not ok]
    if D.UNIVERSE_FILE.exists() and t not in set(pd.read_csv(D.UNIVERSE_FILE).symbol.map(D.yahoo_symbol)):
        why.append("not in the S&P 500 list")
    if stop >= z["est_fill"]:
        why.append(f"the stop {stop:g} is not below the price {z['est_fill']:g}")
    risk = shares * (z["est_fill"] - stop) / z["equity"]
    if risk > C.RISK_PER_TRADE * 1.01:  # 1% room for rounding
        why.append(f"risks {risk:.1%} of the fund, limit {C.RISK_PER_TRADE:.0%}")
    return why


def queue(side: str, ticker: str, shares: float, stop: float | None, reason: str) -> None:
    side = side.upper()
    t = D.yahoo_symbol(ticker)
    if side not in ("BUY", "SELL"):
        raise SystemExit("side must be BUY or SELL")
    if not t or not 0 < shares < float("inf"):
        raise SystemExit("NOT QUEUED: give a ticker and a number of shares above 0.")
    if side == "SELL" and t not in set(read(F_POS).ticker):
        raise SystemExit(f"NOT QUEUED: SELL {t}: the fund doesn't hold it.")
    if side == "BUY" and t != C.SLEEVE and (stop is None or stop <= 0):
        raise SystemExit("BUY requires --stop (RULES.md: every position has a stop).")
    if side == "BUY" and t != C.SLEEVE and (why := broken_rules(t, shares, stop)):
        raise SystemExit(f"NOT QUEUED: BUY {t} breaks RULES.md: {'; '.join(why)}.")
    pend = read(F_PENDING)
    row = {
        "created": D.next_session().isoformat(),  # the first US session that can fill it
        "ticker": t,
        "side": side,
        "shares": shares,
        "stop": stop,
        "reason": reason,
    }
    write(pd.concat([pend, pd.DataFrame([row])], ignore_index=True), F_PENDING)
    print(f"QUEUED {side} {shares} {t}" + (f" stop {stop}" if stop else "") + " for next open.")


def _book(trades, st, d, t, side, sh, px, reason):
    val = sh * px
    st["cash"] += -val if side == "BUY" else val
    trades.append(
        {
            "date": d,
            "ticker": t,
            "side": side,
            "shares": sh,
            "price": round(px, 4),
            "slippage_bps": C.SLIPPAGE_BPS,
            "value": round(val, 2),
            "cash_after": round(st["cash"], 2),
            "reason": reason,
        }
    )


def _clamp(d, ticker, ordered, filled, why) -> None:
    """Log a buy the fill cut or cancelled (data/clamps.csv), so the brief shows silent size cuts."""
    f = C.DATA / "clamps.csv"
    row = pd.DataFrame([{"date": d, "ticker": ticker, "ordered": ordered, "filled": filled, "why": why}])
    row.to_csv(f, mode="a", header=not f.exists(), index=False)


def fill_pending() -> None:
    pend = read(F_PENDING)
    if pend.empty:
        print("No pending orders.")
        return
    pos, st = read(F_POS), cash_state()
    dfs = D.get(list(pend.ticker), refresh=True)
    trades, keep, acts = [], [], []
    eq = equity(pos, st["cash"])
    # sells first (they free cash)
    pend = pend.assign(_o=pend.side.map({"SELL": 0, "BUY": 1})).sort_values("_o")
    for _, o in pend.iterrows():
        df = dfs.get(o.ticker)
        # created is a US session date (see queue); on a market holiday the next bar after it fills the order
        nxt = None if df is None else df[df.index >= pd.Timestamp(o.created)]
        if nxt is None or nxt.empty:
            keep.append(o)
            print(f"WAITING {o.side} {o.ticker}: no finished US session since {o.created} yet.")
            continue
        d, op = nxt.index[0].date().isoformat(), float(nxt["Open"].iloc[0])
        if pd.isna(op):
            keep.append(o)
            print(f"WAITING {o.ticker}: open price missing for {d}.")
            continue
        ratio = 1.0  # a split or dividend between the last mark and this fill comes first
        for i in pos.index[pos.ticker == o.ticker]:
            ratio = _actions(pos, st, i, df, acts, nxt.index[0])
        if o.side == "SELL":
            held = pos[pos.ticker == o.ticker]
            if held.empty:
                print(f"SKIP SELL {o.ticker}: not held.")
                continue
            sh = min(float(o.shares) * ratio, float(held.shares.iloc[0]))
            _book(trades, st, d, o.ticker, "SELL", sh, R.sell_fill(op), o.reason)
            left = float(held.shares.iloc[0]) - sh
            if left <= 0:
                pos = pos[pos.ticker != o.ticker]
            else:
                pos.loc[pos.ticker == o.ticker, "shares"] = left
            print(f"FILLED SELL {sh} {o.ticker} @ {R.sell_fill(op):.2f} on {d}")
        else:
            px = R.buy_fill(op)
            stop_v = 0.0 if o.ticker == C.SLEEVE or pd.isna(o.stop) else float(o.stop)
            if px <= stop_v:
                print(f"CANCELLED BUY {o.ticker}: opened {op:.2f}, at/below stop {o.stop}.")
                _clamp(d, o.ticker, o.shares, 0, f"opened {op:.2f} at/below stop")
                continue
            spendable = st["cash"] - C.MIN_CASH_PCT * eq
            # the 20% cap is per stock; the sleeve is bounded by the cash floor only, as in fund.backtest
            cap = float("inf") if o.ticker == C.SLEEVE else C.MAX_POSITION_PCT * eq
            sh = int(min(float(o.shares), spendable // px, cap // px))
            if sh <= 0:
                print(f"CANCELLED BUY {o.ticker}: cash floor / 20% cap leaves 0 shares at {px:.2f}.")
                _clamp(d, o.ticker, o.shares, 0, "cash floor / 20% cap")
                continue
            if sh < float(o.shares):
                print(f"REDUCED BUY {o.ticker} {o.shares} -> {sh} (gap up / cash floor).")
                _clamp(d, o.ticker, o.shares, sh, "gap up / cash floor / 20% cap")
            _book(trades, st, d, o.ticker, "BUY", sh, px, o.reason)
            if o.ticker in set(pos.ticker):
                i = pos.index[pos.ticker == o.ticker][0]
                old_sh = float(pos.loc[i, "shares"])
                pos.loc[i, "entry_price"] = (pos.loc[i, "entry_price"] * old_sh + px * sh) / (old_sh + sh)
                pos.loc[i, "shares"] = old_sh + sh
            else:
                pos = pd.concat(
                    [
                        pos,
                        pd.DataFrame(
                            [
                                {
                                    "ticker": o.ticker,
                                    "shares": sh,
                                    "entry_date": d,
                                    "entry_price": round(px, 4),
                                    "stop": stop_v,
                                    "highest_close": op,
                                    "last_close": op,
                                    "last_date": d,
                                    "reason": o.reason,
                                }
                            ]
                        ),
                    ],
                    ignore_index=True,
                )
            print(f"FILLED BUY {sh} {o.ticker} @ {px:.2f} on {d}" + (f", stop {stop_v}" if stop_v else " (sleeve)"))
    _save_actions(acts)
    if trades:
        write(pd.concat([read(F_TRADES), pd.DataFrame(trades)], ignore_index=True), F_TRADES)
    write(pos, F_POS)
    save_cash(st)
    write(pd.DataFrame(keep, columns=COLS[F_PENDING]) if keep else pd.DataFrame(columns=COLS[F_PENDING]), F_PENDING)


# ---------------------------------------------------------------- status
def status() -> None:
    pos, st = read(F_POS), cash_state()
    eq = equity(pos, st["cash"])
    print(f"PAPER FUND as of {C.now():%Y-%m-%d %H:%M}  (inception {st['inception']})")
    print(
        f"Equity ${eq:,.2f} | Cash ${st['cash']:,.2f} ({st['cash'] / eq:.1%}) | SPY sleeve ${sleeve_value(pos):,.2f} "
        f"({sleeve_value(pos) / eq:.1%}) | Stock positions {len(stocks(pos))}/{C.MAX_HOLDINGS}"
    )
    if not pos.empty:
        p = pos.copy()
        p["value"] = p.shares * p.last_close
        p["weight"] = (p.value / eq).map("{:.1%}".format)
        p["pnl_pct"] = (p.last_close / p.entry_price - 1).map("{:+.1%}".format)
        p["to_stop"] = (p.stop / p.last_close - 1).map("{:+.1%}".format)
        print(
            p[
                ["ticker", "shares", "entry_price", "last_close", "stop", "to_stop", "pnl_pct", "weight", "last_date"]
            ].to_string(index=False)
        )
    pend = read(F_PENDING)
    if not pend.empty:
        print("\nPending orders:\n" + pend.to_string(index=False))
    print(
        f"\nRule checks: cash>=10%: {st['cash'] / eq >= C.MIN_CASH_PCT} | "
        f"holdings<=8: {len(stocks(pos)) <= C.MAX_HOLDINGS} | new this week: {new_positions_this_week()}/{C.MAX_NEW_PER_WEEK}"
    )
    if not pos.empty:
        stk = stocks(pos)
        big = stk[(stk.shares * stk.last_close) / eq > C.TRIM_POSITION_PCT]
        if not big.empty:
            print(f"TRIM NEEDED (>25%): {', '.join(big.ticker)}")


def sleeve() -> None:
    """Queue the SPY-sleeve trade so that cash + stocks (after pending orders) + sleeve
    puts ~90% of equity to work (with SLEEVE_TREND_GATE: only while SPY > its 200-day SMA, else sells the sleeve)."""
    pos, st = read(F_POS), cash_state()
    spy = D.get([C.SLEEVE], refresh=True).get(C.SLEEVE)
    if spy is None or len(spy) < C.SMA_SLOW:
        print("SPY data missing: sleeve unchanged.")
        return
    close = float(spy["Close"].iloc[-1])
    sma200 = float(
        D.adjusted(spy)["Close"].rolling(C.SMA_SLOW).mean().iloc[-1] * spy["Close"].iloc[-1] / spy["Adj Close"].iloc[-1]
    )
    gate = close > sma200 or not C.SLEEVE_TREND_GATE
    pend = read(F_PENDING)
    pend = pend[pend.ticker != C.SLEEVE]  # recompute any earlier sleeve order
    eq = equity(pos, st["cash"])
    stk = stocks(pos)
    stock_val = float((stk.shares * stk.last_close).sum()) if not stk.empty else 0.0
    last = {r.ticker: r.last_close for r in pos.itertuples()}
    for o in pend.itertuples():
        px = last.get(o.ticker)
        if px is None:
            df = D.get([o.ticker]).get(o.ticker)
            px = float(df["Close"].iloc[-1]) if df is not None else 0.0
        stock_val += (1 if o.side == "BUY" else -1) * float(o.shares) * float(px)
    target = max(0.0, (1 - C.MIN_CASH_PCT) * eq - stock_val) if gate else 0.0
    held = float(pos.loc[pos.ticker == C.SLEEVE, "shares"].sum())
    delta_sh = target / close - held
    print(
        f"SPY close {close:.2f}: sleeve {'ON' if gate else 'OFF'}"
        + (f" (200-day average {sma200:.2f}). " if C.SLEEVE_TREND_GATE else " (always on). ")
        + f"Target ${target:,.2f}, held {held:.0f} sh (${held * close:,.2f})."
    )
    write(pend, F_PENDING)
    import math

    # a queued stock BUY that would breach the cash floor is always funded from the sleeve, band or not
    funds_buy = delta_sh < 0 and (pend.side == "BUY").any()
    if abs(delta_sh * close) <= C.SLEEVE_BAND * eq and not (target == 0 and held > 0) and not funds_buy:
        print("Within 5% band: no sleeve trade.")
        return
    if delta_sh > 0:
        n = math.floor(delta_sh)
        if n > 0:
            queue("BUY", C.SLEEVE, n, None, f"sleeve to target ${target:,.0f}")
    else:
        n = min(held, math.ceil(-delta_sh))
        if n > 0:
            queue(
                "SELL", C.SLEEVE, n, None, "sleeve off (SPY < 200d)" if not gate else f"sleeve to target ${target:,.0f}"
            )


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="fund.portfolio")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("status")
    sub.add_parser("fill-pending")
    sub.add_parser("mark")
    sub.add_parser("sleeve")
    s = sub.add_parser("size")
    s.add_argument("ticker")
    q = sub.add_parser("queue")
    q.add_argument("side")
    q.add_argument("ticker")
    q.add_argument("shares", type=float)
    q.add_argument("--stop", type=float)
    q.add_argument("--reason", required=True)
    a = ap.parse_args(argv)
    if a.cmd != "init":
        cash_state()  # makes the empty books of a new town
    if a.cmd == "init":
        init()
    elif a.cmd == "status":
        status()
    elif a.cmd == "size":
        print(json.dumps(size(a.ticker), indent=2))
    elif a.cmd == "queue":
        queue(a.side, a.ticker, a.shares, a.stop, a.reason)
    elif a.cmd == "fill-pending":
        fill_pending()
    elif a.cmd == "mark":
        mark()
    elif a.cmd == "sleeve":
        sleeve()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
