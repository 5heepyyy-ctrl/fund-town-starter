"""Build dashboard/index.html ("Fund Town") from data/.

Reads only files in data/, memos/ and town/, embeds them as JSON in a single
self-contained HTML file (no libraries, no network). Every number shown on
the page comes from this embedded data. Neighbour districts: town/README.md.

CLI: python -m fund.dashboard
"""

from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path

import pandas as pd

from . import config as C

TEMPLATE = Path(__file__).with_name("town_template.html")
ART = Path(__file__).with_name("town_art")
OUT = C.ROOT / "dashboard" / "index.html"
TOWN = C.ROOT / "town"  # neighbour districts, their art and their feeds


def _csv(name: str) -> list[dict]:
    p = C.DATA / name
    if not p.exists() or p.stat().st_size == 0:
        return []
    df = pd.read_csv(p)
    return json.loads(df.to_json(orient="records"))


def _json(name: str, default):
    p = C.DATA / name
    return json.loads(p.read_text()) if p.exists() else default


def _latest_memo() -> dict:
    memos = sorted((C.ROOT / "memos").glob("*.md"))
    if not memos:
        return {"date": None, "text": ""}
    m = memos[-1]
    text = m.read_text()
    if text.startswith("---"):  # strip the frontmatter
        text = text.split("---", 2)[2].lstrip()
    return {"date": m.stem, "text": text}


def _degen() -> dict | None:
    d = C.DATA / "degen"
    if not (d / "state.json").exists():
        return None
    from .degen import strategy
    from .degen_persona import make

    out = {
        "state": json.loads((d / "state.json").read_text()),
        "nav": json.loads(pd.read_csv(d / "nav.csv").to_json(orient="records")) if (d / "nav.csv").exists() else [],
        "trades": json.loads(pd.read_csv(d / "trades.csv").to_json(orient="records"))
        if (d / "trades.csv").exists() and (d / "trades.csv").stat().st_size > 60
        else [],
        "jail": __import__("fund.degen_jail", fromlist=["summary"]).summary(),
        "events": __import__("fund.degen_jail", fromlist=["events"]).events()[-30:],
        "lives": json.loads((d / "lives.json").read_text()) if (d / "lives.json").exists() else [],
        "strategy": strategy(),
        "health": json.loads((d / "health.json").read_text()) if (d / "health.json").exists() else None,
        "weekly": (
            json.loads(sorted((d / "weekly").glob("*.json"))[-1].read_text())
            if (d / "weekly").exists() and list((d / "weekly").glob("*.json"))
            else None
        ),
    }
    for who in (out["state"], *out["jail"]):  # lines are saved when he arrives; show the current ones (display only)
        now, me = make(who.get("life")), who.get("persona")
        if me and me.get("name") == now["name"]:
            me["lines"] = now["lines"]
    return out


def _prices(n: int = 420) -> dict:
    """Dividend-adjusted daily OHLC (last n bars) for SPY, holdings, pending and watchlist names.
    Adjusted prices equal real prices at the latest bar, so stops and fills line up today."""
    from . import data as D

    tickers = {C.BENCHMARK}
    for f in ("portfolio.csv", "pending_orders.csv", "watchlist.csv"):
        tickers |= {r["ticker"] for r in _csv(f) if r.get("ticker")}
    out = {}
    for t in sorted(tickers):
        df = D.load(t)
        if df is None or df.empty:
            continue
        a = D.adjusted(df).tail(n).round(2)
        out[t] = {
            "d": [i.strftime("%Y-%m-%d") for i in a.index],
            "o": a.Open.tolist(),
            "h": a.High.tolist(),
            "l": a.Low.tolist(),
            "c": a.Close.tolist(),
            "last_raw": round(float(df["Close"].iloc[-1]), 2),
        }
    return out


def _runs() -> dict:
    """Latest archived event log per kind (morning / evening / meeting / weekly)."""
    out, arch = {}, C.DATA / "events"
    for kind in ("morning", "evening", "meeting", "weekly"):
        files = sorted(arch.glob(f"*-{kind}.json")) if arch.exists() else []
        if files:
            out[kind] = json.loads(files[-1].read_text())
    return out


def _feeds() -> dict:
    """What each neighbour says about itself: town/feeds/<district id>.json. Untrusted text; the page escapes it."""
    out = {}
    for p in sorted((TOWN / "feeds").glob("*.json")):
        try:
            out[p.stem] = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as e:
            print(f"town/feeds/{p.name} skipped, not valid JSON: {e}", file=sys.stderr)
    return out


