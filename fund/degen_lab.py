"""Degen Alley strategy lab: plain code, zero AI tokens.

1. analyze_trades(): after every closed trade, write a short analysis note
   (entry/exit, hold time, P&L, fees, why it closed) to data/degen/trade_notes.json.
2. make_options(): when he dies, build 3 plans by changing the current strategy's settings,
   backtest each on the last 14 days of hourly data, score two bars (Risk, Reward), and
   recommend one, plus D: the Crucible's pick (fund.research.degen_pick), if it has one.
   The owner picks A/B/C/D on the degen page; if nobody picks by the deadline
   (23:59 in the town's time zone), the recommended plan starts automatically.

Every plan keeps the 1:3 rule: take-profit = 3 x stop (no stop given -> 2% stop, 6% target).
The recommendation prefers plans that survived the test AND traded at least 5 times, then reward vs risk.

Strategy settings (all optional except name):
  name      chase | trend | dip | hodl
  lev       1-5 (leverage)
  stop_pct  None or 0.03-0.5 (stop-loss below entry)
  look      hours of history the signal uses (chase: 1-6, trend: 12-72)
  dip       the drop that counts as a dip for `dip` (e.g. 0.01 = 1%)
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pandas as pd

from . import config as C
from . import degen as DG

DIR = DG.DIR
F_NOTES, F_OPTIONS = DIR / "trade_notes.json", DIR / "options.json"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------- per-trade analysis
def analyze_trades() -> list[dict]:
    """Match each closing row (SELL / COVER / STOP / LIQUIDATED) to its BUY or SHORT and write a note. Idempotent."""
    p = DIR / "trades.csv"
    if not p.exists() or p.stat().st_size < 60:
        return []
    tr = pd.read_csv(p)
    notes = json.loads(F_NOTES.read_text()) if F_NOTES.exists() else []
    done = {n["closed_at"] + n["coin"] for n in notes}
    opened = {}
    for r in tr.itertuples():
        if r.side in ("BUY", "SHORT"):
            opened[(r.life, r.coin)] = r
            continue
        b = opened.pop((r.life, r.coin), None)
        if b is None or (str(r.time) + r.coin) in done:
            continue
        hours = (pd.Timestamp(r.time) - pd.Timestamp(b.time)).total_seconds() / 3600
        lev = float(str(b.note).rsplit("(", 1)[-1].rstrip("x)")) if "x)" in str(b.note) else 1.0
        move = (r.price / b.price - 1) * (-1 if b.side == "SHORT" else 1)  # a short earns when price falls
        pnl_pct = (-1.0 if r.side == "LIQUIDATED" else move * lev) - (b.fee + r.fee) / (b.qty * b.price / lev)
        cause = {"LIQUIDATED": "liquidated", "STOP": "stop-loss"}.get(r.side, "signal changed: " + str(r.note))
        notes.append(
            {
                "closed_at": str(r.time),
                "coin": r.coin,
                "life": int(r.life),
                "opened_at": str(b.time),
                "hours_held": round(hours, 1),
                "entry": float(b.price),
                "exit": float(r.price),
                "price_move": round(move, 4),
                "leverage": lev,
                "pnl_on_margin": round(pnl_pct, 4),
                "fees": round(float(b.fee + r.fee), 2),
                "why_closed": cause,
                "verdict": "win" if pnl_pct > 0 else "loss",
            }
        )
    F_NOTES.write_text(json.dumps(notes, indent=2))
    return notes


# ---------------------------------------------------------------- A/B/C/D plans
def _bars(res: dict) -> dict:
    """Two simple 0-100 bars. Risk: worst drop (and dying) in the test. Reward: return in the test."""
    ret = res["final"] / C.DEGEN_CAPITAL - 1
    dd = abs(res.get("max_dd", -1.0 if res["dead"] else 0.0))
    risk = 100 if res["dead"] else min(100, round(dd / 0.5 * 100))
    reward = max(0, min(100, round(50 + ret / 0.25 * 50)))
    return {
        "risk": risk,
        "reward": reward,
        "test_return": round(ret, 4),
        "test_max_drop": round(-dd, 4),
        "test_trades": res["trades"],
        "died_in_test": res["dead"],
    }


def _variants(cur: dict) -> list[tuple[str, str, dict]]:
    name, lev, stop = cur.get("name", "chase"), float(cur.get("lev", 3)), cur.get("stop_pct")
    look = cur.get("look", 1 if name == "chase" else 24)
    safer = {**cur, "lev": max(1.0, lev - 1), "stop_pct": min(stop, 0.05) if stop else 0.05}
    if name in ("chase", "trend"):  # only these two use a look-back window
        safer["look"] = min(6, look * 2) if name == "chase" else min(72, look + 24)
    tuned = []  # same idea, different settings
    if name == "chase":
        tuned = [
            {**cur, "look": L, "min_move": m, "lev": l}
            for L in (2, 3, 6)
            for m in (0.0, 0.003)
            for l in (lev, max(1.0, lev - 1))
        ]
    elif name == "trend":
        tuned = [{**cur, "look": L, "lev": l} for L in (12, 48, 72) for l in (lev, max(1.0, lev - 1))]
    elif name == "dip13":
        tuned = [
            {**cur, "dip": d, "stop_pct": s, "lev": l}
            for d in (0.02, 0.025, 0.03)
            for s in (0.01, 0.015)
            for l in (lev, max(1.0, lev - 1))
        ]
    elif name == "trenddip":
        tuned = [
            {**cur, "dip": d, "tp_pct": tp, "lev": l}
            for d in (0.02, 0.03)
            for tp in (0.015, 0.02, 0.03)
            for l in (lev, max(1.0, lev - 1))
        ]
    elif name == "dip":
        tuned = [{**cur, "dip": d, "lev": l} for d in (0.015, 0.02, 0.03) for l in (lev, max(1.0, lev - 1))]
    else:
        tuned = [{**cur, "lev": l} for l in (1.0, 2.0)]
    switch = [
        {
            "name": n,
            "lev": l,
            "stop_pct": s,
            **({"look": 24} if n == "trend" else {}),
            **({"dip": 0.02, "hold": 48, "trend": 1200} if n == "trenddip" else {}),
            **({"dip": 0.02, "hold": 48} if n == "dip13" else {}),
        }
        for n in sorted(DG.MENU - {name})
        for l in (1.0, min(lev, 2.0))
        for s in (0.01, 0.02)
    ]
    return [
        ("A", "Safer: same idea, less leverage, tighter stop, slower signal", [safer]),
        ("B", "Tuned: same idea, re-tuned settings (best of a small grid)", tuned),
        ("C", "Switch: a different strategy (best of the menu)", switch),
    ]


def make_options(H: dict, dead: dict, cause: str, life: int) -> dict:
    from .degen_live import sim

    start = _now() - timedelta(days=14)
    if cause == "liquidated":  # never offer more leverage after a liquidation
        cap = max(1.0, float(dead.get("lev", 3)) - 1)
    else:
        cap = 5.0
    from .degen_jail import retired_keys, strat_key

    retired = retired_keys()  # the handbook: never offer a strategy that failed
    opts = []
    for label, idea, cands in _variants(dead):
        normal = []
        for c in cands:
            c = {**c, "lev": min(float(c.get("lev", 1)), cap)}
            stop = float(c.get("stop_pct") or 0.02)  # every plan is 1:3
            c["stop_pct"], c["tp_pct"] = stop, round(3 * stop, 4)
            normal.append(c)
        fresh_ = [c for c in normal if strat_key(c) not in retired]
        if not fresh_:  # every candidate already failed: leave this plan out
            continue
        scored = [(c, sim(H, c, start)) for c in fresh_]
        alive = [x for x in scored if not x[1]["dead"]] or scored
        c, r = max(alive, key=lambda x: x[1]["final"] + C.DEGEN_CAPITAL * x[1].get("max_dd", -1) * 0.5)
        opts.append(
            {
                "label": label,
                "idea": idea,
                "strategy": {
                    k: v
                    for k, v in c.items()
                    if k in ("name", "lev", "stop_pct", "look", "dip", "min_move", "trend", "tp_pct", "hold")
                },
                **_bars(r),
            }
        )
    # D: the Crucible's pick. Same test window and 1:3 rule; he doesn't have to take it.
    from .research import degen_pick

    cp = degen_pick()
    if cp and strat_key({**cp["strategy"], "lev": min(float(cp["strategy"].get("lev", 1)), cap)}) in retired:
        cp = None  # the Crucible's pick already failed live
    if cp:
        c = {**cp["strategy"], "lev": min(float(cp["strategy"].get("lev", 1)), cap)}
        stop = float(c.get("stop_pct") or 0.02)
        c["stop_pct"], c["tp_pct"] = stop, round(3 * stop, 4)
        opts.append(
            {
                "label": "D",
                "idea": cp["why"],
                "crucible_id": cp["id"],
                "crucible_passed": cp["passed"],
                "strategy": {
                    k: v
                    for k, v in c.items()
                    if k in ("name", "lev", "stop_pct", "look", "dip", "min_move", "trend", "tp_pct", "hold")
                },
                **_bars(sim(H, c, start)),
            }
        )
    # a plan that barely traded in the test can't be recommended over one that did
    best = max(opts, key=lambda o: (not o["died_in_test"], o["test_trades"] >= 5, o["reward"] - 0.6 * o["risk"]))
    deadline = C.now().replace(hour=23, minute=59, second=0, microsecond=0)
    doc = {
        "created": _now().isoformat(timespec="minutes"),
        "after_life": life,
        "cause": cause,
        "dead_strategy": dead,
        "options": opts,
        "recommended": best["label"],
        "deadline": deadline.isoformat(timespec="minutes"),
        "picked": None,
        "picked_by": None,
        "test_window": f"last 14 days, hourly bars, ${C.DEGEN_CAPITAL:,.0f} start",
    }
    F_OPTIONS.write_text(json.dumps(doc, indent=2))
    return doc


def pending() -> dict | None:
    if not F_OPTIONS.exists():
        return None
    d = json.loads(F_OPTIONS.read_text())
    return d if not d.get("picked") else None


def pick(label: str, by: str) -> dict:
    d = json.loads(F_OPTIONS.read_text())
    if d.get("picked"):
        raise ValueError("already picked")
    opt = next((o for o in d["options"] if o["label"] == label), None)
    if not opt:
        raise ValueError("no such option")
    d["picked"], d["picked_by"], d["picked_at"] = label, by, _now().isoformat(timespec="minutes")
    F_OPTIONS.write_text(json.dumps(d, indent=2))
    return opt


def deadline_passed(d: dict) -> bool:
    return C.now() >= datetime.fromisoformat(d["deadline"])
