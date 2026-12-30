"""The Archive: the Intelligence Division's data store. Plain code, no AI, free sources.

Collects market data from several independent sources so the Verification desk (fund/verify.py) can cross-check
them, and the Lab can prove an idea on every source. Append-only: each run adds the bars it doesn't have yet;
history already stored is never rewritten.

    data/lab/<domain>/<source>/<name>.csv     one data set per file (time-indexed)
    data/lab/catalog.json                     every data set: source, span, rows, fetched_at, sha256

CLI:
    python -m fund.archive update       fetch what's new for every data set (first run backfills ~2 years)
    python -m fund.archive catalog      print the catalog
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config as C
from . import data as D

LAB = C.DATA / "lab"
CATALOG = LAB / "catalog.json"
COINS = ["BTC", "ETH", "SOL", "XRP", "BNB"]  # the Degen's coins
SINCE = pd.Timestamp("2024-01-01")  # backfill start for the deep sources
UA = {"User-Agent": C.USER_AGENT}


# ---------------------------------------------------------------- plumbing
def _get(url: str, data: dict | None = None, tries: int = 3):
    body = json.dumps(data).encode() if data is not None else None
    hdr = dict(UA, **({"Content-Type": "application/json"} if body else {}))
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, body, hdr), timeout=30) as r:
                return r.read()
        except Exception:
            if k == tries - 1:
                raise
            time.sleep(1.5 * (k + 1))


def _path(domain: str, source: str, name: str) -> Path:
    return LAB / domain / source / f"{name}.csv"


def _load(p: Path) -> pd.DataFrame:
    return pd.read_csv(p, index_col=0, parse_dates=True) if p.exists() else pd.DataFrame()


def _append(domain: str, source: str, name: str, new: pd.DataFrame, meta: dict) -> dict:
    """Add bars not stored yet (never rewrite stored history); record the data set in the catalog."""
    from .clean import clean_bars, quarantine

    p = _path(domain, source, name)
    old = _load(p)
    if len(new):
        new, rejected = clean_bars(
            new, glitches=domain != "macro"
        )  # one format; corrupt rows go to quarantine, not the vault
        quarantine(f"{domain}/{source}/{name}", rejected)
        new = new[~new.index.duplicated(keep="last")].sort_index()
        if len(old):
            new = new[new.index > old.index.max()]
        df = pd.concat([old, new]) if len(old) else new
    else:
        df = old
    if len(df):
        p.parent.mkdir(parents=True, exist_ok=True)
        df.index.name = "time"
        df.to_csv(p)
    entry = {
        "id": f"{domain}/{source}/{name}",
        "domain": domain,
        "source": source,
        "name": name,
        **meta,
        "rows": int(len(df)),
        "added": int(len(new)) if len(new) else 0,
        "first": str(df.index.min()) if len(df) else None,
        "last": str(df.index.max()) if len(df) else None,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sha256": hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None,
        "path": str(p.relative_to(C.ROOT)).replace("\\", "/"),
    }
    return entry


def _since(domain: str, source: str, name: str, step: pd.Timedelta) -> pd.Timestamp:
    old = _load(_path(domain, source, name))
    return (old.index.max() + step) if len(old) else SINCE


# ---------------------------------------------------------------- crypto bars
def binance(coin: str, interval: str) -> pd.DataFrame:
    step = pd.Timedelta(interval.replace("m", "min"))
    t, rows = int(_since("crypto", "binance", f"{coin}_{interval}", step).timestamp() * 1000), []
    while True:
        b = json.loads(
            _get(
                f"https://data-api.binance.vision/api/v3/klines?symbol={coin}USDT&interval={interval}&startTime={t}&limit=1000"
            )
        )
        if not b:
            break
        rows += b
        t = b[-1][0] + 1
        if len(b) < 1000:
            break
        time.sleep(0.05)
    df = pd.DataFrame(
        [[r[0], *map(float, r[1:6])] for r in rows], columns=["t", "open", "high", "low", "close", "volume"]
    )
    df.index = pd.to_datetime(df.pop("t"), unit="ms")
    return df.iloc[:-1]  # the last bar is still forming


def hyperliquid(coin: str, interval: str) -> pd.DataFrame:
    step = pd.Timedelta(interval.replace("m", "min"))
    start = int(
        max(
            _since("crypto", "hyperliquid", f"{coin}_{interval}", step),
            pd.Timestamp.now("UTC").tz_localize(None) - 5000 * step,
        ).timestamp()
        * 1000
    )
    b = json.loads(
        _get(
            "https://api.hyperliquid.xyz/info",
            {
                "type": "candleSnapshot",
                "req": {"coin": coin, "interval": interval, "startTime": start, "endTime": int(time.time() * 1000)},
            },
        )
    )
    df = pd.DataFrame(
        [[r["t"], float(r["o"]), float(r["h"]), float(r["l"]), float(r["c"]), float(r["v"])] for r in b],
        columns=["t", "open", "high", "low", "close", "volume"],
    )
    df.index = pd.to_datetime(df.pop("t"), unit="ms")
    return df.iloc[:-1]


def yahoo_crypto(coin: str) -> pd.DataFrame:
    import yfinance as yf

    raw = yf.download(f"{coin}-USD", period="729d", interval="1h", progress=False, auto_adjust=False)
    if raw.empty:
        return pd.DataFrame()
    raw.columns = [c[0].lower() if isinstance(c, tuple) else c.lower() for c in raw.columns]
    df = raw[["open", "high", "low", "close", "volume"]].dropna()
    df.index = pd.to_datetime(df.index).tz_convert("UTC").tz_localize(None)
    return df.iloc[:-1]


# ---------------------------------------------------------------- funding
def binance_funding(coin: str) -> pd.DataFrame:
    t, rows = int(_since("funding", "binance", coin, pd.Timedelta("1s")).timestamp() * 1000), []
    while True:
        b = json.loads(_get(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={coin}USDT&startTime={t}&limit=1000"))
        if not b:
            break
        rows += b
        t = b[-1]["fundingTime"] + 1
        if len(b) < 1000:
            break
    df = pd.DataFrame([[r["fundingTime"], float(r["fundingRate"])] for r in rows], columns=["t", "rate"])
    df.index = pd.to_datetime(df.pop("t"), unit="ms")
    return df


def hyperliquid_funding(coin: str) -> pd.DataFrame:
    start = max(
        _since("funding", "hyperliquid", coin, pd.Timedelta("1s")),
        pd.Timestamp.now("UTC").tz_localize(None) - pd.Timedelta(days=60),
    )
    rows, t = [], int(start.timestamp() * 1000)
    while True:
        b = json.loads(
            _get("https://api.hyperliquid.xyz/info", {"type": "fundingHistory", "coin": coin, "startTime": t})
        )
        if not b:
            break
        rows += b
        t = b[-1]["time"] + 1
        if len(b) < 500:
            break
    df = pd.DataFrame([[r["time"], float(r["fundingRate"])] for r in rows], columns=["t", "rate"])
    df.index = pd.to_datetime(df.pop("t"), unit="ms")
    return df


# ---------------------------------------------------------------- stocks
def stock_universe() -> list[str]:
    names = {"SPY"}
    for f in ("watchlist.csv", "portfolio.csv"):
        p = C.DATA / f
        if p.exists():
            df = pd.read_csv(p)
            if "ticker" in df:
                names |= {str(t).upper() for t in df["ticker"].dropna()}
    return sorted(names)


def yahoo_daily(t: str) -> pd.DataFrame:
    import yfinance as yf

    raw = yf.download(t, start="2015-01-01", interval="1d", progress=False, auto_adjust=False)
    if raw.empty:
        return pd.DataFrame()
    raw.columns = [c[0].lower() if isinstance(c, tuple) else c.lower() for c in raw.columns]
    df = raw[["open", "high", "low", "close", "volume"]].dropna()
    df.index = pd.to_datetime(df.index).tz_localize(None)
    return df[df.index <= pd.Timestamp(D.last_session())]  # stored bars are never rewritten: no unfinished day


# ---------------------------------------------------------------- macro
def treasury_yields() -> pd.DataFrame:
    """The US Treasury's daily yield curve (2-year and 10-year), straight from the source, one file per year."""
    old = A_load("macro", "treasury", "yields")
    frames = []
    for y in range(old.index.max().year if len(old) else 2015, pd.Timestamp.now().year + 1):
        txt = _get(
            f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all"
            f"?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv"
        ).decode()
        df = pd.read_csv(io.StringIO(txt))
        frames.append(
            pd.DataFrame(
                {"y2": df["2 Yr"].values, "y10": df["10 Yr"].values},
                index=pd.to_datetime(df["Date"], format="%m/%d/%Y"),
            )
        )
    return pd.concat(frames).sort_index()


