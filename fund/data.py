"""Price data from yfinance, cached as one CSV per ticker in data/prices/.

Stored columns: Open High Low Close Adj Close Volume Dividends Stock Splits
(raw prices: split-adjusted, NOT dividend-adjusted; Adj Close is total-return).

Never fills in missing data: missing or stale tickers are reported as such.

CLI:
  python -m fund.data update [TICKERS...]   refresh holdings+watchlist+SPY (or given tickers)
  python -m fund.data quote TICKER [...]    latest close and date from cache/refresh
  python -m fund.data universe              print the S&P 500 universe
  python -m fund.data universe-update       refresh every universe name (nightly in mech; feeds the screen)
"""

from __future__ import annotations

import io
import sys
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
import yfinance as yf

from . import config as C

FIELDS = ["Open", "High", "Low", "Close", "Adj Close", "Volume", "Dividends", "Stock Splits"]
UNIVERSE_FILE = C.DATA / "universe.csv"
NEW_YORK = ZoneInfo("America/New_York")
OPEN = time(9, 30)
SETTLED = time(16, 15)  # 15 minutes after the close, when the day's bar is final


# The town can be anywhere, so every "which US trading day?" question goes through these two functions.
# They skip weekends but not market holidays: callers take the first bar on or after the date (or the last one before it).
def next_session(now: datetime | None = None) -> date:
    """The US trading day whose open an order placed now will get."""
    ny = (now or datetime.now(NEW_YORK)).astimezone(NEW_YORK)
    d = ny.date() if ny.time() < OPEN else ny.date() + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def us_today() -> date:
    return datetime.now(NEW_YORK).date()


def last_session(now: datetime | None = None) -> date:
    """The latest US trading day whose close is final."""
    ny = (now or datetime.now(NEW_YORK)).astimezone(NEW_YORK)
    d = ny.date() if ny.time() >= SETTLED else ny.date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def yahoo_symbol(t: str) -> str:
    return t.strip().upper().replace(".", "-")


def _path(t: str):
    return C.PRICES / f"{yahoo_symbol(t)}.csv"


def fetch(tickers: list[str], start: str = C.HISTORY_START) -> dict[str, pd.DataFrame]:
    """Download full history for tickers and write the cache. Returns {ticker: df}.
    Tickers that come back empty are omitted (and reported by the caller)."""
    C.PRICES.mkdir(parents=True, exist_ok=True)
    syms = sorted({yahoo_symbol(t) for t in tickers})
    out: dict[str, pd.DataFrame] = {}
    for i in range(0, len(syms), 100):
        chunk = syms[i : i + 100]
        raw = yf.download(
            chunk,
            start=start,
            auto_adjust=False,
            actions=True,
            group_by="ticker",
            threads=True,
            progress=False,
        )
        if raw is None or raw.empty:
            continue
        for s in chunk:
            try:
                df = raw[s] if isinstance(raw.columns, pd.MultiIndex) else raw
            except KeyError:
                continue
            df = df[[c for c in FIELDS if c in df.columns]].dropna(subset=["Close"])
            if df.empty:
                continue
            df.index = pd.to_datetime(df.index).tz_localize(None)
            # some feeds include overnight trading: a Sunday-night print must never become a fill or stop bar
            if (wk := df.index.day_of_week >= 5).any():
                print(f"DROPPED {wk.sum()} weekend bar(s) for {s}: overnight-session data, not a regular session.")
                df = df[~wk]
            df = df[df.index <= pd.Timestamp(last_session())]  # today's bar is unfinished until the close
            if df.empty:
                continue
            df.index.name = "Date"
            df.to_csv(_path(s))
            out[s] = df
    return out


def load(t: str) -> pd.DataFrame | None:
    p = _path(t)
    if not p.exists():
        return None
    return pd.read_csv(p, index_col="Date", parse_dates=True)


