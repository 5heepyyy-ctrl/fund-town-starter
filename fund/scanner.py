"""The Wire: the town's data scanner. A plain program (no AI, no tokens) that sweeps free public sources
every few hours for the stocks the fund holds or watches, and files everything as Obsidian notes so the AIs
can read it cheaply later.

Sources (all free, no keys):
  news      Yahoo Finance RSS + Google News RSS, per ticker (headline, source, link, time; never full articles)
  filings   SEC EDGAR submissions per company (8-K, 10-Q, 10-K, insider Form 4, 13D/G, ...)
  macro     market gauges via yfinance (10y & 3m Treasury yields, VIX, dollar, oil, gold, S&P 500), and
            CPI inflation + unemployment from the BLS public API (once a day)
  earnings  next earnings date per ticker via yfinance (once a day)

Writes data/scanner/*.json, then notes: Scanner/The Wire.md (hub), Scanner/News/<date>.md, Scanner/Filings.md,
Scanner/Macro.md, Scanner/Earnings.md, and a "Latest from The Wire" block inside each stocks/<TICKER>.md.

CLI: python -m fund.scanner [news|filings|macro|earnings|notes|all]     (default all)
"""

from __future__ import annotations

import email.utils
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import pandas as pd

from . import config as C

DIR = C.DATA / "scanner"
KEEP_DAYS, FILING_DAYS = 3, 14
FORMS = {
    "8-K": "material event",
    "10-Q": "quarterly report",
    "10-K": "annual report",
    "4": "insider trade",
    "3": "new insider",
    "SC 13D": "activist stake",
    "SC 13G": "large stake",
    "SC 13D/A": "activist stake (amended)",
    "SC 13G/A": "large stake (amended)",
    "DEF 14A": "proxy",
    "S-1": "share offering",
    "S-3": "shelf offering",
    "424B5": "offering prospectus",
    "6-K": "foreign issuer report",
    "20-F": "foreign annual report",
}
MACRO = {
    "^TNX": "10-year Treasury yield",
    "^IRX": "3-month T-bill yield",
    "^VIX": "VIX (fear gauge)",
    "DX-Y.NYB": "US dollar index",
    "CL=F": "Crude oil",
    "GC=F": "Gold",
    "^GSPC": "S&P 500",
}
BLS = {"CUUR0000SA0": "CPI (all items, index)", "LNS14000000": "Unemployment rate"}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _get(url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 25) -> bytes:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": C.USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _load(name: str, default):
    p = DIR / name
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except Exception:
        return default


def _save(name: str, obj) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / name).write_text(json.dumps(obj, indent=1, default=str))


def tickers() -> list[str]:
    """Holdings + pending buys + watchlist (the names the AIs actually need). SPY sleeve excluded."""
    out = []
    for f, col in (("portfolio.csv", "ticker"), ("pending_orders.csv", "ticker"), ("watchlist.csv", "ticker")):
        p = C.DATA / f
        if p.exists() and p.stat().st_size > 40:
            out += [t for t in pd.read_csv(p)[col].astype(str) if t != C.SLEEVE]
    return list(dict.fromkeys(out))[:20]


# ------------------------------------------------------------------ news
def _rss(url: str, source_default: str) -> list[dict]:
    return _rss_items(_get(url), source_default)


def _rss_items(xml, source_default: str) -> list[dict]:
    root = ET.fromstring(xml)
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        src = (it.findtext("source") or source_default).strip()
        if " - " in title and source_default == "Google News":  # Google appends " - Publisher"
            title, src = title.rsplit(" - ", 1)
        try:
            when = (
                email.utils.parsedate_to_datetime(it.findtext("pubDate")).astimezone(timezone.utc).replace(tzinfo=None)
            )
        except Exception:
            when = _now()
        link = (it.findtext("link") or "").strip()
        items.append(
            {
                "title": title.strip(),
                "source": src,
                "link": link if link.startswith(("https://", "http://")) else "",  # the town page makes it clickable
                "published": when.isoformat(timespec="minutes"),
            }
        )
    return items


