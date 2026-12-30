"""Binance public hourly klines, 2020 on, for the Degen gate (it needs a test window of 2 years or more).

Yahoo keeps only ~730 days of hourly crypto and its volume is often zero. Binance's public klines endpoint (no API key)
goes back to each coin's listing with real volume. `hourly()` returns the same dict[str, DataFrame] shape as
fund.research.hourly_with_volume() (keys "BTC-USD", columns Open/High/Low/Close/Volume, naive-UTC index, completed
hours only), so it can be swapped in. Raw bars cache in data/lab/binance_hist/ ; cleaning happens on load.

    .venv/bin/python -m fund.binance_hist fetch     # download / top up (~300 requests, a few minutes)
    .venv/bin/python -m fund.binance_hist report    # coverage, zero-volume share, parity vs yfinance
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import timedelta

import pandas as pd

from . import archive as A
from . import degen_live as L

CACHE = A.LAB / "binance_hist"
START = "2020-01-01"  # pre-2020 crypto is a different market so don't go further back
STRESS = ("2021-01-01", "2023-01-01")


def symbol(coin: str) -> str:
    return coin.replace("-USD", "") + "USDT"  # BTC-USD -> BTCUSDT (USDT pairs: deepest Binance history)


def fetch(start: str = START) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    for c in L.COINS:
        p = CACHE / f"{symbol(c)}_1h.csv"
        old = A._load(p)
        t = int(((old.index[-1] + pd.Timedelta(hours=1)) if len(old) else pd.Timestamp(start)).timestamp() * 1000)
        now, rows = int(time.time() * 1000), []
        while t < now:
            b = json.loads(
                A._get(
                    f"https://data-api.binance.vision/api/v3/klines?symbol={symbol(c)}&interval=1h&startTime={t}&limit=1000"
                )
            )
            if not b:
                break
            rows += [r for r in b if r[6] < now]  # closed bars only (r[6] = close time)
            t = b[-1][0] + 3_600_000
            time.sleep(0.1)  # weight 2/request vs 6000/min: far under the limit
        new = pd.DataFrame(
            [[r[0], *map(float, r[1:6])] for r in rows], columns=["time", "open", "high", "low", "close", "volume"]
        )
        new.index = pd.to_datetime(new.pop("time"), unit="ms")
        df = pd.concat([old, new])
        df = df[~df.index.duplicated(keep="last")].sort_index()
        df.index.name = "time"
        tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")  # write then swap: a reader never sees a half-written file
        df.to_csv(tmp)
        os.replace(tmp, p)
        print(f"{c}: +{len(new)} -> {len(df)} hours {df.index.min()} -> {df.index.max()}", flush=True)


def hourly(start: str = START) -> dict[str, pd.DataFrame]:
    """Same shape as research.hourly_with_volume(), from the Binance cache (run `fetch` first)."""
    from .clean import clean_bars

    out, cutoff = {}, L.now_utc() - timedelta(hours=1)
    for c in L.COINS:
        df = A._load(CACHE / f"{symbol(c)}_1h.csv")
        if not len(df):
            continue
        df, _ = clean_bars(df, glitches=True)
        df = df.loc[start:, ["open", "high", "low", "close", "volume"]]
        df.columns = ["Open", "High", "Low", "Close", "Volume"]
        out[c] = df[df.index <= cutoff]
    return out


def report() -> None:
    from . import research as R

    H, Y = hourly(), R.hourly_with_volume()
    print(
        "coin      first                last                 hours   missing  zero-vol(BN)  zero-vol(YF)  parity n   median|d|  p99|d|   >0.5%"
    )
    for c in L.COINS:
        b, y = H.get(c), Y.get(c)
        if b is None:
            print(f"{c}: no Binance cache")
            continue
        full = pd.date_range(b.index[0], b.index[-1], freq="h")
        miss = 1 - len(b) / len(full)
        zb = float((b["Volume"].fillna(0) <= 0).mean())
        zy = float((y["Volume"].fillna(0) <= 0).mean()) if y is not None else float("nan")
        j = (
            pd.concat([b["Close"], y["Close"]], axis=1, keys=["Close", "Close_y"], join="inner")
            if y is not None
            else pd.DataFrame()
        )
        d = (j["Close"] / j["Close_y"] - 1).abs() if len(j) else pd.Series(dtype=float)
        print(
            f"{c:<9} {b.index[0]!s:<20} {b.index[-1]!s:<20} {len(b):>6}  {miss:>6.2%}  {zb:>11.2%}  {zy:>11.2%}  "
            f"{len(j):>8}  {d.median():>8.4%}  {d.quantile(0.99):>7.3%}  {(d > 0.005).mean():>6.2%}"
        )
        assert len(j) == 0 or d.median() < 0.002, f"{c}: Binance and yfinance closes disagree (median {d.median():.4%})"
    start = max(df.index[0] for df in H.values())
    end = min(df.index[-1] for df in H.values())
    yrs = lambda a, b: (pd.Timestamp(b) - pd.Timestamp(a)) / pd.Timedelta(days=365.25)
    unseen = R.GATE["degen"]["unseen_from"]
    print(f"\nall {len(H)} coins together: {start} -> {end} ({yrs(start, end):.2f} y)")
    print(
        f"pooled gate window: stress {STRESS[0]}..{STRESS[1]} ({yrs(*STRESS):.2f} y) + unseen {unseen}..{end:%Y-%m-%d} "
        f"({yrs(unseen, end):.2f} y) = {yrs(*STRESS) + yrs(unseen, end):.2f} y"
    )


if __name__ == "__main__":
    {"fetch": fetch, "report": report}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
