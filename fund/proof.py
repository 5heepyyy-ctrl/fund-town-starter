"""The Lab's proof standard (Intelligence Division, stage 2). Plain code, no AI.

Runs a Degen strategy through the same engine as the live Degen (fund.research.sim) on every A-grade source in the
Archive, and reports what a single backtest can't:
  - every source:   the result on each independent price source (an edge must hold on all of them)
  - walk-forward:   quarter by quarter, so one lucky stretch can't carry the total
  - confidence:     a bootstrap range from resampling the trades (2,000 draws)
  - regimes:        which market conditions it wins and loses in (BTC trend x volatility)
  - stress:         double fees and slippage

    from fund import proof
    rep = proof.prove(strategy, "2024-03-01")      # dict
    proof.note(rep, "Title", intro)              # Research note
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import archive as A
from . import config as C
from . import degen_live as L
from . import research as R

COINS = [f"{c}-USD" for c in A.COINS]


def sources(interval: str = "1h", grades=("A",)) -> dict[str, dict[str, pd.DataFrame]]:
    """{source: {coin: OHLC frame}} for every source whose five coins all pass the Verification desk."""
    cat = A.catalog()
    qp = A.LAB / "quality.json"
    q = json.loads(qp.read_text())["sets"] if qp.exists() else {}
    out = {}
    for src in sorted({e["source"] for e in cat.values() if e["domain"] == "crypto"}):
        keys = [f"crypto/{src}/{c}_{interval}" for c in A.COINS]
        if all(k in cat and q.get(k, {}).get("grade") in grades for k in keys):
            H = {}
            for c, k in zip(COINS, keys):
                df = A._load(C.ROOT / cat[k]["path"])[["open", "high", "low", "close"]]
                df.columns = ["Open", "High", "Low", "Close"]
                H[c] = df
            out[src] = H
    return out


def regimes(H: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Daily BTC regime: trend (above/below its 50-day average) x volatility (30-day vol above/below its 1-year median)."""
    d = H["BTC-USD"]["Close"].resample("1D").last().dropna()
    trend = np.where(d > d.rolling(50).mean(), "bull", "bear")
    vol = d.pct_change().rolling(30).std()
    wild = np.where(vol > vol.rolling(365, min_periods=90).median(), "wild", "calm")
    return pd.DataFrame({"trend": trend, "vol": wild}, index=d.index).iloc[50:]


def _stats(pnls: list[float]) -> dict:
    p = np.array(pnls) if pnls else np.array([0.0])
    wins = p[p > 0]
    return {"trades": len(pnls), "pnl": float(p.sum()), "win_rate": float(len(wins) / len(pnls)) if pnls else None}


def bootstrap(pnls: list[float], n: int = 2000, seed: int = 7) -> tuple[float, float]:
    """5th-95th percentile of total P&L (as % of the start) when the same trades are drawn again at random."""
    if len(pnls) < 5:
        return (float("nan"), float("nan"))
    rng, p = np.random.default_rng(seed), np.array(pnls)
    tot = rng.choice(p, size=(n, len(p)), replace=True).sum(axis=1) / L.START
    return float(np.percentile(tot, 5)), float(np.percentile(tot, 95))


def stressed(H, strat, lo, hi):
    keep = (L.FEE, L.FEE_MAKER, L.SLIP)
    L.FEE, L.FEE_MAKER, L.SLIP = 2 * L.FEE, 2 * L.FEE_MAKER, 2 * L.SLIP
    try:
        return R.sim(H, strat, lo, hi)
    finally:
        L.FEE, L.FEE_MAKER, L.SLIP = keep


