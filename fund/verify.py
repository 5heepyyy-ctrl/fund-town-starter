"""The Verification desk: trust nothing on one source. Plain code, no AI.

Grades every data set in the Archive against its twin from another source:
    A  sources agree (use freely)      B  usable with care      C  sources disagree or data is broken (don't use)
Crypto bars are checked against Binance (the deepest source): close-price agreement, coverage, and how big each
source's swings inside a bar are (that decides whether stops get hit). Stocks: one source (Yahoo), so completeness only.
Macro and funding have one source each, so they are graded on completeness only.

    python -m fund.verify      ->  data/lab/quality.json  +  Research/Data Lab.md
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import archive as A
from . import config as C

QUALITY = A.LAB / "quality.json"
NOTE = C.ROOT / "Research" / "Data Lab.md"


def _bars(e: dict) -> pd.DataFrame:
    return A._load(C.ROOT / e["path"]) if e.get("path") else pd.DataFrame()


def _coverage(df: pd.DataFrame, step: pd.Timedelta) -> float:
    if len(df) < 2:
        return 0.0
    expected = (df.index.max() - df.index.min()) / step + 1
    return min(1.0, len(df) / expected)


def _spikes(df: pd.DataFrame) -> int:
    r = df["close"].pct_change().abs().dropna()
    return int((r > 12 * r.median()).sum()) if len(r) else 0


def _grade(diff: float | None, cov: float, single: bool = False) -> str:
    if cov < 0.90 or (diff is not None and diff > 0.005):
        return "C"
    if single or cov < 0.98 or (diff is not None and diff > 0.0015):
        return "B"
    return "A"


def check() -> dict:
    cat = A.catalog()
    out = {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sets": {}}
    for k, e in cat.items():
        if not e.get("rows"):
            out["sets"][k] = {"grade": "C", "why": e.get("last_error", "no data")}
            continue
        df = _bars(e)
        dom, src, iv = e["domain"], e["source"], e.get("interval", "1d")
        res = {"rows": e["rows"], "first": e["first"], "last": e["last"]}
        if dom == "crypto":
            step = pd.Timedelta(iv.replace("m", "min"))
            res["coverage"] = round(_coverage(df, step), 4)
            res["spikes"] = _spikes(df)
            res["swing"] = round(float(((df.high - df.low) / df.close).median()), 5)
            ref_e = cat.get(f"crypto/binance/{e['symbol']}_{iv}")
            if src != "binance" and ref_e and ref_e.get("rows"):
                ref = _bars(ref_e)
                j = df.join(ref, how="inner", suffixes=("", "_ref"))
                if len(j):
                    res["overlap"] = len(j)
                    res["close_diff"] = round(float((j.close / j.close_ref - 1).abs().median()), 5)
                    res["swing_vs_binance"] = round(
                        float(((j.high - j.low) / (j.high_ref - j.low_ref)).replace(np.inf, np.nan).median()), 3
                    )
            res["grade"] = _grade(res.get("close_diff"), res["coverage"])
        elif dom == "stocks":
            res["coverage"] = round(
                min(1.0, len(df) / max(1, np.busday_count(df.index.min().date(), df.index.max().date()) * 0.96)), 4
            )
            res["grade"] = _grade(None, res["coverage"], single=True)
        else:  # macro, funding: one source each
            res["grade"] = "B" if len(df) > 50 else "C"
            res["why"] = "single source: completeness only"
        if e.get("last_error"):
            res["last_error"] = e["last_error"]
        out["sets"][k] = res
    A.LAB.mkdir(parents=True, exist_ok=True)
    QUALITY.write_text(json.dumps(out, indent=1))
    note(out)
    g = [s["grade"] for s in out["sets"].values()]
    print(f"Verification: {g.count('A')} A, {g.count('B')} B, {g.count('C')} C  -> {NOTE.relative_to(C.ROOT)}")
    return out


def note(q: dict) -> None:
    sets = q["sets"]
    L = [
        "---",
        "type: research",
        "tags: [research, data, auto]",
        "cssclasses: [fund-research]",
        f"updated: {q['checked_at'][:10]}",
        "---",
        "# Data Lab",
        "",
        "> [!info] Written by code (`fund.verify`) after every Archive update. Don't edit.",
        "> A = sources agree, B = usable with care, C = don't use.",
        "",
    ]
    g = [s["grade"] for s in sets.values()]
    L += [
        f"**{len(sets)} data sets:** {g.count('A')} A · {g.count('B')} B · {g.count('C')} C",
        "",
        "## Crypto bars (checked against Binance)",
        "",
        "| Data set | Grade | Rows | From | Coverage | Close vs Binance | Swing inside a bar | vs Binance |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for k, s in sorted(sets.items()):
        if k.startswith("crypto/"):
            L.append(
                f"| {k[7:]} | **{s['grade']}** | {s.get('rows', 0):,} | {str(s.get('first'))[:10]} | {s.get('coverage', 0):.1%} | "
                f"{('%.3f%%' % (100 * s['close_diff'])) if 'close_diff' in s else 'reference'} | "
                f"{('%.2f%%' % (100 * s['swing'])) if 'swing' in s else '-'} | "
                f"{('%.2f×' % s['swing_vs_binance']) if 'swing_vs_binance' in s else '-'} |"
            )
    L += [
        "",
        "## Stocks (one source, Yahoo: completeness only)",
        "",
        "| Data set | Grade | Rows | From | Coverage |",
        "|---|---|---|---|---|",
    ]
    for k, s in sorted(sets.items()):
        if k.startswith("stocks/"):
            L.append(
                f"| {k[7:]} | **{s['grade']}** | {s.get('rows', 0):,} | {str(s.get('first'))[:10]} | "
                f"{s.get('coverage', 0):.1%} |"
            )
    L += [
        "",
        "## Macro and funding (single source)",
        "",
        "| Data set | Grade | Rows | From | Last |",
        "|---|---|---|---|---|",
    ]
    for k, s in sorted(sets.items()):
        if k.startswith(("macro/", "funding/")):
            L.append(
                f"| {k} | **{s['grade']}** | {s.get('rows', 0):,} | {str(s.get('first'))[:10]} | {str(s.get('last'))[:10]} |"
            )
    errs = {k: s["last_error"] for k, s in sets.items() if s.get("last_error")}
    if errs:
        L += [
            "",
            "> [!warning] 🟠 Fetch problems on the last run",
            *[f"> - `{k}`: {v}" for k, v in sorted(errs.items())],
        ]
    NOTE.parent.mkdir(exist_ok=True)
    NOTE.write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    check()
