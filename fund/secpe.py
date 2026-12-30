"""SEC cross-check for Yahoo's forward EPS (the pitch gate's fwd P/E input). Free, no key.

Yahoo is the fund's only source of forward estimates, and its numbers can glitch from one day to the next. The SEC has no estimates, but its XBRL API has every reported diluted EPS, so a trailing-12-month
EPS from filings is an independent second opinion shown next to Yahoo's in the pitch gate.

A note, never a block: SEC numbers are GAAP and trailing, Yahoo's are adjusted and forward. One-off charges push the
ratio far from 1 on sound companies, while a halved forward EPS can still look normal, so a ratio limit would block
good names and miss the glitch.

CLI: python -m fund.secpe TICKER [...]     print the cross-check
     python -m fund.secpe --selftest       check the TTM maths on made-up filings (no network)
"""

from __future__ import annotations

import json
import sys
import time
from datetime import date

from . import scanner as W

STALE_DAYS = 200  # latest SEC period older than this = no cross-check


def _d(s: str) -> date:
    return date.fromisoformat(s)


def ttm_eps(facts: list[dict], today: date | None = None) -> float | None:
    """Trailing-12-month diluted EPS from SEC facts: last fiscal year + this year to date - same period last year."""
    by = {}
    for x in facts:
        if "start" in x and isinstance(x.get("val"), (int, float)):
            k = (x["start"], x["end"])
            if k not in by or x.get("filed", "") > by[k].get("filed", ""):
                by[k] = x  # restated figures win
    days = lambda x: (_d(x["end"]) - _d(x["start"])).days
    years = [x for x in by.values() if 350 <= days(x) <= 380]
    if not years:
        return None
    fy = max(years, key=lambda x: x["end"])
    ytd = [x for x in by.values() if _d(x["start"]) > _d(fy["end"]) and days(x) < 350]
    if not ytd:
        ttm, last = fy["val"], fy["end"]
    else:
        cur = max(ytd, key=lambda x: x["end"])
        prior = [
            x
            for x in by.values()
            if abs(days(x) - days(cur)) <= 10 and abs((_d(cur["end"]) - _d(x["end"])).days - 365) <= 10
        ]
        if not prior:
            return None
        ttm, last = fy["val"] + cur["val"] - prior[0]["val"], cur["end"]
    if ((today or date.today()) - _d(last)).days > STALE_DAYS:
        return None
    return round(ttm, 2)


def check(t: str, price: float | None, eps_fwd: float | None) -> dict:
    """{'note': str, 'eps_sec': ...}. Never raises: any failure becomes a note."""
    try:
        cache, names = W._load("cik.json", {}), W._load("names.json", {})
        cik = W._cik(t, cache, names)
        W._save("cik.json", cache)
        W._save("names.json", names)
        if not cik:
            return {"note": "SEC: no CIK", "eps_sec": None}
        js = json.loads(
            W._get(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/us-gaap/EarningsPerShareDiluted.json")
        )
        time.sleep(0.15)  # SEC asks for <= 10 requests a second
        eps = ttm_eps(js.get("units", {}).get("USD/shares", []))
    except Exception as e:
        return {"note": f"SEC unavailable ({type(e).__name__})", "eps_sec": None}
    if eps is None:
        return {"note": "SEC: no recent EPS", "eps_sec": None}
    pe = f", SEC P/E {price / eps:.1f}" if price and eps > 0 else ""
    if not eps_fwd or eps_fwd <= 0 or eps <= 0:
        return {"note": f"SEC TTM EPS {eps}{pe}: no ratio (non-positive EPS)", "eps_sec": eps}
    r = eps_fwd / eps
    return {
        "eps_sec": eps,
        "ratio": round(r, 2),
        "note": f"Yahoo fwd EPS {eps_fwd} vs SEC TTM EPS {eps}{pe} (x{r:.2f})",
    }


def _selftest() -> None:
    q = lambda s, e, v, f="2026-01-01": {"start": s, "end": e, "val": v, "filed": f}
    today = date(2025, 12, 11)
    # fiscal year Feb-Jan: FY 1.31, 9-month YTD 1.74 vs prior 9-month 1.00 -> 2.05
    f = [
        q("2024-02-01", "2025-01-31", 1.31),
        q("2025-02-01", "2025-10-31", 1.74),
        q("2024-02-01", "2024-10-31", 1.00),
        q("2025-08-01", "2025-10-31", 0.67),
    ]
    assert ttm_eps(f, today) == 2.05, ttm_eps(f, today)
    assert ttm_eps([q("2025-01-01", "2025-12-31", 7.28)], date(2026, 3, 1)) == 7.28  # year just ended
    assert (
        ttm_eps(
            [q("2025-01-01", "2025-12-31", 1.0, "2026-02-01"), q("2025-01-01", "2025-12-31", 2.0, "2027-02-01")],
            date(2026, 3, 1),
        )
        == 2.0
    )  # restatement wins
    assert ttm_eps(f[:2], today) is None  # no prior period
    assert ttm_eps([q("2022-01-01", "2022-12-31", 5.0)], today) is None  # stale
    assert ttm_eps([], today) is None
    print("secpe selftest OK")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        _selftest()
    else:
        import yfinance as yf

        for t in sys.argv[1:]:
            i = yf.Ticker(t).info
            print(t, check(t, i.get("currentPrice"), i.get("forwardEps")))