def prove(strat: dict, lo: str, hi: str | None = None, data: dict | None = None) -> dict:
    data = data or sources()
    rep = {"strategy": strat, "lo": lo, "hi": hi, "sources": {}}
    for src, H in data.items():
        start = max(pd.Timestamp(lo), max(df.index.min() for df in H.values()) + pd.Timedelta(hours=80))
        r = R.sim(H, strat, str(start), hi)
        t = pd.DataFrame(r["tlog"], columns=["time", "coin", "pnl"])
        out = {
            "from": str(start)[:10],
            "total": r["final"] / L.START - 1,
            "trades": r["trades"],
            "win_rate": r["win_rate"],
            "rr": r["rr"],
            "max_dd": r["max_dd"],
            "ci": bootstrap(list(t.pnl)),
        }
        if len(t):
            q = t.groupby(t.time.dt.to_period("Q")).pnl.agg(["sum", "count"])
            out["quarters"] = {str(k): (float(v["sum"]) / L.START, int(v["count"])) for k, v in q.iterrows()}
            reg = regimes(H)
            t["regime"] = [
                " / ".join(reg.loc[: x.normalize()].iloc[-1]) if len(reg.loc[: x.normalize()]) else "n/a"
                for x in t.time
            ]
            out["regimes"] = {k: _stats(list(g.pnl)) for k, g in t.groupby("regime")}
        s = stressed(H, strat, str(start), hi)
        out["stress"] = s["final"] / L.START - 1
        rep["sources"][src] = out
    rep["holds_everywhere"] = all(v["total"] > 0 for v in rep["sources"].values()) if rep["sources"] else False
    return rep


def note(rep: dict, title: str, intro: list[str]) -> str:
    pct = lambda x: "-" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:+.1%}"
    S = rep["sources"]
    L_ = [
        "---",
        "type: research",
        "tags: [research, study, proof]",
        "cssclasses: [fund-research]",
        f"updated: {C.today()}",
        "---",
        f"# {title}",
        "",
        "> [!info] Intelligence Division, the Lab's proof standard (`fund/proof.py`). Same engine and costs as the live Degen.",
        *[f"> {x}" for x in intro],
        "",
        "## Every source",
        "",
        "| Source | From | Total | 90% confidence | Trades | Win | R:R | Max drawdown | Double costs |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for k, v in S.items():
        L_.append(
            f"| {k} | {v['from']} | **{pct(v['total'])}** | {pct(v['ci'][0])} to {pct(v['ci'][1])} | {v['trades']} | "
            f"{pct(v['win_rate'])[1:] if v['win_rate'] else '-'} | {('1:%.2f' % v['rr']) if v['rr'] else '-'} | {pct(v['max_dd'])} | {pct(v['stress'])} |"
        )
    L_ += [
        "",
        f"**Holds on every source:** {'✅ yes' if rep['holds_everywhere'] else '❌ no'}",
        "",
        "## Quarter by quarter (P&L as % of the start)",
        "",
    ]
    qs = sorted({q for v in S.values() for q in v.get("quarters", {})})
    L_ += ["| Quarter | " + " | ".join(S) + " |", "|---|" + "---|" * len(S)]
    for q in qs:
        L_.append(
            f"| {q} | "
            + " | ".join(
                f"{pct(v['quarters'][q][0])} ({v['quarters'][q][1]})" if q in v.get("quarters", {}) else "-"
                for v in S.values()
            )
            + " |"
        )
    L_ += ["", "## By market regime (BTC trend / volatility)", ""]
    regs = sorted({r for v in S.values() for r in v.get("regimes", {})})
    L_ += ["| Regime | " + " | ".join(S) + " |", "|---|" + "---|" * len(S)]
    for g in regs:
        L_.append(
            f"| {g} | "
            + " | ".join(
                f"{pct(v['regimes'][g]['pnl'] / L.START)} ({v['regimes'][g]['trades']} trades, win {v['regimes'][g]['win_rate']:.0%})"
                if g in v.get("regimes", {})
                else "-"
                for v in S.values()
            )
            + " |"
        )
    out = C.ROOT / "Research" / f"{title}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(L_) + "\n", encoding="utf-8")
    return str(out)