def _districts() -> dict:
    """The code of the town beyond our map: town/downtown.js if there is one, then town/districts/*.js in name order."""
    files = [TOWN / "downtown.js", *sorted((TOWN / "districts").glob("*.js"))]
    return {p.relative_to(C.ROOT).as_posix(): p.read_text(encoding="utf-8") for p in files if p.exists()}


def _art() -> dict:
    """town/art/*.png by file name, for the districts (TOWN.art.<name>)."""
    return {p.stem: _data_url(p) for p in sorted((TOWN / "art").glob("*.png"))}


def collect() -> dict:
    dec = C.DATA / "decisions.md"
    dec_text = dec.read_text() if dec.exists() else ""
    if dec_text.startswith("---"):
        dec_text = dec_text.split("---", 2)[2].lstrip()
    return {
        "built": C.now().replace(tzinfo=None).isoformat(timespec="seconds"),
        "cash": _json("cash.json", {}),
        "portfolio": _csv("portfolio.csv"),
        "pending": _csv("pending_orders.csv"),
        "trades": _csv("trades.csv"),
        "nav": _csv("nav.csv"),
        "watchlist": _csv("watchlist.csv"),
        "scorecard": _csv("scorecard.csv"),
        "events": _json("events.json", {"run": None, "events": []}),
        "runs": _runs(),
        "goals": _json("goals.json", {}),
        "memo": _latest_memo(),
        "decisions": dec_text,
        "degen": _degen(),
        "scanner": json.loads((C.DATA / "scanner" / "latest.json").read_text())
        if (C.DATA / "scanner" / "latest.json").exists()
        else None,
        "prices": _prices(),
        "patrol": _json("patrol.json", None),
        "crucible": {"ideas": _json("research/ideas.json", []), "rounds": _json("research/rounds.json", [])[-3:]},
        "lab": _lab(),  # Intelligence Division: data grades for the Archive's sign
        "chatter": __import__("fund.chatter", fromlist=["generate"]).generate(),
        "slippage_bps": C.SLIPPAGE_BPS,
        "config": {
            "name": C.NAME,
            "initials": "".join(w[0] for w in C.NAME.split())[:5].upper(),
            "sleeve": C.SLEEVE,
            "benchmark": C.BENCHMARK,
            "start": C.STARTING_CAPITAL,
            "degen_start": C.DEGEN_CAPITAL,
            "rules": {
                "risk": C.RISK_PER_TRADE,
                "max_pos": C.MAX_POSITION_PCT,
                "max_holdings": C.MAX_HOLDINGS,
                "min_cash": C.MIN_CASH_PCT,
                "atr_mult": C.ATR_MULT,
                "min_stop": C.MIN_STOP_PCT,
                "sleeve_gate": C.SLEEVE_TREND_GATE,
            },
        },
        "feeds": _feeds(),
    }


def _data_url(p: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()


def _js(x) -> str:
    """JSON that is safe inside a <script>: no text in it can close the tag."""
    return json.dumps(x, default=str).replace("<", "\\u003c")


def _lab() -> dict:
    q = _json("lab/quality.json", {})
    g = [s.get("grade") for s in (q.get("sets") or {}).values()]
    return {"A": g.count("A"), "B": g.count("B"), "C": g.count("C"), "checked": (q.get("checked_at") or "")[:10]}


def build() -> Path:
    parts = {
        "/*__DATA__*/ null": _js(collect()),
        "/*__DISTRICTS__*/ {}": _js(_districts()),
        "/*__ART__*/ {}": _js(_art()),
        # the town's own art, inlined so the page stays one file
        "__TOWN_MAP__": _data_url(ART / "map.png"),
        "__TOWN_SPRITES__": _data_url(ART / "sprites.png"),
        "__TOWN_DRONE__": _data_url(ART / "drone.png"),
        "__TOWN_CITIZENS__": _data_url(ART / "citizens.png"),
    }
    html = TEMPLATE.read_text(encoding="utf-8")
    assert all(html.count(k) == 1 for k in parts), "town_template.html lost a placeholder"
    # one pass, so a placeholder's name inside a memo or a feed stays text
    html = re.sub("|".join(map(re.escape, parts)), lambda m: parts[m[0]], html)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(html, encoding="utf-8")
    return OUT


if __name__ == "__main__":
    print(f"Wrote {build()}")
    sys.exit(0)
