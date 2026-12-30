"""Fund performance review: the numbers a manager judges the strategy on. Plain code, no AI.

  python -m fund.review            -> data/review.json + a printed summary

What it computes (from data/nav.csv and data/trades.csv only):
  * fund vs SPY: return, annualised Sharpe, max drawdown (since inception, this quarter, this month)
  * closed stock trades (FIFO per ticker, SPY sleeve excluded): count, win rate, average win / loss,
    payoff ratio, profit factor, expectancy per trade
  * early-review triggers (checked weekly):
      - fund drawdown from peak worse than SPY's by more than 10 percentage points
      - 5 losing closed stock trades in a row
      - the patrol is in ALERT
  * verdict readiness: a strategy verdict needs >= 20 closed stock trades AND >= 1 full quarter of history
  * echo meter: how often the Quant / Devil / Risk dissent, and whether dissent changes outcomes
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict, deque

import numpy as np
import pandas as pd

from . import config as C
from . import portfolio as P

MIN_TRADES, DD_GAP, LOSS_STREAK = 20, 0.10, 5
F_REVIEW = C.DATA / "review.json"


def _perf(nav: pd.DataFrame) -> dict | None:
    if len(nav) < 2:
        return None
    out = {"from": str(nav.date.iloc[0].date()), "to": str(nav.date.iloc[-1].date()), "days": int(len(nav))}
    for k, col in (("fund", "nav"), ("spy", "spy_nav")):
        s = nav[col].astype(float)
        r = s.pct_change().dropna()
        out[k] = {
            "return": round(float(s.iloc[-1] / s.iloc[0] - 1), 4),
            "sharpe": round(float(r.mean() / r.std() * np.sqrt(252)), 2) if len(r) > 5 and r.std() > 1e-9 else None,
            "vol": round(float(r.std() * np.sqrt(252)), 4) if len(r) > 1 else None,
            "max_drawdown": round(float((s / s.cummax() - 1).min()), 4),
        }
    return out


def periods(nav: pd.DataFrame) -> dict:
    """Fund vs SPY for the weekly review: last week, this month, since inception (base = last close before each)."""
    if nav.empty:
        return {}

    def since(start):
        before = nav[nav.date < start]
        return nav[nav.date >= before.date.iloc[-1]] if len(before) else nav

    last = nav.date.iloc[-1]
    return {
        "week": _perf(since(last - pd.Timedelta(days=6))),
        "month": _perf(since(last.replace(day=1))),
        "inception": _perf(nav),
    }


def closed_trades() -> list[dict]:
    p = C.DATA / "trades.csv"
    if not p.exists() or p.stat().st_size < 60:
        return []
    tr = pd.read_csv(p)
    from . import portfolio as P

    f = C.DATA / "corporate_actions.csv"
    acts = pd.read_csv(f) if f.exists() else pd.DataFrame(columns=P.COLS[P.F_ACTIONS])
    lots, out = defaultdict(deque), []
    for r in tr.itertuples():
        if r.ticker == C.SLEEVE:
            continue
        if r.side == "BUY":
            lots[r.ticker].append([float(r.shares), float(r.price), r.date])
            continue
        left = float(r.shares)
        while left > 1e-9 and lots[r.ticker]:
            lot = lots[r.ticker][0]
            k = P.split_ratio(acts, r.ticker, lot[2], r.date)  # one share bought then is k shares now
            entry = lot[1] / k
            q = min(left, lot[0] * k)
            out.append(
                {
                    "ticker": r.ticker,
                    "opened": lot[2],
                    "closed": r.date,
                    "shares": q,
                    "entry": round(entry, 4),
                    "exit": float(r.price),
                    "pnl": round(q * (float(r.price) - entry), 2),
                    "ret": round(float(r.price) / entry - 1, 4),
                    "reason": r.reason,
                }
            )
            lot[0] -= q / k
            left -= q
            if lot[0] <= 1e-9:
                lots[r.ticker].popleft()
    return out


def trade_stats(ts: list[dict]) -> dict:
    if not ts:
        return {"closed": 0}
    pn = np.array([t["pnl"] for t in ts])
    w, l = pn[pn > 0], pn[pn <= 0]
    streak = 0
    for t in reversed(ts):
        if t["pnl"] > 0:
            break
        streak += 1
    return {
        "closed": len(ts),
        "win_rate": round(float(len(w) / len(pn)), 3),
        "avg_win": round(float(w.mean()), 2) if len(w) else None,
        "avg_loss": round(float(l.mean()), 2) if len(l) else None,
        "payoff": round(float(w.mean() / -l.mean()), 2) if len(w) and len(l) and l.mean() < 0 else None,
        "profit_factor": round(float(w.sum() / -l.sum()), 2) if len(l) and l.sum() < 0 else None,
        "expectancy": round(float(pn.mean()), 2),
        "total_pnl": round(float(pn.sum()), 2),
        "losing_streak": streak,
    }


def echo(last_meetings: int = 10) -> dict:
    """Echo-chamber meter from data/scorecard.csv: do the reviewers ever disagree, and does it matter?
    Dissent = Quant FLAG/FAIL, Devil BEAR:HIGH/MEDIUM, Risk VETO. A pitch is 'unanimous' when nobody dissents."""
    p = C.DATA / "scorecard.csv"
    if not p.exists() or p.stat().st_size < 60:
        return {"pitches": 0, "note": "no meetings yet"}
    sc = pd.read_csv(p)
    pitches = sc[sc.role == "research-analyst"][["date", "ticker"]].drop_duplicates()
    dates = sorted(pitches.date.unique())[-last_meetings:]
    pitches = pitches[pitches.date.isin(dates)]
    call = lambda role, d, t: next(
        iter(sc[(sc.role == role) & (sc.date == d) & (sc.ticker == t)].call.astype(str).str.upper()), ""
    )
    dis = {"quant": 0, "devil": 0, "risk": 0}
    unanimous = changed = 0
    devil_hi = devil_hi_passed = 0
    for r in pitches.itertuples():
        q, dv, rk, cio = (
            call("quant-analyst", r.date, r.ticker),
            call("devils-advocate", r.date, r.ticker),
            call("risk-manager", r.date, r.ticker),
            call("cio", r.date, r.ticker),
        )
        dq, dd, dr = q in ("FLAG", "FAIL"), dv in ("BEAR:HIGH", "BEAR:MEDIUM"), rk == "VETO"
        dis["quant"] += dq
        dis["devil"] += dd
        dis["risk"] += dr
        unanimous += not (dq or dd or dr)
        changed += (dq or dd or dr) and cio in ("PASS", "")
        devil_hi += dd
        devil_hi_passed += dd and cio in ("PASS", "")
    n = len(pitches)
    out = {
        "meetings": len(dates),
        "pitches": n,
        "dissent_rate": {k: round(v / n, 2) for k, v in dis.items()} if n else {},
        "unanimous_rate": round(unanimous / n, 2) if n else None,
        "dissent_changed_outcome": changed,
        "devil_bear_high_or_medium": devil_hi,
        "of_which_passed": devil_hi_passed,
    }
    warn = []
    if n >= 5 and out["unanimous_rate"] > 0.8:
        warn.append(f"{out['unanimous_rate']:.0%} of pitches were unanimous: reviewers may be echoing each other")
    if n >= 5 and dis["devil"] == 0:
        warn.append("the Devil's Advocate hasn't objected strongly to any pitch: he may have become a yes-man")
    out["warnings"] = warn
    return out


def review() -> dict:
    nav = pd.read_csv(C.DATA / "nav.csv", parse_dates=["date"]) if (C.DATA / "nav.csv").exists() else pd.DataFrame()
    ts = closed_trades()
    st = trade_stats(ts)
    rep = {"since_inception": _perf(nav) if len(nav) else None, "trades": st}
    if len(nav):
        last = nav.date.iloc[-1]
        q0 = pd.Timestamp(year=last.year, month=3 * ((last.month - 1) // 3) + 1, day=1)
        rep["this_quarter"] = _perf(nav[nav.date >= q0])
        rep["this_month"] = _perf(nav[nav.date >= last.replace(day=1)])
    trig = []
    si = rep.get("since_inception")
    if si and si["fund"]["max_drawdown"] < si["spy"]["max_drawdown"] - DD_GAP:
        trig.append(
            f"fund drawdown {si['fund']['max_drawdown']:.1%} is more than {DD_GAP:.0%} worse than SPY's {si['spy']['max_drawdown']:.1%}"
        )
    if st.get("losing_streak", 0) >= LOSS_STREAK:
        trig.append(f"{st['losing_streak']} losing stock trades in a row")
    pr = C.DATA / "patrol.json"
    if pr.exists() and json.loads(pr.read_text()).get("status") == "alert":
        trig.append("patrol is in ALERT")
    full_q = bool(si) and si["days"] >= 63
    rep["early_review"] = trig
    rep["echo"] = echo()
    rep["verdict_ready"] = st["closed"] >= MIN_TRADES and full_q
    rep["verdict_note"] = (
        "enough history for a strategy verdict"
        if rep["verdict_ready"]
        else f"too early for a strategy verdict: {st['closed']}/{MIN_TRADES} closed stock trades, "
        f"{si['days'] if si else 0}/63 trading days. Report only."
    )
    F_REVIEW.write_text(json.dumps(rep, indent=2, default=str))
    return rep


if __name__ == "__main__":
    if "--periods" in sys.argv:  # weekly review: one table instead of ad-hoc pandas
        pct = lambda v: "n/a" if v is None else f"{v:+.2%}"
        for name, p in periods(P.nav()).items():
            if p:
                print(
                    f"{name:9} {p['from']}..{p['to']}: "
                    + " | ".join(
                        f"{k} {pct(p[k]['return'])} vol {pct(p[k]['vol'])} Sharpe {p[k]['sharpe']} max dd {pct(p[k]['max_drawdown'])}"
                        for k in ("fund", "spy")
                    )
                )
        sys.exit(0)
    r = review()
    si, st = r.get("since_inception"), r["trades"]
    if si:
        print(
            f"Since {si['from']}: fund {si['fund']['return']:+.2%} (Sharpe {si['fund']['sharpe']}, max dd {si['fund']['max_drawdown']:.1%}) "
            f"vs SPY {si['spy']['return']:+.2%} (Sharpe {si['spy']['sharpe']}, max dd {si['spy']['max_drawdown']:.1%})"
        )
    else:
        print("Not enough NAV history yet (need 2+ days).")
    print(
        f"Closed stock trades: {st['closed']}"
        + (
            f" | win {st['win_rate']:.0%} | payoff {st['payoff']} | profit factor "
            f"{st['profit_factor']} | expectancy ${st['expectancy']}"
            if st["closed"]
            else ""
        )
    )
    print("Early review:", "; ".join(r["early_review"]) or "none")
    print(r["verdict_note"])
    e = r["echo"]
    if e.get("pitches"):
        print(
            f"Echo meter (last {e['meetings']} meetings, {e['pitches']} pitches): unanimous {e['unanimous_rate']:.0%} | dissent "
            + ", ".join(f"{k} {v:.0%}" for k, v in e["dissent_rate"].items())
            + f" | dissent changed {e['dissent_changed_outcome']} outcomes"
            + ("".join(f"\n  WARNING: {w}" for w in e["warnings"]))
        )
    sys.exit(0)