def get(tickers: list[str], refresh: bool = False) -> dict[str, pd.DataFrame]:
    """Cached data; fetches anything missing (or everything if refresh)."""
    syms = [yahoo_symbol(t) for t in tickers]
    have = {} if refresh else {s: d for s in syms if (d := load(s)) is not None}
    need = [s for s in syms if s not in have]
    if need:
        have.update(fetch(need))
    return have


def adjusted(df: pd.DataFrame) -> pd.DataFrame:
    """Total-return-adjusted OHLC (scale raw OHLC by Adj Close / Close)."""
    f = df["Adj Close"] / df["Close"]
    out = df[["Open", "High", "Low", "Close"]].mul(f, axis=0)
    out["Volume"] = df["Volume"]
    return out


def sessions_behind(last: date) -> int:
    """How many US trading days are missing after `last` (1 can simply be a market holiday)."""
    return max(0, int(np.busday_count(last, last_session())))


def freshness(dfs: dict[str, pd.DataFrame], tickers: list[str]) -> pd.DataFrame:
    rows = []
    for t in tickers:
        s = yahoo_symbol(t)
        df = dfs.get(s)
        if df is None or df.empty:
            rows.append((s, None, None, "MISSING"))
            continue
        last = df.index[-1].date()
        behind = sessions_behind(last)
        status = "OK" if behind == 0 else ("CHECK (holiday?)" if behind == 1 else "STALE")
        rows.append((s, last, round(float(df["Close"].iloc[-1]), 2), status))
    return pd.DataFrame(rows, columns=["ticker", "last_date", "close", "status"])


# ---------------------------------------------------------------- universe
def sp500_universe(refresh: bool = False) -> pd.DataFrame:
    """Current S&P 500 members from Wikipedia: symbol, name, sector, date_added."""
    if UNIVERSE_FILE.exists() and not refresh:
        return pd.read_csv(UNIVERSE_FILE, parse_dates=["date_added"])
    r = requests.get(
        "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
        headers={"User-Agent": C.USER_AGENT},
        timeout=30,
    )
    r.raise_for_status()
    t = pd.read_html(io.StringIO(r.text))[0]
    u = pd.DataFrame(
        {
            "symbol": t["Symbol"].map(yahoo_symbol),
            "name": t["Security"],
            "sector": t["GICS Sector"],
            "date_added": pd.to_datetime(t["Date added"], errors="coerce"),
        }
    )
    C.DATA.mkdir(parents=True, exist_ok=True)
    u.to_csv(UNIVERSE_FILE, index=False)
    return u


def tracked_tickers() -> list[str]:
    """Holdings + watchlist + pending orders + benchmark."""
    out = {C.BENCHMARK}
    for f, col in [("portfolio.csv", "ticker"), ("watchlist.csv", "ticker"), ("pending_orders.csv", "ticker")]:
        p = C.DATA / f
        if p.exists():
            df = pd.read_csv(p)
            if col in df and not df.empty:
                out |= set(df[col].dropna().map(yahoo_symbol))
    return sorted(out)


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "update"
    args = argv[1:]
    if cmd == "update":
        tickers = args or tracked_tickers()
        dfs = fetch(tickers)
        f = freshness(dfs, tickers)
        print(f.to_string(index=False))
        bad = f[f.status.isin(["MISSING", "STALE"])]
        if not bad.empty:
            print(f"\nWARNING: {len(bad)} ticker(s) missing/stale: {', '.join(bad.ticker)}. Do not trade on these.")
            return 1
        return 0
    if cmd == "quote":
        dfs = get(args, refresh=True)
        print(freshness(dfs, args).to_string(index=False))
        return 0
    if cmd == "universe-update":
        syms = list(sp500_universe().symbol)
        f = freshness(fetch(syms), syms)
        print(
            f"universe prices: {int((f.status == 'OK').sum())}/{len(syms)} fresh; {', '.join(f[f.status != 'OK'].ticker) or 'none'} not"
        )
        return 0
    if cmd == "universe":
        u = sp500_universe(refresh="--refresh" in args)
        print(u.to_string(index=False))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
