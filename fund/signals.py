"""Quant signals for tickers: trend, momentum, volatility, valuation.

CLI:
  python -m fund.signals TICKER [...]       table for these tickers (refreshes data)
  python -m fund.signals --screen [N]       rank the S&P 500 universe (cached data), top N
  python -m fund.signals --log-eps [N]      store Yahoo's forward EPS for the screen's top N (nightly, in mech)
"""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import yfinance as yf

from . import config as C
from . import data as D
from . import portfolio as P
from . import rules as R


def compute(df: pd.DataFrame) -> dict:
    """Signals from one ticker's raw dataframe (uses dividend-adjusted prices)."""
    a = D.adjusted(df)
    c = a["Close"]
    if len(c) < C.SMA_SLOW + 5:
        return {"error": f"only {len(c)} days of data"}
    s50, s200 = c.rolling(C.SMA_FAST).mean(), c.rolling(C.SMA_SLOW).mean()
    atr = R.atr(a)
    last = c.iloc[-1]
    r = c.pct_change()

    def mom(days, skip=0):
        if len(c) <= days:
            return np.nan
        return c.iloc[-1 - skip] / c.iloc[-1 - days] - 1

    return {
        "date": c.index[-1].date(),
        "close": round(float(df["Close"].iloc[-1]), 2),  # raw (tradable) price
        "vs_sma200": last / s200.iloc[-1] - 1,
        "vs_sma50": last / s50.iloc[-1] - 1,
        "sma50>200": bool(s50.iloc[-1] > s200.iloc[-1]),
        "uptrend": bool(R.uptrend(c).iloc[-1]),
        "mom_6m": mom(126),
        "mom_12_1": mom(252, 21),
        "atr_pct": atr.iloc[-1] / last,
        "vol_1y": r.iloc[-252:].std() * np.sqrt(252),
        "max_dd_1y": (c.iloc[-252:] / c.iloc[-252:].cummax() - 1).min(),
        "stop_if_bought": round(
            R.initial_stop(float(df["Close"].iloc[-1]), float(atr.iloc[-1] * df["Close"].iloc[-1] / last)), 2
        ),
    }


def valuation(t: str) -> dict:
    """Current valuation snapshot from Yahoo (no history available: say so)."""
    try:
        info = yf.Ticker(D.yahoo_symbol(t)).info
    except Exception as e:  # network / rate limit
        return {"valuation": f"unavailable ({type(e).__name__})"}

    def g(k):
        v = info.get(k)
        return round(v, 2) if isinstance(v, (int, float)) else None

    return {
        "mkt_cap_b": round(info["marketCap"] / 1e9, 1) if info.get("marketCap") else None,
        "pe_ttm": g("trailingPE"),
        # Yahoo's own forwardPE field can jump between days; price / forward EPS is traceable
        "pe_fwd": round(info["currentPrice"] / info["forwardEps"], 2)
        if g("currentPrice") and g("forwardEps") and info["forwardEps"] > 0
        else g("forwardPE"),
        "eps_fwd": g("forwardEps"),
        "ev_ebitda": g("enterpriseToEbitda"),
        "op_margin": g("operatingMargins"),
        "roe": g("returnOnEquity"),
        "debt_to_eq": g("debtToEquity"),
        "sector": info.get("sector"),
    }


def earnings_days(t: str) -> dict:
    """Calendar days since the last earnings print and until the next (Yahoo). Blank on any error."""
    try:
        ds = yf.Ticker(t).get_earnings_dates(limit=8).index.tz_localize(None).normalize()
    except Exception:
        return {}
    today = pd.Timestamp(D.us_today())
    past, fut = ds[ds <= today], ds[ds > today]
    return {
        "earn_ago": (today - past.max()).days if len(past) else None,
        "earn_next": (fut.min() - today).days if len(fut) else None,
    }


def table(tickers: list[str], with_valuation: bool = True) -> pd.DataFrame:
    dfs = D.get(tickers, refresh=True)
    rows = []
    for t in tickers:
        s = D.yahoo_symbol(t)
        df = dfs.get(s)
        row = {"ticker": s}
        if df is None or df.empty:
            row["error"] = "NO DATA"
        else:
            row.update(compute(df))
            if with_valuation:
                row.update(valuation(s))
                row.update(earnings_days(s))
        rows.append(row)
    out = pd.DataFrame(rows).set_index("ticker")
    if with_valuation and "eps_fwd" in out:
        out["eps_flag"] = _log_eps(out)
    return out


F_EPS = C.DATA / "eps_fwd.csv"


def eps_jump(hist: pd.DataFrame, t: str, eps_now, earn_ago, today: str, bar: float = 0.30) -> str | None:
    """Flag Yahoo's forward EPS sitting > bar away from the median of our readings since the last earnings print
    (30 days at most). The SEC second opinion can't see such a jump. A note, never a block.
    Median, not last reading: with nightly readings a glitch would become its own baseline the next night."""
    day = pd.Timestamp(today)
    start = day - pd.Timedelta(days=30 if earn_ago is None else min(30, earn_ago))
    h = hist[(hist.ticker == t) & (hist.date < today) & (hist.date >= start.date().isoformat())]
    if h.empty or not eps_now or not (h.eps_fwd.median() > 0):
        return None
    prev = float(h.eps_fwd.median())
    ch = eps_now / prev - 1
    if abs(ch) <= bar:
        return None
    return f"EPS JUMP: Yahoo fwd EPS {prev:g} (median since {h.date.min()}) -> {eps_now:g} ({ch:+.0%}), no print in between"