NOISE = re.compile(
    r"(acquires|sells|buys|purchases|trims|boosts|raises|lowers|cuts)\b.{0,60}\b(shares|stake|position|holdings)\b"
    r"|\b(position|stake|holdings)\b.{0,30}\b(raised|lowered|cut|increased|decreased|trimmed|boosted|reduced)\b"
    r"|\b(shares|stock)\b.{0,10}\b(sold|bought|purchased|acquired) by\b",
    re.I,
)


def _relevant(t: str, title: str, names: dict) -> bool:
    """Only headlines that actually name the company, minus 13F 'fund X bought N shares' noise."""
    if NOISE.search(title):
        return False
    word = names.get(t, "").split(" ")[0].strip(",.&")
    return bool(
        re.search(rf"\b{re.escape(t)}\b", title)
        or (len(word) > 2 and re.search(rf"\b{re.escape(word)}\b", title, re.I))
    )


def _key(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", title.lower())[:80]


def news(errors: list) -> dict:
    store = _load("news.json", {})
    cut = (_now() - timedelta(days=KEEP_DAYS)).isoformat()
    names = _load("names.json", {})
    for t in tickers():
        got = []
        try:
            got += _rss(f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={t}&region=US&lang=en-US", "Yahoo Finance")
        except Exception as e:
            errors.append(f"yahoo {t}: {e}")
        q = urllib.parse.quote(f"{names.get(t, t)} {t} stock")
        try:
            got += _rss(f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en", "Google News")[:25]
        except Exception as e:
            errors.append(f"google {t}: {e}")
        have = {_key(x["title"]): x for x in store.get(t, [])}
        for x in got:
            k = _key(x["title"])
            if k and k not in have and x["published"] >= cut and _relevant(t, x["title"], names):
                x["first_seen"] = _now().isoformat(timespec="minutes")
                have[k] = x
        store[t] = sorted(
            (x for x in have.values() if x["published"] >= cut and _relevant(t, x["title"], names)),
            key=lambda x: x["published"],
            reverse=True,
        )[:40]
        time.sleep(0.3)
    store = {t: v for t, v in store.items() if t in tickers()}
    _save("news.json", store)
    return store


# ------------------------------------------------------------------ SEC filings
def _cik(t: str, cache: dict, names: dict) -> str | None:
    if t in cache:
        return cache[t]
    js = json.loads(_get(f"https://efts.sec.gov/LATEST/search-index?keysTyped={urllib.parse.quote(t)}"))
    for h in js.get("hits", {}).get("hits", []):
        if t.upper() in str(h["_source"].get("tickers", "")).upper().split(", "):
            cache[t] = h["_id"].zfill(10)
            names[t] = (
                re.sub(r"\s*\(.*\)$", "", h["_source"].get("entity", t))
                .replace(", Inc.", "")
                .replace(" Inc.", "")
                .strip()
            )
            return cache[t]
    cache[t] = None
    return None


def filings(errors: list) -> dict:
    cache, names, out = _load("cik.json", {}), _load("names.json", {}), {}
    cut = (_now() - timedelta(days=FILING_DAYS)).date().isoformat()
    for t in tickers():
        try:
            cik = _cik(t, cache, names)
            if not cik:
                continue
            rec = json.loads(_get(f"https://data.sec.gov/submissions/CIK{cik}.json"))["filings"]["recent"]
            rows = []
            for form, d, acc, doc in zip(
                rec["form"], rec["filingDate"], rec["accessionNumber"], rec["primaryDocument"]
            ):
                if d < cut:
                    break
                rows.append(
                    {
                        "form": form,
                        "what": FORMS.get(form, form),
                        "date": d,
                        "link": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{doc}",
                    }
                )
            out[t] = rows
        except Exception as e:
            errors.append(f"sec {t}: {e}")
        time.sleep(0.25)  # SEC asks for <= 10 requests a second
    _save("cik.json", cache)
    _save("names.json", names)
    _save("filings.json", out)
    return out


# ------------------------------------------------------------------ macro + earnings (daily)
def macro(errors: list) -> dict:
    import yfinance as yf

    out = {"markets": {}, "economy": {}, "time": _now().isoformat(timespec="minutes")}
    try:
        raw = yf.download(
            list(MACRO), period="10d", interval="1d", progress=False, auto_adjust=False, group_by="ticker"
        )
        for s, label in MACRO.items():
            c = raw[s]["Close"].dropna()
            if len(c) >= 2:
                out["markets"][s] = {
                    "name": label,
                    "last": round(float(c.iloc[-1]), 3),
                    "date": str(c.index[-1].date()),
                    "chg_1d": round(float(c.iloc[-1] / c.iloc[-2] - 1), 4),
                    "chg_5d": round(float(c.iloc[-1] / c.iloc[-6] - 1), 4) if len(c) >= 6 else None,
                }
    except Exception as e:
        errors.append(f"markets: {e}")
    old = _load("macro.json", {})
    if old.get("economy") and old.get("economy_date") == _now().date().isoformat():
        out["economy"], out["economy_date"] = old["economy"], old["economy_date"]  # BLS: once a day
    else:
        try:
            y = _now().year
            body = json.dumps({"seriesid": list(BLS), "startyear": str(y - 1), "endyear": str(y)}).encode()
            js = json.loads(
                _get("https://api.bls.gov/publicAPI/v1/timeseries/data/", body, {"Content-Type": "application/json"})
            )
            for s in js.get("Results", {}).get("series", []):
                pts = [p for p in s["data"] if p["period"].startswith("M") and p["value"] not in ("-", "")]
                if not pts:
                    continue
                last = pts[0]
                v = float(last["value"])
                e = {"name": BLS[s["seriesID"]], "value": v, "period": f"{last['periodName']} {last['year']}"}
                if s["seriesID"] == "CUUR0000SA0":
                    yago = next(
                        (p for p in pts if p["year"] == str(int(last["year"]) - 1) and p["period"] == last["period"]),
                        None,
                    )
                    if yago:
                        e["yoy"] = round(v / float(yago["value"]) - 1, 4)
                        e["name"] = "CPI inflation (year over year)"
                out["economy"][s["seriesID"]] = e
            out["economy_date"] = _now().date().isoformat()
        except Exception as e:
            errors.append(f"bls: {e}")
            out["economy"] = old.get("economy", {})
    _save("macro.json", out)
    return out


def earnings(errors: list) -> dict:
    import yfinance as yf

    old = _load("earnings.json", {})
    if old.get("_date") == _now().date().isoformat():
        return old
    out = {"_date": _now().date().isoformat()}
    for t in tickers():
        try:
            cal = yf.Ticker(t).calendar or {}
            ds = cal.get("Earnings Date") or []
            nxt = [str(d) for d in ds if str(d) >= _now().date().isoformat()]
            if nxt:
                out[t] = nxt[0]
        except Exception as e:
            errors.append(f"earnings {t}: {e}")
    _save("earnings.json", out)
    return out


# ------------------------------------------------------------------ notes (Obsidian) + compact summary
AUTO = "> Written by The Wire (a program, no AI). Rebuilt every sweep: don't edit.\n"


def _fm(tags, **kv) -> str:
    return (
        "---\n"
        + f"type: scanner\ncssclasses: [fund-wire]\ntags: {json.dumps(tags)}\n"
        + "".join(f"{k}: {v}\n" for k, v in kv.items())
        + "---\n"
    )


def _clean(s: str) -> str:
    return s.replace("|", "/").replace("[", "(").replace("]", ")").strip()


def notes(run: dict) -> None:
    root, nw, fl = C.ROOT / "Scanner", _load("news.json", {}), _load("filings.json", {})
    mc, er = _load("macro.json", {}), _load("earnings.json", {})
    (root / "News").mkdir(parents=True, exist_ok=True)
    today = _now().date().isoformat()
    # daily news digest: everything first seen today
    lines = [
        _fm(["scanner", "news"], date=today),
        f"# Wire digest: {today}\n",
        AUTO,
        "Back to [[Scanner/The Wire|The Wire]]\n",
    ]
    for t, items in nw.items():
        new = [x for x in items if x.get("first_seen", "")[:10] == today]
        if new:
            lines.append(
                f"## [[stocks/{t}|{t}]] ({len(new)} new)"
                if (C.ROOT / "stocks" / f"{t}.md").exists()
                else f"## {t} ({len(new)} new)"
            )
            lines += [
                f"- {x['published'][5:16].replace('T', ' ')} UTC · [{_clean(x['title'])}]({x['link']}) · {x['source']}"
                for x in new[:12]
            ]
            lines.append("")
    if len(lines) == 4:
        lines.append("No new headlines yet today.")
    (root / "News" / f"{today}.md").write_text("\n".join(lines) + "\n")
    # filings
    lines = [
        _fm(["scanner", "filings"], updated=today),
        f"# SEC filings (last {FILING_DAYS} days)\n",
        AUTO,
        "Form 4 = insider buying/selling · 8-K = material event · 10-Q/10-K = quarterly/annual report.\n",
    ]
    for t, rows in fl.items():
        if rows:
            lines += (
                [f"## {t}"]
                + [f"- {r['date']} · **{r['form']}** ({r['what']}) · [filing]({r['link']})" for r in rows[:15]]
                + [""]
            )
    if len(lines) == 4:
        lines.append("No filings in the window.")
    (root / "Filings.md").write_text("\n".join(lines) + "\n")
    # macro
    pct = lambda v: "–" if v is None else f"{v * 100:+.2f}%"
    lines = [
        _fm(["scanner", "macro"], updated=today),
        "# Macro dashboard\n",
        AUTO,
        "## Markets",
        "| Gauge | Last | 1 day | 5 days | As of |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {m['name']} | {m['last']:,} | {pct(m['chg_1d'])} | {pct(m['chg_5d'])} | {m['date']} |"
        for m in mc.get("markets", {}).values()
    ]
    lines += ["", "## Economy (BLS, monthly)"]
    for e in mc.get("economy", {}).values():
        lines.append(
            f"- {e['name']}: **{pct(e['yoy']) if 'yoy' in e else e['value']}{'' if 'yoy' in e or 'Unemployment' not in e['name'] else '%'}** ({e['period']})"
        )
    (root / "Macro.md").write_text("\n".join(lines) + "\n")
    # earnings
    up = sorted((d, t) for t, d in er.items() if not t.startswith("_"))
    lines = [
        _fm(["scanner", "earnings"], updated=today),
        "# Upcoming earnings\n",
        AUTO,
        "New buys right before earnings carry gap risk: check this before a trade.\n",
        "| Date | Ticker |",
        "|---|---|",
    ]
    lines += [f"| {d} | {t} |" for d, t in up] or ["| – | none found |"]
    (root / "Earnings.md").write_text("\n".join(lines) + "\n")
    # hub
    days = sorted((root / "News").glob("*.md"))[-7:][::-1]
    lines = [
        _fm(["scanner", "hub"], updated=today),
        "# The Wire\n",
        AUTO,
        "The town's data scanner: a program (zero tokens) that sweeps free public sources every 3 hours for the "
        "stocks we hold and watch. **AIs: read this before searching the web.**\n",
        f"- Last sweep: {run['time']} UTC · {run['tickers']} tickers · {run['new_headlines']} new headlines · "
        f"{run['filings']} filings in {FILING_DAYS} days"
        + (f" · {len(run['errors'])} source errors" if run["errors"] else ""),
        "- [[Scanner/Macro|Macro dashboard]] · [[Scanner/Earnings|Earnings calendar]] · [[Scanner/Filings|SEC filings]]",
        "- Daily digests: " + (" · ".join(f"[[Scanner/News/{d.stem}|{d.stem}]]" for d in days) or "none yet"),
    ]
    if run["errors"]:
        lines += ["", "## Source errors (last sweep)"] + [f"- {e}" for e in run["errors"][:10]]
    (root / "The Wire.md").write_text("\n".join(lines) + "\n")
    # per-stock block
    for t in tickers():
        p = C.ROOT / "stocks" / f"{t}.md"
        if not p.exists():
            continue
        blk = ["<!-- wire:start -->", f"## Latest from The Wire ({today}, by code)"]
        if er.get(t):
            blk.append(f"- Next earnings: **{er[t]}**")
        blk += [
            f"- {x['published'][:10]} · {_clean(x['title'])} ({x['source']})" for x in nw.get(t, [])[:5]
        ]  # no links: cheap for AIs
        blk += [f"- {r['date']} · SEC {r['form']} ({r['what']})" for r in fl.get(t, [])[:3]]
        blk.append("- Links: [[Scanner/The Wire|The Wire]]")
        blk.append("<!-- wire:end -->")
        s = p.read_text()
        s = (
            re.sub(r"\n?<!-- wire:start -->.*?<!-- wire:end -->\n?", "\n", s, flags=re.S).rstrip()
            + "\n\n"
            + "\n".join(blk)
            + "\n"
        )
        p.write_text(s)


def summary(run: dict) -> dict:
    """Compact file for the dashboard and the CIO's brief (kept small on purpose)."""
    nw, fl, er, mc = (
        _load("news.json", {}),
        _load("filings.json", {}),
        _load("earnings.json", {}),
        _load("macro.json", {}),
    )
    since = (_now() - timedelta(hours=24)).isoformat()
    heads = sorted(
        ((x["published"], t, x["title"], x["source"], x["link"]) for t, v in nw.items() for x in v), reverse=True
    )
    soon = (_now() + timedelta(days=14)).date().isoformat()
    s = {
        **run,
        "per_ticker_24h": {t: sum(x.get("first_seen", "") >= since for x in v) for t, v in nw.items()},
        "headlines": [
            {"time": a, "ticker": t, "title": ti, "source": so, "link": li} for a, t, ti, so, li in heads[:30]
        ],
        "recent_filings": [{"ticker": t, **r} for t, rows in fl.items() for r in rows[:3]][:20],
        "earnings_soon": {t: d for t, d in er.items() if not t.startswith("_") and d <= soon},
        "macro": {
            k: {"name": v["name"], "last": v["last"], "chg_1d": v["chg_1d"]} for k, v in mc.get("markets", {}).items()
        },
        "economy": mc.get("economy", {}),
    }
    _save("latest.json", s)
    return s


def sweep(parts=("news", "filings", "macro", "earnings")) -> dict:
    errors, t0, started = [], time.time(), _now().isoformat(timespec="minutes")
    before = sum(len(v) for v in _load("news.json", {}).values())
    if "filings" in parts:
        filings(errors)  # first: also learns company names for better news searches
    if "news" in parts:
        news(errors)
    if "macro" in parts:
        macro(errors)
    if "earnings" in parts:
        earnings(errors)
    nw = _load("news.json", {})
    run = {
        "time": _now().isoformat(timespec="minutes"),
        "tickers": len(tickers()),
        "seconds": round(time.time() - t0),
        "new_headlines": sum(x.get("first_seen", "") >= started for v in nw.values() for x in v),
        "total_headlines": sum(len(v) for v in nw.values()),
        "before": before,
        "filings": sum(len(v) for v in _load("filings.json", {}).values()),
        "errors": errors,
    }
    notes(run)
    summary(run)
    return run


if __name__ == "__main__":
    arg = (sys.argv[1:] or ["all"])[0]
    if arg == "notes":
        notes(_load("latest.json", {"time": "?", "tickers": 0, "new_headlines": 0, "filings": 0, "errors": []}))
    else:
        r = sweep(("news", "filings", "macro", "earnings") if arg == "all" else (arg,))
        print(
            f"Wire sweep {r['time']} UTC: {r['tickers']} tickers, {r['new_headlines']} new headlines "
            f"({r['total_headlines']} kept), {r['filings']} filings, {len(r['errors'])} errors, {r['seconds']}s"
        )
        for e in r["errors"][:10]:
            print("  error:", e)
    sys.exit(0)
