"""Data hygiene for the Intelligence Division. Plain code, no AI.

1. clean_bars(): the Archive's cleaning step. One format (UTC time index, sorted, no duplicates, numeric columns);
   impossible bars (high < low, close or open outside the high-low range, zero/negative prices, missing values) and
   one-bar glitches (a jump that reverses on the next bar) are pulled out into data/lab/quarantine/ with the reason.
   Nothing is silently deleted.
2. audit(): scans the fund's own raw files (the price cache, the books, the Degen's logs) for the same problems and
   for mixed time formats, and writes Research/Data Audit.md. It reports; the fund's files are fixed only where
   the fix is a pure format change (see normalize_degen_times).

    python -m fund.clean archive    clean every stored Archive file once (also runs on each update automatically)
    python -m fund.clean audit      audit the fund's raw files -> Research/Data Audit.md
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import config as C

QUAR = C.DATA / "lab" / "quarantine"
NOTE = C.ROOT / "Research" / "Data Audit.md"
GLITCH = 0.25  # a bar that jumps 25%+ and comes straight back is a glitch, not a market move


def clean_bars(df: pd.DataFrame, glitches: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(clean bars, rejected rows with a 'reason' column) for an OHLC(V) or value frame. glitches=False for
    indicators like the VIX, whose real panics jump 25%+ and snap back."""
    if not len(df):
        return df, pd.DataFrame()
    df = df.copy()
    df.index = pd.to_datetime(df.index, format="mixed", utc=True).tz_localize(None)
    for c in df.columns:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.sort_index()
    bad = pd.Series("", index=df.index)
    dup = df.index.duplicated(keep="last")
    ohlc = [c for c in ("open", "high", "low", "close") if c in df]
    if ohlc:
        o, h, l, c = (df.get(k) for k in ("open", "high", "low", "close"))
        bad[df[ohlc].isna().any(axis=1)] = "missing price"
        bad[(df[ohlc] <= 0).any(axis=1)] = "zero or negative price"
        if h is not None and l is not None:
            tol = 1e-6 * df["close"].abs()
            bad[h < l - tol] = "high below low"
            if c is not None:
                bad[(c > h + tol) | (c < l - tol)] = "close outside high-low"
            if o is not None:
                bad[(o > h + tol) | (o < l - tol)] = "open outside high-low"
        if c is not None and glitches:
            r_in, r_out = c / c.shift(1) - 1, c.shift(-1) / c - 1
            glitch = (r_in.abs() > GLITCH) & (r_out.abs() > GLITCH * 0.8) & (np.sign(r_in) != np.sign(r_out))
            bad[glitch & (bad == "")] = "one-bar glitch (jumped and reversed)"
    elif "value" in df:
        bad[df["value"].isna()] = "missing value"
    bad[dup] = "duplicate time"
    rejected = df[bad != ""].assign(reason=bad[bad != ""])
    return df[bad == ""], rejected