def _log_eps(tb: pd.DataFrame) -> list:
    """Store today's eps_fwd per name in data/eps_fwd.csv and return each name's jump flag (or None)."""
    today = C.today().isoformat()
    hist = (
        pd.read_csv(F_EPS, dtype={"date": str})
        if F_EPS.exists()
        else pd.DataFrame(columns=["date", "ticker", "eps_fwd"])
    )
    g = lambda r, k: r[k] if k in r and pd.notna(r[k]) else None
    flags = [eps_jump(hist, t, g(r, "eps_fwd"), g(r, "earn_ago"), today) for t, r in tb.iterrows()]
    new = pd.DataFrame(
        [{"date": today, "ticker": t, "eps_fwd": g(r, "eps_fwd")} for t, r in tb.iterrows() if g(r, "eps_fwd")]
    )
    if not new.empty:
        pd.concat([hist, new]).drop_duplicates(["date", "ticker"], keep="last").to_csv(F_EPS, index=False)
    return flags


def log_screen_eps(top: int = 25) -> str:
    """Store eps_fwd for the whole screen, so a name new to the top has a baseline for eps_jump."""
    names = list(screen(top).index)
    with ThreadPoolExecutor(5) as ex:
        eps = [v.get("eps_fwd") for v in ex.map(valuation, names)]
    _log_eps(pd.DataFrame({"eps_fwd": eps}, index=names))
    missing = [t for t, e in zip(names, eps) if not e]
    return f"forward EPS stored for {len(names) - len(missing)}/{len(names)} screen names" + (
        f"; none from Yahoo: {', '.join(missing)}" if missing else ""
    )


def screen(top: int = 25) -> pd.DataFrame:
    """Rank uptrending universe names by 12-1 month momentum (RULES.md section 2), cached data."""
    u = D.sp500_universe()
    rows, stale = [], 0
    for s in u.symbol:
        df = D.load(s)
        if df is None:
            continue
        if D.sessions_behind(df.index[-1].date()) > 1:  # same STALE line as fund.data.freshness
            stale += 1
            continue
        sig = compute(df)
        if "error" in sig or not sig["uptrend"]:
            continue
        sig["ticker"] = s
        sig["score"] = sig["mom_12_1"] / sig["vol_1y"] if sig["vol_1y"] else np.nan
        rows.append(sig)
    if not rows:
        out = pd.DataFrame()
        out.attrs["stale"] = stale
        return out
    # rank by 12-1 month momentum (score = mom/vol shown for reference only)
    out = pd.DataFrame(rows).set_index("ticker").sort_values("mom_12_1", ascending=False)
    out = out.join(u.set_index("symbol")[["name", "sector"]])
    # a name stopped out in the last 14 days goes first once its uptrend is back
    tr = P.read(P.F_TRADES).assign(date=lambda d: pd.to_datetime(d.date))
    tr = tr[
        (tr.side == "SELL")
        & tr.reason.astype(str).str.startswith("stop hit")
        & (tr.date >= pd.Timestamp(D.us_today()) - pd.Timedelta(days=14))
    ]
    out["reentry"] = out.index.isin(tr.ticker)
    out = pd.concat([out[out.reentry], out[~out.reentry]])
    out = out.head(top)
    out.attrs["stale"] = stale
    return out


def _fmt(df: pd.DataFrame) -> str:
    pct = ["vs_sma200", "vs_sma50", "mom_6m", "mom_12_1", "atr_pct", "vol_1y", "max_dd_1y", "op_margin", "roe"]
    d = df.copy()
    for col in pct:
        if col in d:
            d[col] = d[col].map(lambda v: f"{v:+.1%}" if isinstance(v, (int, float)) and pd.notna(v) else v)
    if "score" in d:
        d["score"] = d["score"].round(2)
    return d.to_string()


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    pd.set_option("display.width", 250)
    if argv[0] == "--screen":
        n = int(argv[1]) if len(argv) > 1 else 25
        df = screen(n)
        print(_fmt(df) if len(df) else "No uptrending names in the cached prices.")
        if df.attrs.get("stale"):
            print(
                f"\nSkipped {df.attrs['stale']} universe name(s) with stale prices (run `python -m fund.data universe-update`)."
            )
        print("\nNote: screen uses cached prices; run `python -m fund.data update` on picks before acting.")
        return 0
    if argv[0] == "--log-eps":
        print(log_screen_eps(int(argv[1]) if len(argv) > 1 else 25))
        return 0
    print(_fmt(table(argv)))
    print("\nValuation is a current Yahoo snapshot only; no valuation history is available from this source.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