def A_load(domain: str, source: str, name: str) -> pd.DataFrame:
    return _load(_path(domain, source, name))


def cboe_vix() -> pd.DataFrame:
    df = pd.read_csv(
        io.StringIO(_get("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv").decode())
    )
    df.index = pd.to_datetime(df.pop("DATE"), format="%m/%d/%Y")
    df.columns = [c.lower() for c in df.columns]
    return df


def fear_greed() -> pd.DataFrame:
    d = json.loads(_get("https://api.alternative.me/fng/?limit=0&format=json"))["data"]
    df = pd.DataFrame([[int(x["timestamp"]), int(x["value"])] for x in d], columns=["t", "value"])
    df.index = pd.to_datetime(df.pop("t"), unit="s")
    return df.sort_index()


# ---------------------------------------------------------------- the run
def jobs():
    for c in COINS:
        for iv in ("1h", "30m"):
            yield ("crypto", "binance", f"{c}_{iv}", {"symbol": c, "interval": iv}, lambda c=c, iv=iv: binance(c, iv))
            yield (
                "crypto",
                "hyperliquid",
                f"{c}_{iv}",
                {"symbol": c, "interval": iv},
                lambda c=c, iv=iv: hyperliquid(c, iv),
            )
        yield ("crypto", "yahoo", f"{c}_1h", {"symbol": c, "interval": "1h"}, lambda c=c: yahoo_crypto(c))
        yield ("funding", "binance", c, {"symbol": c, "interval": "8h"}, lambda c=c: binance_funding(c))
        yield ("funding", "hyperliquid", c, {"symbol": c, "interval": "1h"}, lambda c=c: hyperliquid_funding(c))
    for t in stock_universe():
        yield ("stocks", "yahoo", t, {"symbol": t, "interval": "1d"}, lambda t=t: yahoo_daily(t))
    yield (
        "macro",
        "treasury",
        "yields",
        {"symbol": "UST", "interval": "1d", "desc": "2y and 10y Treasury yields"},
        treasury_yields,
    )
    yield ("macro", "cboe", "VIX", {"symbol": "VIX", "interval": "1d", "desc": "VIX volatility index"}, cboe_vix)
    yield (
        "macro",
        "alternative.me",
        "fear_greed",
        {"symbol": "FNG", "interval": "1d", "desc": "crypto Fear & Greed"},
        fear_greed,
    )