def quarantine(dataset_id: str, rejected: pd.DataFrame) -> int:
    if not len(rejected):
        return 0
    p = QUAR / (dataset_id.replace("/", "__") + ".csv")
    p.parent.mkdir(parents=True, exist_ok=True)
    rejected = rejected.assign(quarantined_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    rejected.index.name = "time"
    rejected.to_csv(p, mode="a", header=not p.exists())
    return len(rejected)


def clean_archive() -> None:
    from . import archive as A

    cat = A.catalog()
    moved = 0
    for k, e in cat.items():
        if not e.get("path"):
            continue
        p = C.ROOT / e["path"]
        if not p.exists():
            continue
        good, bad = clean_bars(A._load(p), glitches=e.get("domain") != "macro")
        if len(bad):
            moved += quarantine(k, bad)
            good.index.name = "time"
            good.to_csv(p)
            print(f"  {k}: {len(bad)} rows quarantined ({', '.join(sorted(set(bad.reason)))})")
    print(f"Archive cleaned: {moved} rows quarantined")


# ---------------------------------------------------------------- the fund's own files
def normalize_degen_times() -> int:
    """Rewrite the time column of the Degen's logs in one format, "YYYY-MM-DDTHH:MM". Same instants, nothing else touched."""
    fixed = 0
    for f in (C.DATA / "degen" / "trades.csv", C.DATA / "degen" / "nav.csv"):
        if not f.exists():
            continue
        df = pd.read_csv(f, dtype=str, keep_default_na=False)
        new = pd.to_datetime(df["time"], format="mixed").dt.strftime("%Y-%m-%dT%H:%M")
        n = int((new != df["time"]).sum())
        if n:
            df["time"] = new
            df.to_csv(f, index=False)
            fixed += n
    return fixed


def _check_table(name: str, df: pd.DataFrame, tcol: str | None) -> list[str]:
    out = []
    if tcol and tcol in df:
        t = df[tcol].astype(str)
        shapes = t.str.replace(r"\d", "9", regex=True).value_counts()
        if len(shapes) > 1:
            out.append(f"mixed time formats ({', '.join(shapes.index[:3])})")
        ts = pd.to_datetime(t, format="mixed", errors="coerce")
        if ts.isna().any():
            out.append(f"{int(ts.isna().sum())} unreadable times")
        elif (ts.diff() < -pd.Timedelta(hours=1)).any():  # under an hour back is by design: a stop is stamped
            out.append("not in time order")  # with the hour it hit, written at the next check
    return out


def audit() -> dict:
    res = {"prices": {"files": 0, "problems": {}}, "tables": {}}
    for f in sorted((C.DATA / "prices").glob("*.csv")):
        res["prices"]["files"] += 1
        try:
            df = pd.read_csv(f, index_col=0)
            df.columns = [c.lower() for c in df.columns]
            _, bad = clean_bars(df[[c for c in ("open", "high", "low", "close") if c in df]])
            if len(bad):
                res["prices"]["problems"][f.stem] = bad.reason.value_counts().to_dict()
        except Exception as ex:
            res["prices"]["problems"][f.stem] = {f"unreadable: {type(ex).__name__}": 1}
    for name, tcol in [
        ("nav.csv", "date"),
        ("trades.csv", "date"),
        ("pending_orders.csv", "created"),
        ("portfolio.csv", None),
        ("watchlist.csv", None),
        ("scorecard.csv", None),
        ("degen/nav.csv", "time"),
        ("degen/trades.csv", "time"),
    ]:
        f = C.DATA / name
        if f.exists():
            try:
                res["tables"][name] = _check_table(name, pd.read_csv(f, dtype=str), tcol) or ["ok"]
            except Exception as ex:
                res["tables"][name] = [f"unreadable: {type(ex).__name__}"]
    _audit_note(res)
    return res


def _audit_note(res: dict) -> None:
    P = res["prices"]
    L = [
        "---",
        "type: research",
        "tags: [research, data, auto]",
        "cssclasses: [fund-research]",
        f"updated: {C.today()}",
        "---",
        "# Data Audit",
        "",
        "> [!info] Written by code (`fund.clean audit`). The fund's own raw files checked for corrupt rows and mixed formats.",
        "> See [[Research/Data Lab]].",
        "",
        f"## Price cache (`data/prices`, {P['files']} files)",
        "",
    ]
    if P["problems"]:
        L += [
            f"{len(P['problems'])} files have suspect rows (the fund's backtests should skip or re-fetch these):",
            "",
            "| File | Problems |",
            "|---|---|",
        ]
        L += [f"| {k} | {', '.join(f'{n}× {r}' for r, n in v.items())} |" for k, v in sorted(P["problems"].items())]
    else:
        L.append("> [!success] ✅ No corrupt rows.")
    L += ["", "## The fund's books and the Degen's logs", "", "| File | Result |", "|---|---|"]
    L += [f"| `{k}` | {'; '.join(v)} |" for k, v in res["tables"].items()]
    NOTE.parent.mkdir(exist_ok=True)
    NOTE.write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    cmd = (sys.argv[1:] or ["audit"])[0]
    if cmd == "archive":
        clean_archive()
    elif cmd == "audit":
        r = audit()
        print(
            f"Audit: {len(r['prices']['problems'])} of {r['prices']['files']} price files with suspect rows; "
            f"tables: {sum(v != ['ok'] for v in r['tables'].values())} with issues -> {NOTE.relative_to(C.ROOT)}"
        )
