"""Intelligence Division, stage 3: surveillance, dossiers and the daily Intel brief. Plain code, no AI.

    python -m fund.intel brief         Research/Intel Brief.md (daily, free)
    python -m fund.intel dossiers      Research/Dossiers/*.md: one per live strategy and per coin
    python -m fund.intel surveil       re-prove every live strategy on fresh data (monthly; --force to run now)

Surveillance never changes trading: it flags drift between what a strategy was approved on and what the proof
standard says now, for the owner to look at.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import archive as A
from . import config as C
from . import degen as DG

RES = C.ROOT / "Research"
DOSS = RES / "Dossiers"
SURV = A.LAB / "surveillance.json"
STRAT_KEYS = ("name", "lev", "stop_pct", "tp_pct", "dip", "hold", "look", "min_move", "trend")
FRONT = lambda title, tags: [
    "---",
    "type: research",
    f"tags: [research, {tags}, auto]",
    "cssclasses: [fund-research]",
    f"updated: {C.today()}",
    "---",
    f"# {title}",
    "",
]


money = lambda p: f"${p:,.0f}" if p >= 1000 else f"${p:,.4g}"


def _set(key: str) -> pd.DataFrame:
    e = A.catalog().get(key)
    return A._load(C.ROOT / e["path"]) if e and e.get("path") else pd.DataFrame()


def _q() -> dict:
    p = A.LAB / "quality.json"
    return json.loads(p.read_text()) if p.exists() else {"sets": {}}


# ---------------------------------------------------------------- surveillance
def surveil(force: bool = False) -> dict:
    last = json.loads(SURV.read_text()) if SURV.exists() else {}
    if not force and last.get("at") and pd.Timestamp.now(tz="UTC") - pd.Timestamp(last["at"]) < pd.Timedelta(days=28):
        print(
            f"Surveillance: last run {last['at'][:10]}, next due in {28 - (pd.Timestamp.now(tz='UTC') - pd.Timestamp(last['at'])).days} days"
        )
        return last
    from . import proof

    s = DG.strategy()
    strat = {k: s[k] for k in STRAT_KEYS if k in s}
    since = (pd.Timestamp.now() - pd.Timedelta(days=90)).strftime("%Y-%m-%d")
    data = proof.sources()
    if not data:
        print("Surveillance: no A-grade price source yet. Run fund.archive update, then fund.verify.")
        return last
    full, recent = proof.prove(strat, "2024-03-01", data=data), proof.prove(strat, since, data=data)
    flags = []
    for src, v in full["sources"].items():
        if v["total"] < 0:
            flags.append(
                f"Degen {strat['name']}: {v['total']:+.1%} on {src} since {v['from']} (approved on: {s.get('reason', '?')[:80]})"
            )
    for src, v in recent["sources"].items():
        if v["total"] < 0:
            flags.append(f"Degen {strat['name']}: {v['total']:+.1%} on {src} over the last 90 days")
    out = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "strategy": strat,
        "flags": flags,
        "full": {k: {"total": v["total"], "ci": v["ci"], "trades": v["trades"]} for k, v in full["sources"].items()},
        "recent": {
            k: {"total": v["total"], "ci": v["ci"], "trades": v["trades"]} for k, v in recent["sources"].items()
        },
    }
    SURV.write_text(json.dumps(out, indent=1))
    proof.note(
        full,
        "Surveillance - Degen strategy",
        [
            f"Monthly re-proof of the Degen's live rule ({strat['name']}) on every A-grade source since March 2024.",
            f"Flags: {len(flags)}. Research only: the owner decides on any change.",
        ],
    )
    print(f"Surveillance: {len(flags)} flags")
    return out


# ---------------------------------------------------------------- market picture
def regime_now() -> dict:
    btc = _set("crypto/binance/BTC_1h")
    if not len(btc):
        return {}
    d = btc["close"].resample("1D").last().dropna()
    ma, vol = d.rolling(50).mean(), d.pct_change().rolling(30).std()
    med = vol.rolling(365, min_periods=90).median()
    return {
        "btc": float(d.iloc[-1]),
        "trend": "bull" if d.iloc[-1] > ma.iloc[-1] else "bear",
        "vol": "wild" if vol.iloc[-1] > med.iloc[-1] else "calm",
        "ma50": float(ma.iloc[-1]),
        "vol30": float(vol.iloc[-1] * np.sqrt(365)),
    }


def coin_line(c: str) -> dict:
    df = _set(f"crypto/binance/{c}_1h")
    if not len(df):
        return {}
    x = df["close"]
    ch = lambda h: float(x.iloc[-1] / x.iloc[-1 - h] - 1) if len(x) > h else None
    r1 = x.pct_change()
    return {
        "price": float(x.iloc[-1]),
        "24h": ch(24),
        "7d": ch(24 * 7),
        "30d": ch(24 * 30),
        "worst_hour_7d": float(r1.tail(24 * 7).min()),
        "dips_2pct_30d": int((r1.tail(24 * 30) <= -0.02).sum()),
        "vol30": float(r1.tail(24 * 30).std() * np.sqrt(24 * 365)),
    }


def last_value(key: str, col: str):
    df = _set(key)
    return (
        (float(df[col].dropna().iloc[-1]), str(df[col].dropna().index[-1])[:10])
        if len(df) and col in df
        else (None, None)
    )


# ---------------------------------------------------------------- dossiers
def dossiers() -> None:
    DOSS.mkdir(parents=True, exist_ok=True)
    q = _q()["sets"]
    pct = lambda v: "-" if v is None else f"{v:+.1%}"
    for c in A.COINS:
        k = coin_line(c)
        if not k:
            continue
        L = FRONT(f"{c} (coin dossier)", "dossier")
        L += [
            "> [!info] Written by code (`fund.intel dossiers`). Everything the Archive knows about this coin.",
            "",
            f"**Price** {money(k['price'])} · 24h {pct(k['24h'])} · 7d {pct(k['7d'])} · 30d {pct(k['30d'])}",
            f"**Volatility** {k['vol30']:.0%} a year (30-day) · worst hour this week {pct(k['worst_hour_7d'])} · "
            f"hours that fell 2%+ in 30 days: **{k['dips_2pct_30d']}** (the Degen's buy signal)",
            "",
            "## Sources",
            "",
            "| Data set | Grade | Rows | From | Swing vs Binance |",
            "|---|---|---|---|---|",
        ]
        for key, s in sorted(q.items()):
            if key.startswith("crypto/") and key.split("/")[2].startswith(c + "_"):
                L.append(
                    f"| {key[7:]} | **{s['grade']}** | {s.get('rows', 0):,} | {str(s.get('first'))[:10]} | "
                    f"{('%.2f×' % s['swing_vs_binance']) if 'swing_vs_binance' in s else 'reference' if '/binance/' in key else '-'} |"
                )
        fb = _set(f"funding/binance/{c}")
        if len(fb):
            L += [
                "",
                f"**Funding (Binance, 8h):** last {fb['rate'].iloc[-1]:+.4%}, 30-day average {fb['rate'].tail(90).mean():+.4%}",
            ]
        (DOSS / f"{c}.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    s, sv = DG.strategy(), (json.loads(SURV.read_text()) if SURV.exists() else {})
    L = FRONT(f"Strategy - Degen {s.get('name')}", "dossier")
    L += [
        "> [!info] Written by code. The Degen's live rule: what it is, what it was approved on, what the proof says now.",
        "",
        "**Rule:** " + ", ".join(f"{k} {s[k]}" for k in STRAT_KEYS if s.get(k) is not None),
        f"**Set by:** {s.get('set_by', 'the starting default')}" + (f" on {s['set_on']}" if s.get("set_on") else ""),
        f"**Approved on:** {s.get('reason', '-')}",
        "",
    ]
    if sv:
        L += [
            f"## Proof (surveillance {sv['at'][:10]})",
            "",
            "| Source | Since Mar 2024 | 90% range | Last 90 days |",
            "|---|---|---|---|",
        ]
        for src, v in sv["full"].items():
            r = sv["recent"].get(src, {})
            L.append(
                f"| {src} | **{pct(v['total'])}** | {pct(v['ci'][0])} to {pct(v['ci'][1])} | {pct(r.get('total'))} |"
            )
        if sv["flags"]:
            L += ["", "> [!danger] 🔴 Flags for the owner to look at", *[f"> - {f}" for f in sv["flags"]]]
    L += [
        "",
        "See [[Research/Surveillance - Degen strategy]].",
    ]
    (DOSS / f"Strategy - Degen {s.get('name')}.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"Dossiers: {len(A.COINS) + 1} notes in Research/Dossiers")


# ---------------------------------------------------------------- the daily brief
def brief() -> None:
    q = _q()
    g = [s["grade"] for s in q["sets"].values()]
    quar = sum(1 for _ in (A.LAB / "quarantine").glob("*.csv")) if (A.LAB / "quarantine").exists() else 0
    errs = [k for k, s in q["sets"].items() if s.get("last_error")]
    rg, pct = regime_now(), (lambda v: "-" if v is None else f"{v:+.1%}")
    vix, vd = last_value("macro/cboe/VIX", "close")
    y10, yd = last_value("macro/treasury/yields", "y10")
    y2, _ = last_value("macro/treasury/yields", "y2")
    fng, fd = last_value("macro/alternative.me/fear_greed", "value")
    sv = json.loads(SURV.read_text()) if SURV.exists() else {}
    dg = json.loads((C.DATA / "degen" / "state.json").read_text()) if (C.DATA / "degen" / "state.json").exists() else {}
    L = FRONT("Intel Brief", "brief")
    L += [
        f"> [!info] {C.now():%A %d %B %Y, %H:%M %Z} · written by code (`fund.intel brief`), no AI",
        "",
        "## Market",
        "",
    ]
    if rg:
        L.append(
            f"- **Bitcoin** ${rg['btc']:,.0f}: **{rg['trend']}** (vs its 50-day average ${rg['ma50']:,.0f}), **{rg['vol']}** "
            f"({rg['vol30']:.0%} annual volatility)"
        )
    if vix is not None:
        L.append(
            f"- **VIX** {vix:.1f} ({vd}) · **10-year** {y10:.2f}% · **2-year** {y2:.2f}% · curve {y10 - y2:+.2f} pts ({yd})"
        )
    if fng is not None:
        mood = (
            "extreme fear"
            if fng < 25
            else "fear"
            if fng < 45
            else "neutral"
            if fng < 55
            else "greed"
            if fng < 75
            else "extreme greed"
        )
        L.append(f"- **Crypto Fear & Greed** {fng:.0f} ({mood}, {fd})")
    L += ["", "| Coin | Price | 24h | 7d | 30d | 2%+ drops in 30 days |", "|---|---|---|---|---|---|"]
    for c in A.COINS:
        k = coin_line(c)
        if k:
            L.append(
                f"| [[Research/Dossiers/{c}\\|{c}]] | {money(k['price'])} | {pct(k['24h'])} | {pct(k['7d'])} | {pct(k['30d'])} | {k['dips_2pct_30d']} |"
            )
    L += ["", "## Degen", ""]
    if dg:
        L.append(
            f"- Life {dg.get('life')} · {dg.get('status')} · open positions: {len(dg.get('positions', {}))} · "
            f"see [[Research/Dossiers/Strategy - Degen {DG.strategy().get('name')}]]"
        )
    if sv.get("flags"):
        L += ["", "> [!danger] 🔴 Surveillance flags (for the owner to look at)", *[f"> - {f}" for f in sv["flags"]]]
    elif sv:
        L += ["", "> [!success] ✅ Surveillance: no flags"]
    L += [
        "",
        "## Data health",
        "",
        f"- {len(g)} data sets: **{g.count('A')} A · {g.count('B')} B · {g.count('C')} C** · quarantine files: {quar} · "
        f"[[Research/Data Lab]] · [[Research/Data Audit]]",
    ]
    if errs:
        L.append(f"- ⚠️ fetch problems: {', '.join(errs)}")
    rs = sorted(RES.glob("R0*.md"))[-3:] + sorted(RES.glob("S0*.md"))[-3:]
    L += ["", "## Latest research", ""] + [f"- [[Research/{p.stem}]]" for p in rs]
    RES.mkdir(exist_ok=True)
    (RES / "Intel Brief.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("Intel brief -> Research/Intel Brief.md")


if __name__ == "__main__":
    cmd = (sys.argv[1:] or ["brief"])[0]
    if cmd == "surveil":
        surveil("--force" in sys.argv)
    elif cmd == "dossiers":
        dossiers()
    else:
        brief()