def catalog() -> dict:
    """Every stored data set; empty until the first `update`."""
    return json.loads(CATALOG.read_text()) if CATALOG.exists() else {}


def update() -> dict:
    cat = catalog()
    ok = fail = added = 0
    for domain, source, name, meta, fetch in jobs():
        key = f"{domain}/{source}/{name}"
        try:
            e = _append(domain, source, name, fetch(), meta)
            cat[key] = e
            ok += 1
            added += e["added"]
        except Exception as ex:  # one failed source never stops the others
            fail += 1
            cat.setdefault(key, {"id": key, "domain": domain, "source": source, "name": name, **meta})
            cat[key]["last_error"] = f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} {type(ex).__name__}: {str(ex)[:160]}"
    LAB.mkdir(parents=True, exist_ok=True)
    CATALOG.write_text(json.dumps(cat, indent=1))
    print(f"Archive: {ok} data sets updated, {fail} failed, {added:,} new rows")
    return cat


if __name__ == "__main__":
    cmd = (sys.argv[1:] or ["update"])[0]
    if cmd == "update":
        update()
    elif cmd == "catalog":
        for k, e in sorted(catalog().items()):
            print(
                f"{k:42} {e.get('rows', 0):>7} rows  {str(e.get('first'))[:10]} .. {str(e.get('last'))[:16]}  {e.get('last_error', '')}"
            )
