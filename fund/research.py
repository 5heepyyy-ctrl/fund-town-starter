"""The Crucible: every new strategy idea goes through ONE fixed gate before anyone suggests it.

The rule: no strategy idea is proposed for implementation until it has been
backtested after costs on an unseen window against what it would replace. This module is that rule in code.
Plain Python, zero AI tokens. It never changes live trading: a PASS only means "ready for a decision"
(option D at the Degen's next successor pick, or the fund's quarterly review). The owner approves every rule change.

Flow:  idea logged (QUEUED) -> data check -> backtest -> gate -> PASSED | FAILED | UNTESTABLE
       Each verdict is written as an Obsidian note in Research/, and Research/The Crucible.md lists them all.

The gate (fixed, never loosened for one idea; GATE below):
  0. Data check: the data the idea needs exists and is complete (at most 10% missing or zero), else UNTESTABLE.
     Power check: the idea's edge over the incumbent on the TUNING window is its claim; if the test
     window is too short to reach t = 2 for that edge, the verdict is NOT PROVABLE (needs N years) and the unseen
     window is not touched (no test run is counted).
  1. Profitable after costs on the tuning window AND on the unseen window.
  2. Beats the incumbent: Deflated Sharpe (fund.gate, Bailey & Lopez de Prado) of the daily excess return over the
     incumbent >= 0.95, deflated by every test run the arena has had (a plain Sharpe/dollar
     margin is also computed and shown for comparison only).
  3. Enough trades on the test window to mean something.
  4. Arena rules: the Degen keeps win rate >= 28% and real risk:reward >= 1:2 (RULES.md); the fund keeps
     its drawdown no worse than the incumbent's plus 5 points (RULES.md).
  5. Robust: still profitable on the unseen window with its key settings moved 20% either way.
  6. Stress window (degen): also profitable on 2021-2022.
  Degen test window: Binance hourly (fund.binance_hist, 2020+) pools the 2021-22 stress
  window with the unseen window into one test (DSR, trades, win rate, risk:reward). Binance out of
  reach -> yfinance (~730 days) plus fund.research_stress.

Arenas:
  degen  tested automatically here on hourly data (same engine and costs as the live Degen; a parity check
         refuses to run if this copy of the engine drifts from fund/degen_live.py)
  fund   tested here with fund/lab.py from the idea's rules {"lab_strategy", "changes", "knob", "base"} (`record`)

CLI:
  python -m fund.research list
  python -m fund.research add degen "<title>" --rules '<json>' [--source "..."] [--why "..."]
  python -m fund.research add fund  "<title>" [--source "..."] [--why "..."]
  python -m fund.research untestable <id> "<reason>"
  python -m fund.research test <id> [--retest]          (degen ideas)
  python -m fund.research record <id> [--retest] [--dry] [--base '<json>'] [--end YYYY-MM-DD]
                                  (fund ideas: runs fund.lab from the idea's rules; --dry prints, stores nothing;
                                   --base pins lab settings for BOTH sides, e.g. the lab of an older verdict)
  python -m fund.research report                         (rebuild Research/The Crucible.md)
  python -m fund.research round [--force]                (meant to run once a day by timer, see below)
  python -m fund.research placebo --arena degen|fund --n N --seed S   (gate audit: no-edge strategies through the gate)
  python -m fund.research placebo tweak --n N --seed S   (no-edge tweaks of lab S1: fund.gate.tweak_placebo_fund)
  python -m fund.research selftest                       (round dedupe + power-check asserts)

The Crucible's day (plain code, no AI; quiet when there's nothing to do):
  1. Every day: checks the inbox. Up to 3 QUEUED Degen ideas (from the residents or the owner) go through the full gate.
     Fund ideas wait in the inbox for the Quant to test with fund.lab (then `record`).
  2. Every other day: explores up to 10 not-yet-tried settings of the 1:3 dip strategies on the TUNING window only (that's allowed:
     exploring is what the tuning window is for). Nothing it sees there counts as proof.
  3. At most ONE finalist per round, the best of those that keep the Degen's rules AND beat the incumbent on the
     tuning window, goes to the gate (the unseen window). Every finalist raises the bar for the next one.
  4. Writes Research/Rounds/Round YYYY-MM-DD.md for the CIO, who reads the summary in fund.brief.
  The search space is finite (SWEEP below), so the Crucible can't data-mine forever: when it's explored, rounds stop.

Degen rules JSON: {"strategy": {...full strategy dict...}, "filters": {"vol_mult": 1.5, "vol_look": 20},
                   "tune_keys": ["dip", "stop_pct"]}   (strategy defaults to the live one; tune_keys = what to shift ±20%)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import yfinance as yf

from . import config as C
from . import degen as DG
from . import degen_live as L

DIR = C.DATA / "research"
F_IDEAS = DIR / "ideas.json"
NOTES = C.ROOT / "Research"

GATE = {
    "max_missing": 0.10,  # data check: at most 10% of the needed data missing or zero
    "margin_per_test": 0.01,  # simple margin, shown for comparison only: edge per idea already tested in the arena
    "margin_cap": 0.10,  # ... capped at 10 points
    "dsr_bar": 0.95,  # the bar: Deflated Sharpe of the edge over the incumbent
    "power_t": 2.0,  # the test window must be able to reach this t for the claimed edge
    "robust_shift": 0.20,  # key settings moved 20% either way must stay profitable
    "degen": {
        "tune": ("2025-01-01", "2026-02-01"),
        "unseen_from": "2026-02-01",
        "stress": ("2021-01-01", "2023-01-01"),  # pooled with the unseen window into one test
        "min_trades": 30,
        "min_win": 0.28,
        "min_rr": 2.0,
    },
    "fund": {"tune": "2016-01 to 2021-12", "unseen": "2022 onward", "min_trades": 30, "dd_slack": 0.05},
}


# ---------------------------------------------------------------- idea registry
def ideas() -> list[dict]:
    return json.loads(F_IDEAS.read_text()) if F_IDEAS.exists() else []


def save_ideas(xs: list[dict]) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    F_IDEAS.write_text(json.dumps(xs, indent=2, default=str))


def get(idea_id: str) -> dict:
    for x in ideas():
        if x["id"] == idea_id:
            return x
    sys.exit(f"no idea {idea_id}")


def put(idea: dict) -> None:
    xs = [x for x in ideas() if x["id"] != idea["id"]] + [idea]
    save_ideas(sorted(xs, key=lambda x: x["id"]))


def add(arena: str, title: str, rules: dict | None, source: str, why: str) -> dict:
    if arena not in ("degen", "fund"):
        sys.exit("arena must be degen or fund")
    xs = ideas()
    idea = {
        "id": f"R{len(xs) + 1:03d}",
        "title": title,
        "arena": arena,
        "source": source,
        "why": why,
        "rules": rules or {},
        "status": "QUEUED",
        "logged": C.today().isoformat(),
        "attempts": 0,
        "verdict": None,
    }
    put(idea)
    return idea


def tested_before(arena: str, exclude: str) -> int:
    """How many test runs this arena has already had (each retest counts again)."""
    return sum(x["attempts"] for x in ideas() if x["arena"] == arena and x["id"] != exclude)


def required_margin(arena: str, idea_id: str) -> float:
    return min(GATE["margin_cap"], GATE["margin_per_test"] * tested_before(arena, idea_id))


NO_RUN = ("UNTESTABLE", "NOT PROVABLE")  # verdicts that never touched the unseen window: not counted as test runs


def _excess(a: pd.Series, b: pd.Series) -> pd.Series:
    a, b = a.align(b, join="inner")
    return (a - b).dropna()


def power_check(cand: pd.Series, inc: pd.Series, years: float, ppy: int, arena: str | None = None) -> dict:
    """The claimed edge = IR of the idea's daily excess return over the incumbent on the TUNING window.
    Can `years` of test data reach t = 2 for it? (fund.gate.power; an edge <= 0 claims nothing, so it can't.)
    arena: also ask whether that edge, if it held, would clear the DSR bar after deflating for the arena's test runs
    (a t = 2 edge passes the DSR bar only rarely once many ideas have been tested)."""
    from scipy.stats import norm

    from . import gate as G

    ex = _excess(cand, inc)
    ir = float(ex.mean() / ex.std() * np.sqrt(ppy)) if len(ex) > 2 and ex.std() > 0 else 0.0
    p = G.power(ir, years, ppy)
    if ir <= 0:
        p.update(
            provable=False,
            years_for_t2=float("inf"),
            line=f"Power: tuning-window edge {ir:+.2f} Sharpe/yr: no edge over the incumbent to prove.",
        )
    p["provable"] = bool(p["provable"] and p["t"] >= GATE["power_t"])
    if arena and ir > 0:  # DSR = Phi(edge*sqrt(yrs) - emax(K)) for V = 1/T (fund.gate.dsr_core), so the bar needs:
        k = G.n_trials_for(arena) + 1
        need = ((G.emax(k) + norm.ppf(GATE["dsr_bar"])) / ir) ** 2
        ok = years >= need
        p["line"] += f" The DSR bar ({k} test runs) needs {need:,.0f} yrs at this edge: " + (
            "reachable." if ok else "NOT reachable."
        )
        p.update(provable=bool(p["provable"] and ok), years_for_t2=max(p["years_for_t2"], need), dsr_years=need)
    return {k: (float(v) if isinstance(v, (float, np.floating)) else v) for k, v in p.items()}


def not_provable(pw: dict) -> dict:
    need = "∞" if not np.isfinite(pw["years_for_t2"]) else f"{pw['years_for_t2']:,.0f}"
    return {
        "status": "NOT PROVABLE",
        "power": pw,
        "summary": f"NOT PROVABLE (needs {need} years): {pw['line']} The unseen window was not used.",
        "checks": [("Power: the test window can reach t = 2 and the DSR bar for the claimed edge", False, pw["line"])],
    }


def edge_dsr(cand: pd.Series, inc: pd.Series, arena: str, ppy: int) -> dict:
    """Deflated Sharpe of the daily excess return over the incumbent, deflated by every test run the
    arena has had plus this one (fund.gate.n_trials_for)."""
    from . import gate as G

    ex, k = _excess(cand, inc), G.n_trials_for(arena) + 1
    if len(ex) < 3 or ex.std() == 0:
        return {"dsr": 0.0, "sharpe": 0.0, "sr0": 0.0, "n_trials": k, "years": len(ex) / ppy}
    d = G.deflated_sharpe(ex, k, periods_per_year=ppy)
    return {
        "dsr": float(d["dsr"]),
        "sharpe": float(d["sharpe"]),
        "sr0": float(d["sr0"]),
        "n_trials": k,
        "years": len(ex) / ppy,
    }


def _dsr_check(d: dict, where: str) -> tuple:
    return (
        f"Deflated Sharpe of the edge over the incumbent ≥ {GATE['dsr_bar']:.2f} ({where})",
        d["dsr"] >= GATE["dsr_bar"],
        f"DSR {d['dsr']:.2f}: edge {d['sharpe']:+.2f} Sharpe/yr over {d['years']:.1f} yrs, deflated for "
        f"{d['n_trials']} test runs (luck bar {d['sr0']:.2f})",
    )


# ---------------------------------------------------------------- degen: data
def hourly_with_volume(days: int = 729) -> dict[str, pd.DataFrame]:
    """Same bars as fund.degen_live.hourly() (completed hours only), plus Volume."""
    raw = yf.download(L.COINS, period=f"{days}d", interval="1h", group_by="ticker", progress=False, auto_adjust=False)
    out, cutoff = {}, L.now_utc() - timedelta(hours=1)
    for c in L.COINS:
        try:
            df = raw[c][["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
        except KeyError:
            continue
        df.index = pd.to_datetime(df.index).tz_convert("UTC").tz_localize(None)
        out[c] = df[df.index <= cutoff]
    return out


def gate_hourly() -> tuple[dict, str]:
    """The Degen gate's data: Binance hourly 2020+ (fund.binance_hist, downloaded or topped up first), else yfinance's
    ~730 days, which soon won't reach back to the start of the tuning window."""
    from . import binance_hist as BH

    try:
        BH.fetch()
    except Exception as e:  # offline or blocked: judge on the cache as it is
        print(f"binance_hist update failed ({e}); using the cache as is")
    H = BH.hourly()
    ends = [df.index[-1] for df in H.values() if len(df)]
    if len(H) == len(L.COINS) and len(ends) == len(H) and max(ends) - min(ends) <= pd.Timedelta(hours=3):
        return H, "Binance hourly"
    print(
        f"binance_hist cache is incomplete (coins end {min(ends) if ends else '-'} .. {max(ends) if ends else '-'}); "
        "using yfinance hourly"
    )
    return hourly_with_volume(), "yfinance hourly"


def stress_hourly(H: dict) -> dict | None:
    """Data for the 2021-22 stress window: H itself if it reaches back far enough (Binance), else
    fund.research_stress's deep cache, else None (no pooling)."""
    warm = pd.Timestamp(GATE["degen"]["stress"][0]) - pd.Timedelta(days=60)
    if len(H) == len(L.COINS) and max(df.index[0] for df in H.values()) <= warm:
        return H
    try:
        from . import research_stress as S

        return S.hourly()
    except FileNotFoundError:
        return None


def pooled(H: dict, Hs: dict | None, strat: dict, filters: dict | None = None) -> dict:
    """One test over the stress window (if Hs) + the unseen window: daily returns, trades, win rate, risk:reward."""
    g = GATE["degen"]
    u = sim(H, strat, g["unseen_from"], None, filters)
    s = sim(Hs, strat, *g["stress"], filters) if Hs else None
    parts = [r for r in (s, u) if r]
    pnls = [p for r in parts for _, _, p in r["tlog"]]
    wins, losses = [p for p in pnls if p > 0], [p for p in pnls if p <= 0]
    return {
        "unseen": u,
        "stress": s,
        "daily": pd.concat([r["daily"] for r in parts]),
        "trades": len(pnls),
        "final": float(L.START * np.prod([r["final"] / L.START for r in parts])),
        "win_rate": len(wins) / len(pnls) if pnls else None,
        "rr": float(np.mean(wins) / -np.mean(losses)) if wins and losses and np.mean(losses) < 0 else None,
    }


def _lean(r: dict | None) -> dict | None:
    """A sim result without its daily series (verdicts are stored as JSON)."""
    return None if r is None else {k: v for k, v in r.items() if k != "daily"}


def data_check(H: dict, rules: dict) -> tuple[bool, str]:
    """Gate step 0: is the data this idea needs there and complete?"""
    if len(H) < len(L.COINS):
        return False, f"only {len(H)} of {len(L.COINS)} coins downloaded"
    if empty := [c for c, df in H.items() if df.empty]:
        return False, f"data missing: no hourly prices for {', '.join(empty)}"
    lo = pd.Timestamp(GATE["degen"]["tune"][0])
    if min(df.index[0] for df in H.values()) > lo + pd.Timedelta(days=7):
        return False, "hourly history doesn't reach back to the start of the tuning window"
    if rules.get("filters", {}).get("vol_mult"):
        zero = float(np.mean([(df.loc[lo:, "Volume"].fillna(0) <= 0).mean() for df in H.values()]))
        if zero > GATE["max_missing"]:
            return False, (
                f"hourly volume is zero or missing in {zero:.0%} of hours (limit {GATE['max_missing']:.0%}). "
                "A volume filter would be judging blanks, in the backtest and live"
            )
    return True, "complete"


# ---------------------------------------------------------------- degen: backtest
def _vol_ok(df: pd.DataFrame, j: int, f: dict) -> bool:
    """Volume filter: the signal hour's volume >= vol_mult x the average of the `vol_look` hours before it."""
    look = int(f.get("vol_look", 20))
    if j < look:
        return False
    v = df["Volume"].to_numpy()
    avg = v[j - look : j].mean()
    return bool(avg > 0 and v[j] >= float(f["vol_mult"]) * avg)


def _protect_ok(tlog: list, coin: str, ts, f: dict) -> bool:
    """freqtrade-style protections. Stoploss guard: after `guard_losses` losing trades (any coin) closed
    within `guard_look` hours, no new entries until `guard_pause` hours after the last of them.
    Cooldown: no re-entry into a coin within `cooldown_h` hours of its last close."""
    h = pd.Timedelta(hours=1)
    if f.get("cooldown_h") and any(c == coin and ts - t < f["cooldown_h"] * h for t, c, _ in tlog[-10:]):
        return False
    n = int(f.get("guard_losses") or 0)
    if n:
        lost = [t for t, _, p in tlog[-50:] if p < 0 and ts - t < f.get("guard_look", 24) * h]
        if len(lost) >= n and ts - lost[-1] < f.get("guard_pause", 24) * h:
            return False
    return True


def sim(H: dict, strat: dict, lo: str, hi: str | None, filters: dict | None = None) -> dict:
    """fund.degen_live.sim() plus per-trade results and optional entry filters, on [lo, hi).

    Same mechanics, costs and order of steps as the live engine (decide at an hour's close, fill at the next
    hour's open; funding, stop, take-profit and liquidation checked every hour). parity() proves it matches.
    """
    if hi:
        H = {c: df[df.index < pd.Timestamp(hi)] for c, df in H.items()}
    start = pd.Timestamp(lo)
    idx = sorted(set().union(*[set(df.index) for df in H.values()]))
    pos_of = {c: {ts: j for j, ts in enumerate(df.index)} for c, df in H.items()}
    closes_arr = {c: df["Close"].to_numpy() for c, df in H.items()}
    st, logs, orders, eqs = L.fresh(0), [], [], []
    ets = []  # timestamps of eqs (for the daily Sharpe)
    log = lambda *a: logs.append(a)
    lev = float(strat.get("lev", 1))
    margin_in, pnls, tlog = {}, [], []  # per-coin margin paid at entry -> net P&L of each round trip (+ when)

    def closed(c, cash_before):  # a position just closed: book its net P&L
        pnls.append(st["cash"] - cash_before - margin_in.pop(c, 0.0))
        tlog.append((ts, c, pnls[-1]))

    for i, ts in enumerate(idx):
        if ts < start or i < 73:
            continue
        bars = {c: H[c].loc[ts] for c in H if ts in pos_of[c]}
        opens = {c: float(b["Open"]) for c, b in bars.items()}
        for act, c, why in orders:
            if c not in bars:
                continue
            cash0 = st["cash"]
            if act == "exit" and c in st["positions"]:
                L.close_pos(st, c, opens[c], why, ts, log)
                closed(c, cash0)
            elif act == "enter" and c not in st["positions"]:
                L.open_pos(st, c, opens[c], lev, L.slot_margin(st, opens), why, ts, log)
                if c in st["positions"]:
                    margin_in[c] = cash0 - st["cash"]
        orders = []
        for c in list(st["positions"]):
            if c in bars:
                cash0 = st["cash"]
                L.risk_hour(st, c, bars[c], strat.get("stop_pct"), ts, log, strat.get("tp_pct"))
                if c not in st["positions"]:
                    closed(c, cash0)
        eqs.append(L.equity(st, {c: float(b["Close"]) for c, b in bars.items()}))
        ets.append(ts)
        if eqs[-1] < L.BROKE:
            break
        closes = {
            c: closes_arr[c][max(0, j + 1 - L.HIST) : j + 1].tolist()
            for c in H
            if (j := _last_pos(H[c].index, pos_of[c], ts)) is not None
        }
        orders = L.signals(strat, st["positions"], closes, ts)
        if filters and filters.get("vol_mult"):
            orders = [
                o for o in orders if o[0] != "enter" or (o[1] in bars and _vol_ok(H[o[1]], pos_of[o[1]][ts], filters))
            ]
        if filters and (filters.get("guard_losses") or filters.get("cooldown_h")):
            orders = [o for o in orders if o[0] != "enter" or _protect_ok(tlog, o[1], ts, filters)]
        if filters and filters.get("max_per_hour"):  # at most N new coins per signal hour
            # shortcut: keeps the first N in signal (coin-list) order, not the deepest dips; rank by dip if it passes
            ents = [o for o in orders if o[0] == "enter"][: int(filters["max_per_hour"])]
            orders = [o for o in orders if o[0] != "enter"] + ents
        if filters and filters.get(
            "btc_brake_h"
        ):  # crash brake: no new entries while BTC closes under its N-hour average
            n, b = int(filters["btc_brake_h"]), closes_arr["BTC-USD"]
            j = _last_pos(H["BTC-USD"].index, pos_of["BTC-USD"], ts)
            if j is not None and j + 1 >= n and b[j] < b[j + 1 - n : j + 1].mean():
                orders = [o for o in orders if o[0] != "enter"]
    e = np.array(eqs) if eqs else np.array([L.START])
    d = (
        pd.Series(eqs, index=ets).resample("1D").last().dropna().pct_change().dropna()
        if eqs
        else pd.Series(dtype=float)
    )
    sharpe = float(d.mean() / d.std() * np.sqrt(365)) if len(d) > 2 and d.std() > 0 else None  # crypto trades 365 days
    wins, losses = [p for p in pnls if p > 0], [p for p in pnls if p <= 0]
    return {
        "final": float(e[-1]),
        "dead": bool(e[-1] < L.BROKE),
        "fills": len(logs),
        "trades": len(pnls),
        "sharpe": sharpe,
        "win_rate": len(wins) / len(pnls) if pnls else None,
        "rr": (np.mean(wins) / -np.mean(losses)) if wins and losses and np.mean(losses) < 0 else None,
        "max_dd": float((e / np.maximum.accumulate(e) - 1).min()),
        "tlog": tlog,
        "daily": d,
    }


def _last_pos(index, pos: dict, ts):
    """Position of the last bar at or before ts (what .loc[:ts] would end on)."""
    if ts in pos:
        return pos[ts]
    j = index.searchsorted(ts, side="right") - 1
    return j if j >= 0 else None


def parity(H: dict, strat: dict) -> tuple[bool, str]:
    """Refuse to judge if this engine no longer matches the live one (fund.degen_live.sim) on recent data."""
    lo = (L.now_utc() - timedelta(days=45)).strftime("%Y-%m-%d")
    mine = sim(H, strat, lo, None)
    theirs = L.sim(H, strat, datetime.fromisoformat(lo))
    ok = abs(mine["final"] - theirs["final"]) < 0.01 and mine["fills"] == theirs["trades"]
    return (
        ok,
        f"research engine ${mine['final']:.2f} / {mine['fills']} fills vs live engine ${theirs['final']:.2f} / {theirs['trades']} fills",
    )


def _shifted(rules: dict, key: str, k: float) -> tuple[dict, dict]:
    strat, filt = dict(rules["strategy"]), dict(rules.get("filters", {}))
    if key in filt:
        filt[key] = filt[key] * k if isinstance(filt[key], float) else max(1, round(filt[key] * k))
    elif key == "stop_pct":  # keep the 1:3 rule: target moves with the stop
        strat["stop_pct"] = strat["stop_pct"] * k
        strat["tp_pct"] = 3 * strat["stop_pct"]
    else:
        strat[key] = strat[key] * k
    return strat, filt


def test_degen(idea: dict, H: dict | None = None, power_gate: bool = True) -> dict:
    """The Degen gate. power_gate=False runs every check even when the power check says NOT PROVABLE
    (the placebo uses it to test the rest of the gate)."""
    g = GATE["degen"]
    rules = dict(idea["rules"])
    rules["strategy"] = rules.get("strategy") or {
        k: v for k, v in DG.strategy().items() if not k.startswith(("set_", "reason"))
    }
    incumbent = {k: v for k, v in DG.strategy().items() if not k.startswith(("set_", "reason"))}
    if rules["strategy"] == incumbent and not rules.get("filters"):  # the incumbent vs itself
        return {
            "status": "UNTESTABLE",
            "summary": "No rules: the candidate is the incumbent. Log it with --rules.",
            "checks": [("Rules differ from the incumbent", False, "rules are empty")],
        }
    known = set(DG.MENU)
    if (
        rules["strategy"].get("name") not in known
    ):  # research-only strategies (tsmom, breakout, shorts...) live in patches
        from . import research_ls as LS
        from . import research_regime as RG
        from . import research_strats as XS
        from . import research_trend as TR

        RG.patch_regime()
        TR.patch_trend()  # chain covers short, ls and strats; live names still go to the base
        known |= set(RG.NAMES) | set(XS.NAMES) | set(LS.NAMES_LS) | set(TR.NAMES_T)
    if rules["strategy"].get("name") not in known:  # sim() makes 0 trades on an unknown name: a false FAILED
        why = f"strategy '{rules['strategy'].get('name')}' is not in any engine {sorted(known)}"
        return {
            "status": "UNTESTABLE",
            "summary": f"Engine can't run it: {why}.",
            "checks": [("Engine runs the strategy", False, why)],
        }
    src = "given hourly data"
    if H is None:
        H, src = gate_hourly()
    ok, why = data_check(H, rules)
    if not ok:
        return {"status": "UNTESTABLE", "summary": f"Data check failed: {why}.", "checks": [("Data check", False, why)]}
    ok, why = parity(H, incumbent)
    if not ok:
        sys.exit(f"engine drift, refusing to judge: {why}. Re-sync fund/research.py sim() with fund/degen_live.py.")

    # power check on the tuning window only: is the claimed edge provable on the pooled test window?
    t0, t1 = g["tune"]
    cand_t = sim(H, rules["strategy"], t0, t1, rules.get("filters"))
    inc_t = sim(H, incumbent, t0, t1)
    Hs = stress_hourly(H)
    end = max(df.index[-1] for df in H.values())
    yrs = lambda a, b: (pd.Timestamp(b) - pd.Timestamp(a)).days / 365.25
    years = yrs(g["unseen_from"], end) + (yrs(*g["stress"]) if Hs else 0)
    pw = power_check(cand_t["daily"], inc_t["daily"], years, 365, "degen")
    window = (
        f"stress {g['stress'][0][:4]}-{int(g['stress'][1][:4]) - 1} + unseen, {years:.1f} yrs"
        if Hs
        else f"unseen only, {years:.1f} yrs"
    )
    print(f"  {idea['id']} {pw['line']} [{window}, {src}]", flush=True)
    if power_gate and not pw["provable"]:
        return not_provable(pw)

    cand_p = pooled(H, Hs, rules["strategy"], rules.get("filters"))
    inc_p = pooled(H, Hs, incumbent)
    cand_u, inc_u, sr = cand_p["unseen"], inc_p["unseen"], cand_p["stress"]
    btc = H["BTC-USD"]["Close"]
    btc_u = float(btc.iloc[-1] / btc[btc.index >= pd.Timestamp(g["unseen_from"])].iloc[0] - 1)
    margin = required_margin("degen", idea["id"])
    edge = (cand_u["final"] - inc_u["final"]) / L.START
    dsr = edge_dsr(cand_p["daily"], inc_p["daily"], "degen", 365)
    keys = (
        rules.get("tune_keys")
        or list(rules.get("filters", {}).keys())
        or [k for k in ("dip", "look", "stop_pct") if rules["strategy"].get(k)]
    )  # tsmom has no dip, chase may have no stop
    robust = {}
    for key in keys:
        for k in (1 - GATE["robust_shift"], 1 + GATE["robust_shift"]):
            s, f = _shifted(rules, key, k)
            robust[f"{key} ×{k:.1f}"] = sim(H, s, g["unseen_from"], None, f)["final"]

    pct = lambda r: f"{r['final'] / L.START - 1:+.1%}"
    checks = [
        ("Data check", True, f"complete ({src})"),
        ("Power: the test window can reach t = 2 for the claimed edge", pw["provable"], pw["line"]),
        (
            "Profitable after costs, tuning window",
            cand_t["final"] > L.START and not cand_t["dead"],
            f"{pct(cand_t)} ({t0} to {t1})",
        ),
        (
            "Profitable after costs, unseen window",
            cand_u["final"] > L.START and not cand_u["dead"],
            f"{pct(cand_u)} (since {g['unseen_from']})",
        ),
    ]
    if sr:  # stress window: 2021 bull + 2022 crash
        checks.append(
            (
                f"Survives the stress window {g['stress'][0][:4]}-{int(g['stress'][1][:4]) - 1} (profitable, not dead)",
                sr["final"] > L.START and not sr["dead"],
                f"{pct(sr)}, {sr['trades']} trades, worst drop {sr['max_dd']:+.0%}",
            )
        )
    checks += [
        _dsr_check(dsr, window),
        (
            f"At least {g['min_trades']} trades ({window})",
            cand_p["trades"] >= g["min_trades"],
            f"{cand_p['trades']} trades",
        ),
        (
            f"Win rate ≥ {g['min_win']:.0%} ({window})",
            (cand_p["win_rate"] or 0) >= g["min_win"],
            "–" if cand_p["win_rate"] is None else f"{cand_p['win_rate']:.0%}",
        ),
        (
            f"Real risk:reward ≥ 1:{g['min_rr']:g} ({window})",
            (cand_p["rr"] or 0) >= g["min_rr"],
            "–" if cand_p["rr"] is None else f"1:{cand_p['rr']:.1f}",
        ),
        (
            f"Robust: settings ±{GATE['robust_shift']:.0%} stay profitable (unseen)",
            all(v > L.START for v in robust.values()),
            ", ".join(f"{k} {v / L.START - 1:+.1%}" for k, v in robust.items()),
        ),
    ]
    try:  # Intelligence Division: proof on every A-grade source
        from . import proof

        every = {
            src: sim(Hs_, rules["strategy"], g["unseen_from"], None, rules.get("filters"))["final"]
            for src, Hs_ in proof.sources().items()
        }
        if every:
            checks.append(
                (
                    "Profitable on every A-grade price source (unseen)",
                    all(v > L.START for v in every.values()),
                    ", ".join(f"{k} {v / L.START - 1:+.1%}" for k, v in every.items()),
                )
            )
    except FileNotFoundError:  # no Archive yet: the gate runs as before
        pass
    passed = all(c[1] for c in checks)
    return {
        "status": "PASSED" if passed else "FAILED",
        "checks": checks,
        "power": pw,
        "dsr": dsr,
        "old_margin": {
            "margin": margin,
            "edge": edge,
            "would_pass": bool(edge > margin),
            "unit": "dollar return, unseen",
        },
        "numbers": {
            "candidate_tune": _lean(cand_t),
            "candidate_unseen": _lean(cand_u),
            "incumbent_unseen": _lean(inc_u),
            "candidate_stress": _lean(sr),
            "incumbent_stress": _lean(inc_p["stress"]),
            "pooled": {
                "candidate": {k: cand_p[k] for k in ("final", "trades", "win_rate", "rr")},
                "incumbent": {k: inc_p[k] for k in ("final", "trades", "win_rate", "rr")},
                "years": years,
                "source": src,
            },
            "btc_hold_unseen": btc_u,
            "robust": robust,
        },
        "summary": (
            "Passed every check: ready to be option D at the Degen's next successor pick."
            if passed
            else "Failed: " + "; ".join(c[0] for c in checks if not c[1]) + "."
        )
        + f" For context, holding BTC over the unseen window returned {btc_u:+.1%}.",
    }


# ---------------------------------------------------------------- fund: judge numbers from fund.lab
def judge_fund(idea: dict, a: argparse.Namespace) -> dict:
    """a: lab numbers (test_fund computes them). a.dsr = edge_dsr() vs the incumbent on the unseen window."""
    g = GATE["fund"]
    margin = required_margin("fund", idea["id"])
    bar = max(a.inc_oos_sharpe, a.spy_oos_sharpe)
    checks = [
        (
            "Better than SPY on the tuning window (Sharpe)",
            a.tune_sharpe > a.spy_tune_sharpe,
            f"{a.tune_sharpe:.2f} vs SPY {a.spy_tune_sharpe:.2f} ({g['tune']})",
        ),
        (
            "Better than SPY on the unseen window (Sharpe)",
            a.oos_sharpe > a.spy_oos_sharpe,
            f"{a.oos_sharpe:.2f} vs incumbent {a.inc_oos_sharpe:.2f}, SPY {a.spy_oos_sharpe:.2f} ({g['unseen']})",
        ),
        _dsr_check(a.dsr, f"unseen, {g['unseen']}"),
        (f"At least {g['min_trades']} closed trades (unseen)", a.trades >= g["min_trades"], f"{a.trades}"),
        (
            f"Worst drop no worse than incumbent + {g['dd_slack']:.0%}",
            a.oos_dd >= a.inc_oos_dd - g["dd_slack"],
            f"{a.oos_dd:.0%} vs {a.inc_oos_dd:.0%}",
        ),
        (f"Robust: settings ±{GATE['robust_shift']:.0%}", a.robust == "yes", a.robust),
    ]
    passed = all(c[1] for c in checks)
    return {
        "status": "PASSED" if passed else "FAILED",
        "checks": checks,
        "dsr": a.dsr,
        "old_margin": {
            "margin": margin,
            "edge": a.oos_sharpe - bar,
            "would_pass": bool(a.oos_sharpe - bar > margin),
            "unit": "Sharpe over max(incumbent, SPY), unseen",
        },
        "summary": (
            "Passed every check: ready for the owner's decision (RULES.md section 8)."
            if passed
            else "Failed: " + "; ".join(c[0] for c in checks if not c[1]) + "."
        ),
    }


# ---------------------------------------------------------------- Obsidian notes
CALLOUT = {
    "PASSED": "> [!success] ✅ PASSED",
    "FAILED": "> [!danger] 🔴 FAILED",
    "UNTESTABLE": "> [!warning] 🟠 UNTESTABLE",
    "QUEUED": "> [!info] ⏳ QUEUED",
    "NOT PROVABLE": "> [!warning] 🟠 NOT PROVABLE",
}


def note_name(idea: dict) -> str:
    safe = "".join(ch if ch.isalnum() or ch in " -.%" else " " for ch in idea["title"].replace("·", "-"))
    safe = re.sub(r"\s+", " ", safe.replace("%", " pct")).strip(" .-")[:100].strip()
    return f"{idea['id']} {safe}"


def write_note(idea: dict) -> None:
    NOTES.mkdir(exist_ok=True)
    v = idea.get("verdict") or {}
    lines = [
        "---",
        "type: research-verdict",
        f"id: {idea['id']}",
        f"arena: {idea['arena']}",
        f"status: {idea['status']}",
        f"date: {v.get('date', idea['logged'])}",
        "tags: [research]",
        "cssclasses: [fund-research]",
        "---",
        f"# {idea['id']}: {idea['title']}",
        "",
        "Back to [[Research/The Crucible|The Crucible]]",
        "",
        f"{CALLOUT[idea['status']]}",
        f"> {v.get('summary', 'Not tested yet.')}",
        "",
    ]
    if idea.get("flag"):  # a hand-added caution on a verdict
        lines += ["> [!warning] 🟠 " + idea["flag"], ""]
    lines += [
        f"- **Arena:** {idea['arena']} · **Source:** {idea['source'] or '–'} · **Logged:** {idea['logged']} · "
        f"**Test runs:** {idea['attempts']}",
        f"- **Idea:** {idea['why'] or '–'}",
    ]
    if idea["rules"]:
        lines += [f"- **Exact rules tested:** `{json.dumps(idea['rules'])}`"]
    if v.get("checks"):
        lines += ["", "## The gate", "| Check | Result | Detail |", "|---|---|---|"]
        lines += [f"| {name} | {'✅' if ok else '❌'} | {detail} |" for name, ok, detail in v["checks"]]
    if v.get("power"):
        lines += ["", f"**Power check:** {v['power']['line']}"]
    if "old_margin" in v:
        m = v["old_margin"]
        fmt = (lambda x: f"{x:+.2f}") if "Sharpe" in m["unit"] else (lambda x: f"{x:+.1%}")
        lines += [
            "",
            f"Simple margin, for comparison only (the Deflated Sharpe decides): edge {fmt(m['edge'])} "
            f"vs required {fmt(m['margin'])} ({m['unit']}): {'would pass' if m['would_pass'] else 'would fail'}.",
        ]
    elif "margin" in v:
        lines += [
            "",
            f"Required edge over the incumbent: **{v['margin']:.0%}** "
            "(it grows with every idea already tested in this arena, so lucky winners don't slip through).",
        ]
    lines += [
        "",
        "A PASS means ready to decide. The owner approves the change (RULES.md section 8); log it in Ops/Changelog.md.",
    ]
    (NOTES / f"{note_name(idea)}.md").write_text("\n".join(lines) + "\n")


def report() -> str:
    xs = ideas()
    NOTES.mkdir(exist_ok=True)
    count = lambda arena: sum(x["attempts"] for x in xs if x["arena"] == arena)
    g = GATE["degen"]
    lines = [
        "---",
        "type: research",
        "tags: [research]",
        "cssclasses: [fund-research]",
        "---",
        "# The Crucible",
        "",
        "Back to [[Home]]",
        "",
        "> [!info] ℹ️ Rebuilt by code (`python -m fund.research report`). Don't hand-edit.",
        "",
        "Every new strategy idea comes here first. It is tested against the same fixed gate, and only a PASS goes on to a "
        "decision (option D at the Degen's next successor pick, or the fund's quarterly review). Nothing goes live from here.",
        "",
        "## The gate",
        "0. **Data check:** the data it needs exists and is complete (≤ 10% missing), or it's UNTESTABLE.",
        "   **Power check:** the idea's edge over the incumbent on the tuning window is its claim. If the "
        "test window can't reach t = 2 for that edge, the verdict is NOT PROVABLE (needs N years) and the unseen window isn't used.",
        "1. **Profitable after costs** on the tuning window and on the unseen window.",
        f"2. **Beats the incumbent:** Deflated Sharpe of its daily excess return over the incumbent ≥ {GATE['dsr_bar']:.2f}, "
        "deflated for every test run the arena has had. A simple margin "
        f"(+{GATE['margin_per_test']:.0%} per test, up to {GATE['margin_cap']:.0%}) is still shown on each note for comparison.",
        f"3. **Enough trades** (≥ {g['min_trades']}) to mean something.",
        f"4. **Arena rules:** Degen win rate ≥ {g['min_win']:.0%} and real risk:reward ≥ 1:{g['min_rr']:g}; "
        "fund drawdown no worse than the incumbent's + 5 points.",
        f"5. **Robust:** still profitable with its key settings moved ±{GATE['robust_shift']:.0%}.",
        "",
        f"Windows: Degen tunes on {g['tune'][0]} to {g['tune'][1]}, judged on {g['stress'][0][:4]}-{int(g['stress'][1][:4]) - 1} "
        f"(stress) + {g['unseen_from']} onward, pooled into one test (Binance hourly). "
        f"Fund tunes on {GATE['fund']['tune']}, judged on {GATE['fund']['unseen']}.",
        "",
        f"**Test runs so far:** Degen {count('degen')} · fund {count('fund')} "
        f"(the next idea's Deflated Sharpe counts {count('degen') + 1} Degen / {count('fund') + 1} fund trials).",
        "",
        "**Schedule:** inbox checked daily, exploring round every other day (code only). Latest round: "
        + (f"[[Research/Rounds/{round_name(rounds()[-1]['time'])}]]" if rounds() else "none yet"),
        "",
        "## Ideas",
        "| ID | Idea | Arena | Status | Logged |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {x['id']} | [[Research/{note_name(x)}\\|{x['title']}]] | {x['arena']} | {x['status']}"
        f"{' (' + x['flag'].split(':')[0] + ')' if x.get('flag') else ''} | {x['logged']} |"
        for x in xs
    ]
    (NOTES / "The Crucible.md").write_text("\n".join(lines) + "\n")
    return "\n".join(f"{x['id']}  {x['arena']:5}  {x['status']:10}  {x['title']}" for x in xs) or "no ideas yet"


def finish(idea: dict, result: dict) -> None:
    idea["status"] = result["status"]
    idea["verdict"] = {
        **{k: v for k, v in result.items() if k != "status"},
        "date": C.today().isoformat(),
    }
    put(idea)
    write_note(idea)
    report()
    print(f"{idea['id']} {idea['status']}: {result['summary']}")


# ---------------------------------------------------------------- the research round
F_ROUNDS = DIR / "rounds.json"
ROUND = {"every_hours": 40, "queued_max": 3, "sweep_max": 10}
SWEEP = {
    "name": ("dip13", "trenddip"),
    "dip": (0.015, 0.02, 0.025, 0.03),
    "stop_pct": (0.008, 0.01, 0.015, 0.02),
    "hold": (24, 48, 72),
}  # leverage stays the owner's choice; take-profit is always 3 x stop (1:3)


def round_name(iso_time: str) -> str:
    """Note name for a round, e.g. 'Round 2026-01-31 0304'."""
    return f"Round {iso_time[:10]} {iso_time[11:13]}{iso_time[14:16]}"


def rounds() -> list[dict]:
    return json.loads(F_ROUNDS.read_text()) if F_ROUNDS.exists() else []


def _key(s: dict) -> str:
    return json.dumps({k: s[k] for k in sorted(s)})


def gate_key(s: dict) -> str:
    """A Degen strategy's settings without leverage: lev is the owner's choice, not a searched setting,
    so the same idea can't go to the gate twice with only its leverage changed."""
    return _key({k: v for k, v in s.items() if k != "lev"})


def gated_keys() -> set[str]:
    """Settings of every Degen idea (no filters) that already had its gate run."""
    return {
        gate_key(x["rules"]["strategy"])
        for x in ideas()
        if x["arena"] == "degen"
        and isinstance(x["rules"].get("strategy"), dict)
        and not x["rules"].get("filters")
        and (x["attempts"] or x["status"] in ("PASSED", "FAILED", "NOT PROVABLE"))
    }


def not_gated(pairs: list) -> list:
    """Drop (strategy, result) pairs whose settings already went to the gate."""
    done = gated_keys()
    return [(s, r) for s, r in pairs if gate_key(s) not in done]


def _desc(s: dict) -> str:
    return f"{s['name']} · dip {s['dip']:.1%} · stop {s['stop_pct']:.1%} · target {s['tp_pct']:.1%} · {s['hold']}h"


def sweep_space(inc: dict) -> list[dict]:
    """Every Degen variant the round may explore, in a fixed shuffled order (so rounds spread over the space)."""
    import random

    out = []
    for name in SWEEP["name"]:
        for dip in SWEEP["dip"]:
            for stop in SWEEP["stop_pct"]:
                for hold in SWEEP["hold"]:
                    s = {
                        "name": name,
                        "lev": float(inc["lev"]),
                        "dip": dip,
                        "stop_pct": stop,
                        "tp_pct": round(3 * stop, 4),
                        "hold": hold,
                    }
                    if name == "trenddip":
                        s["trend"] = 1200
                    out.append(s)
    random.Random(7).shuffle(out)
    return out


def _rules_ok(r: dict) -> bool:
    g = GATE["degen"]
    return bool(
        r["final"] > L.START
        and not r["dead"]
        and r["trades"] >= g["min_trades"]  # bool(): numpy bools can't go in JSON
        and (r["win_rate"] or 0) >= g["min_win"]
        and (r["rr"] or 0) >= g["min_rr"]
    )


def research_round(force: bool = False) -> str:
    """Meant to run once a day by timer. Quiet unless there's work:
    the inbox (QUEUED Degen ideas) is tested daily; the exploring sweep runs every other day."""
    past = rounds()
    inbox = [x for x in ideas() if x["arena"] == "degen" and x["status"] == "QUEUED"][: ROUND["queued_max"]]
    now = C.now().replace(tzinfo=None)
    hours = (now - datetime.fromisoformat(past[-1]["time"])).total_seconds() / 3600 if past else None
    sweep_due = force or hours is None or hours >= ROUND["every_hours"]
    if not inbox and not sweep_due:
        return "The Crucible: quiet (inbox empty, next sweep not due)"
    inc = {k: v for k, v in DG.strategy().items() if not k.startswith(("set_", "reason"))}
    H, _ = gate_hourly()
    ok, why = parity(H, inc)
    if not ok:
        return f"The Crucible: ABORTED, engine drift ({why})"

    # 1. the inbox: ideas from the residents or the owner
    for idea in inbox:
        result = test_degen(idea, H)
        if result["status"] not in NO_RUN:
            idea["attempts"] += 1
        finish(idea, result)
    if not sweep_due:
        report()
        return f"The Crucible: tested {len(inbox)} inbox idea(s): " + ", ".join(
            f"{x['id']} {get(x['id'])['status']}" for x in inbox
        )

    # 2. explore untried settings on the tuning window only
    t0, t1 = GATE["degen"]["tune"]
    tried = {k for r in past for k in r["tried"]}
    tried.add(
        _key({k: v for k, v in inc.items() if k in ("name", "lev", "dip", "stop_pct", "tp_pct", "hold", "trend")})
    )
    batch = [s for s in sweep_space(inc) if _key(s) not in tried][: ROUND["sweep_max"]]
    inc_t = sim(H, inc, t0, t1)
    explored = [(s, sim(H, s, t0, t1)) for s in batch]

    # 3. at most one finalist goes to the gate
    eligible = sorted(
        [(s, r) for s, r in explored if _rules_ok(r) and r["final"] > inc_t["final"]], key=lambda x: -x[1]["final"]
    )
    eligible = not_gated(eligible)  # settings that already had their gate run are refused
    finalist = None
    if eligible:
        s, r = eligible[0]
        finalist = add(
            "degen",
            f"Round finalist: {_desc(s)}",
            {"strategy": s, "tune_keys": ["dip", "stop_pct"]},
            f"Crucible round {now:%Y-%m-%d}",
            f"Best of {len(batch)} explored settings on the tuning window ({_pct(r)} vs incumbent {_pct(inc_t)}).",
        )
        result = test_degen(finalist, H)
        if result["status"] not in NO_RUN:
            finalist["attempts"] += 1
        finish(finalist, result)

    fund = fund_round(now)  # the same discipline for stock strategies (fund.lab)
    past.append(
        {
            **fund,
            "time": now.isoformat(timespec="minutes"),
            "tried": [_key(s) for s in batch],
            "queued": [x["id"] for x in inbox],
            "finalist": finalist["id"] if finalist else None,
            "results": [
                {
                    "settings": _desc(s),
                    "tuning": round(r["final"] / L.START - 1, 4),
                    "trades": r["trades"],
                    "keeps": _rules_ok(r),
                }
                for s, r in explored
            ],
        }
    )
    DIR.mkdir(parents=True, exist_ok=True)
    F_ROUNDS.write_text(json.dumps(past, indent=2))
    space = len(sweep_space(inc))
    done = len({k for r in past for k in r["tried"]})
    _round_note(now, inc, inc_t, explored, inbox, finalist, done, space, fund)
    report()
    if not batch:
        return "The Crucible: the whole search space is explored; rounds now only test the inbox"
    ff = fund["fund_finalist"]
    return (
        f"The Crucible round {now:%Y-%m-%d}: {len(inbox)} inbox tested; Degen {len(batch)} explored ({done}/{space}), "
        + (f"finalist {finalist['id']} {get(finalist['id'])['status']}" if finalist else "no finalist")
        + f"; fund {len(fund['fund_tried'])} explored, "
        + (f"finalist {ff} {get(ff)['status']}" if ff else "no finalist")
    )


def _pct(r: dict) -> str:
    return f"{r['final'] / L.START - 1:+.1%}"


def _link(idea: dict) -> str:
    return f"[[Research/{note_name(idea)}|{idea['id']}]]"


def _row(s: dict, r: dict) -> str:
    win = "–" if r["win_rate"] is None else f"{r['win_rate']:.0%}"
    rr = "–" if r["rr"] is None else f"1:{r['rr']:.1f}"
    keeps = "✅" if _rules_ok(r) else "❌"
    return f"| {_desc(s)} | {_pct(r)} | {r['trades']} | {win} | {rr} | {keeps} |"


def _round_note(now, inc, inc_t, explored, queued, finalist, done, space, fund=None) -> None:
    """Research/Rounds/Round YYYY-MM-DD.md: what the round tried, and the finalist's verdict."""
    if finalist:
        fin = get(finalist["id"])
        head = CALLOUT.get(fin["status"], CALLOUT["UNTESTABLE"])
        headline = f"{head}: finalist {_link(fin)}\n> {fin['verdict']['summary']}"
    else:
        headline = (
            "> [!info] ℹ️ No finalist this round\n"
            "> Nothing explored beat the incumbent on the tuning window while keeping the Degen's rules."
        )
    inc_name = _desc(inc) if inc["name"] in SWEEP["name"] and "tp_pct" in inc else inc["name"]
    lines = [
        "---",
        "type: research-round",
        f"date: {now:%Y-%m-%d}",
        "tags: [research]",
        "cssclasses: [fund-research]",
        "---",
        f"# Crucible round {now:%Y-%m-%d %H:%M}",
        "",
        "Back to [[Research/The Crucible|The Crucible]]",
        "",
        headline,
        "",
        f"- **Incumbent:** {inc_name} · tuning window {_pct(inc_t)}",
        f"- **Queued ideas tested:** {', '.join(_link(get(x['id'])) for x in queued) or 'none'}",
        f"- **Explored so far:** {done} of {space} settings",
        "",
        "## Explored on the tuning window only (not proof)",
        "| Settings | Tuning result | Trades | Win rate | Risk:reward | Keeps the rules |",
        "|---|---|---|---|---|---|",
    ]
    lines += [_row(s, r) for s, r in sorted(explored, key=lambda x: -x[1]["final"])]
    if fund and fund["fund_tried"]:
        inc_f = fund["fund_incumbent_tune"]
        ff = get(fund["fund_finalist"]) if fund["fund_finalist"] else None
        lines += [
            "",
            "## Fund strategies, explored on 2016-2021 only (not proof)",
            (
                f"Finalist {_link(ff)}: **{ff['status']}**. {ff['verdict']['summary']}"
                if ff
                else "No finalist: nothing beat the live core's Sharpe AND profit on the tuning years."
            ),
            "",
            f"Live core (S1 Momentum): Sharpe {inc_f['sharpe']:.2f} · ${inc_f['end']:,.0f} from ${C.STARTING_CAPITAL:,.0f} · worst drop {inc_f['max_dd']:.0%}",
            "",
            f"| Strategy | Sharpe | ${C.STARTING_CAPITAL:,.0f} became | Worst drop | Trades |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {r['settings']} | {r['sharpe']:.2f} | ${r['end']:,.0f} | {r['max_dd']:.0%} | {r['trades']} |"
            for r in sorted(fund["fund_results"], key=lambda r: -r["sharpe"])
        ]
    folder = NOTES / "Rounds"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{round_name(now.isoformat(timespec='minutes'))}.md").write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------- fund arena: exploring with fund.lab
# Named variants of the stock strategies in fund/lab.py. The live core is "S1 Momentum" with wide stops and the SPY
# sleeve (RULES.md). Each entry: (lab strategy it starts from, changes, the setting nudged ±20% for robustness).
FUND_SWEEP = {
    "Momentum + max 2 per sector": ("S1 Momentum", {"sector_cap": 2}, "sector_cap"),
    "Momentum + 20-day re-entry wait after a stop": ("S1 Momentum", {"reentry_cooldown": 20}, "reentry_cooldown"),
    "Momentum, skip names >15% above the 50-day": ("S1 Momentum", {"max_ext50": 0.15}, "max_ext50"),
    "Momentum, skip names >25% above the 50-day": ("S1 Momentum", {"max_ext50": 0.25}, "max_ext50"),
    "Momentum, wider stops (5x ATR / 25%)": ("S1 Momentum", {"atr_mult": 5, "stop_pct": 0.25}, "atr_mult"),
    "Momentum, tighter stops (3.5x ATR / 18%)": ("S1 Momentum", {"atr_mult": 3.5, "stop_pct": 0.18}, "atr_mult"),
    "Momentum, sell after 180 days": ("S1 Momentum", {"max_hold": 180}, "max_hold"),
    "Momentum, only when RSI >= 50": ("S1 Momentum", {"min_rsi": 50}, "min_rsi"),
    "Trend quality as the core": ("S5 Trend quality", {}, "atr_mult"),
    "Pullback with wide stops (4x ATR / 20%)": ("S3 Pullback", {"atr_mult": 4, "stop_pct": 0.20}, "atr_mult"),
}
FUND_INCUMBENT = "S1 Momentum"


def _fund_run(base: str, changes: dict, start, end, nav: bool = False) -> dict:
    from . import lab

    res = lab.run(lab.variant(base, **changes), start, end)
    out = lab.summarize(res)
    r = {
        "sharpe": float(out["sharpe"]),
        "end": float(out["end_value"]),
        "max_dd": float(out["max_dd"]),
        "trades": int(len(res["trades"])),
    }
    if nav:  # daily returns for power/DSR; never stored (rounds.json is plain JSON)
        r["daily"] = res["nav"]["nav"].pct_change().dropna()
    return r


def _spy_sharpe(start, end) -> float:
    from . import lab, rules

    spy = lab.panels()["P"].spy["Close"]
    spy = spy[(spy.index >= pd.Timestamp(start)) & ((spy.index <= pd.Timestamp(end)) if end else True)]
    return float(rules.perf_stats(spy)["sharpe"])


def test_fund(
    idea: dict,
    base: str,
    changes: dict,
    knob: str,
    r: dict | None = None,
    common: dict | None = None,
    end: str | None = None,
    store: bool = True,
) -> dict:
    """The fund gate, every number from fund.lab: power check on the tuning window, then the unseen window vs the
    incumbent (S1 + `common`) and SPY, ±20% robustness. common: lab settings for BOTH sides (pins an older lab).
    store=False (record --dry): runs every step, even past NOT PROVABLE, and stores nothing."""
    from . import lab

    common = common or {}
    cand = {**common, **changes}
    if not (r and "daily" in r):
        r = _fund_run(base, cand, *lab.IS, nav=True)
    inc_t = _fund_run(FUND_INCUMBENT, common, *lab.IS, nav=True)
    last = lab.panels()["P"].close.index[-1]
    years = ((min(pd.Timestamp(end), last) if end else last) - pd.Timestamp(lab.OOS[0])).days / 365.25
    pw = power_check(r["daily"], inc_t["daily"], years, 252, "fund")
    print(f"  {idea['id']} {pw['line']} [unseen {lab.OOS[0]} to {end or 'now'}]", flush=True)
    if store and not pw["provable"]:
        result = not_provable(pw)
        result["numbers"] = {"tune": _lean(r), "incumbent_tune": _lean(inc_t)}
        idea["rules"] = idea["rules"] or {"lab_strategy": base, "changes": changes}
        finish(idea, result)
        return result
    oos = _fund_run(base, cand, lab.OOS[0], end, nav=True)
    inc_o = _fund_run(FUND_INCUMBENT, common, lab.OOS[0], end, nav=True)
    val = cand.get(knob, lab.STRATEGIES[base][knob])
    nudge = lambda v, k: max(1, round(v * k)) if isinstance(v, int) else v * k
    nudged = [
        _fund_run(base, {**cand, knob: nudge(val, k)}, lab.OOS[0], end)
        for k in (1 - GATE["robust_shift"], 1 + GATE["robust_shift"])
    ]
    spy_t, spy_o = _spy_sharpe(*lab.IS), _spy_sharpe(lab.OOS[0], end)
    a = argparse.Namespace(
        tune_sharpe=r["sharpe"],
        spy_tune_sharpe=spy_t,
        oos_sharpe=oos["sharpe"],
        oos_dd=oos["max_dd"],
        trades=oos["trades"],
        robust="yes" if all(x["sharpe"] > spy_o for x in nudged) else "no",
        inc_oos_sharpe=inc_o["sharpe"],
        inc_oos_dd=inc_o["max_dd"],
        spy_oos_sharpe=spy_o,
        dsr=edge_dsr(oos["daily"], inc_o["daily"], "fund", 252),
    )
    result = judge_fund(idea, a)
    result["power"] = pw  # store mode only gets here when provable; --dry shows it either way
    result["checks"].insert(
        0, ("Power: the test window can reach t = 2 and the DSR bar for the claimed edge", pw["provable"], pw["line"])
    )
    if not pw["provable"]:
        result["status"] = "NOT PROVABLE"
    result["numbers"] = {
        "tune": _lean(r),
        "incumbent_tune": _lean(inc_t),
        "unseen": _lean(oos),
        "incumbent_unseen": _lean(inc_o),
        "robust": nudged,
        "spy_tune": spy_t,
        "spy_unseen": spy_o,
        "common": common,
        "end": end,
    }
    if store:
        idea["rules"] = idea["rules"] or {"lab_strategy": base, "changes": changes}
        idea["attempts"] += 1
        finish(idea, result)
    return result


def fund_round(now: datetime) -> dict:
    """Explore untried FUND_SWEEP variants on 2016-2021 only; the best one (Sharpe above the incumbent's, profit
    at least the incumbent's) alone goes to 2022+ and the gate."""
    from . import lab

    tried = {k for r in rounds() for k in r.get("fund_tried", [])}
    batch = [n for n in FUND_SWEEP if n not in tried][: ROUND["sweep_max"]]
    if batch and not lab.ready():  # nothing is marked as tried, so a later round picks these up
        print("fund strategies skipped: no stock prices yet (scripts/run.sh mech downloads them)")
        batch = []
    if not batch:
        return {"fund_tried": [], "fund_results": [], "fund_finalist": None}
    inc_t = _fund_run(FUND_INCUMBENT, {}, *lab.IS)
    explored = {n: _fund_run(FUND_SWEEP[n][0], FUND_SWEEP[n][1], *lab.IS) for n in batch}
    eligible = [
        n
        for n, r in explored.items()
        if r["sharpe"] > inc_t["sharpe"]
        and r["end"] >= inc_t["end"]
        and r["max_dd"] >= inc_t["max_dd"] - GATE["fund"]["dd_slack"]
    ]
    finalist = None
    if eligible:
        name = max(eligible, key=lambda n: explored[n]["sharpe"])
        base, changes, knob = FUND_SWEEP[name]
        r = explored[name]
        finalist = add(
            "fund",
            f"Round finalist: {name}",
            {"lab_strategy": base, "changes": changes},
            f"Crucible round {now:%Y-%m-%d}",
            f"Best of {len(batch)} explored on 2016-2021 "
            f"(Sharpe {r['sharpe']:.2f} vs incumbent {inc_t['sharpe']:.2f}; ${r['end']:,.0f} vs ${inc_t['end']:,.0f}).",
        )
        test_fund(finalist, base, changes, knob, r)
    return {
        "fund_tried": batch,
        "fund_finalist": finalist["id"] if finalist else None,
        "fund_incumbent_tune": inc_t,
        "fund_results": [
            {
                "settings": n,
                "sharpe": round(r["sharpe"], 3),
                "end": round(r["end"]),
                "max_dd": round(r["max_dd"], 4),
                "trades": r["trades"],
            }
            for n, r in explored.items()
        ],
    }


# ---------------------------------------------------------------- the Crucible's pick for the Degen (option D)
def degen_pick() -> dict | None:
    """What the Crucible recommends when the Degen dies (his option D). He doesn't have to take it.

    1. The latest Degen idea that PASSED the gate, if any.
    2. Otherwise the tested Degen idea with the best unseen-window result that still made money, marked as not passed.
    3. Otherwise None (no D). Ideas with filters the live engine can't run (e.g. volume) are skipped.
    """
    tested = [
        x
        for x in ideas()
        if x["arena"] == "degen"
        and x["status"] in ("PASSED", "FAILED")
        and isinstance(x["rules"].get("strategy"), dict)
        and not x["rules"].get("filters")
        and x["rules"]["strategy"].get("name") in DG.MENU | DG.LIVE_RESEARCH
        and not x["rules"]["strategy"].get("short")
    ]
    # research-only strategies can't run live; LIVE_RESEARCH ones (tsmom) run through the same patched code they were tested on
    passed = [x for x in tested if x["status"] == "PASSED"]
    if passed:
        x = passed[-1]
        return {
            "id": x["id"],
            "passed": True,
            "strategy": x["rules"]["strategy"],
            "why": f"The Crucible's pick: {x['id']} passed every check of its gate",
        }
    unseen = lambda x: ((x.get("verdict") or {}).get("numbers") or {}).get("candidate_unseen", {}).get("final", 0)
    good = [x for x in tested if unseen(x) > L.START]
    if not good:
        return None
    x = max(good, key=unseen)
    return {
        "id": x["id"],
        "passed": False,
        "strategy": x["rules"]["strategy"],
        "why": f"The Crucible's best so far: {x['id']} made {unseen(x) / L.START - 1:+.1%} on unseen data but didn't pass its gate",
    }


def latest_round() -> dict | None:
    r = rounds()
    return r[-1] if r else None


# ---------------------------------------------------------------- placebo: how often does a NO-edge strategy pass?
# Gate audit. Builds strategies with no edge on purpose and runs them through the same checks as a real
# idea. Registers nothing, writes no notes: the result only goes to stdout and data/research/placebo_<arena>.json.
PLACEBO = "placebo"


def _u(seed: int, coin: str, ts) -> float:
    """Deterministic uniform in [0,1) for (seed, coin, hour): same draw in every window and every ±20% re-run."""
    x = (
        seed * 0x9E3779B97F4A7C15
        + L.COINS.index(coin) * 0xBF58476D1CE4E5B9
        + int(pd.Timestamp(ts).value // 3_600_000_000_000)
    ) & (2**64 - 1)
    for m in (0xBF58476D1CE4E5B9, 0x94D049BB133111EB):  # splitmix64 finalizer
        x = ((x ^ (x >> 30)) * m) & (2**64 - 1)
    return ((x ^ (x >> 31)) >> 11) / 2.0**53


def _patch_placebo() -> None:
    if getattr(L.signals, "_placebo", False):
        return
    base = L.signals

    def signals(strat, positions, closes, now):
        if strat.get("name") != PLACEBO:
            return base(strat, positions, closes, now)
        out_x, out_e = [], []
        for c in closes:
            held = positions.get(c)
            if held:
                if (pd.Timestamp(now) - pd.Timestamp(held["opened"])).total_seconds() / 3600 >= float(strat["hold"]):
                    out_x.append(("exit", c, "placebo time exit"))
            elif _u(int(strat["seed"]), c, now) < float(strat["p"]):
                out_e.append(("enter", c, "placebo random entry"))
        return out_x + out_e

    signals._placebo = True
    for k in ("_trend", "_short", "_patched", "_regime"):  # keep flags of patches already applied
        if getattr(base, k, False):
            setattr(signals, k, True)
    L.signals = signals


def placebo_degen(n: int, seed: int) -> list[dict]:
    """Random-entry Degen: enters a coin at a random hour with the incumbent's entry frequency; stop/target/hold as dip13."""
    inc = {k: v for k, v in DG.strategy().items() if not k.startswith(("set_", "reason"))}
    H, src = gate_hourly()
    print(f"  data: {src}", flush=True)
    t0, t1 = GATE["degen"]["tune"]
    # entry frequency of the incumbent: share of (coin, hour) bars whose 1h return is at or below -dip, tuning window
    hits = [
        ((df["Close"].pct_change() <= -float(inc.get("dip", 0.03))) & (df.index >= t0) & (df.index < t1)).sum()
        for df in H.values()
    ]
    bars = [((df.index >= t0) & (df.index < t1)).sum() for df in H.values()]
    p = sum(hits) / sum(bars)
    from . import research_regime as RG
    from . import research_trend as TR

    RG.patch_regime()
    TR.patch_trend()
    _patch_placebo()  # research patches first, placebo on top
    menu, DG.MENU = DG.MENU, DG.MENU | {PLACEBO}  # so test_degen's engine check accepts the name (in-process only)
    plan = {"hold": 48, "stop_pct": 0.02, "tp_pct": 0.06, **{k: v for k, v in inc.items() if v is not None}}
    out = []
    try:
        for i in range(n):
            s = {**plan, "name": PLACEBO, "p": p, "seed": seed + i}
            idea = {"id": "PLACEBO", "rules": {"strategy": s, "tune_keys": ["p", "stop_pct"]}}
            r = test_degen(idea, H, power_gate=False)  # every check runs; the power verdict is recorded beside it
            cu = r.get("numbers", {}).get("candidate_unseen", {})
            pr = bool(r.get("power", {}).get("provable"))
            full = r["status"] if r["status"] == "UNTESTABLE" or pr else "NOT PROVABLE"
            out.append(
                {
                    "seed": seed + i,
                    "status": full,
                    "status_without_power": r["status"],
                    "provable": pr,
                    "dsr": (r.get("dsr") or {}).get("dsr"),
                    "checks": [(c[0], bool(c[1]), c[2]) for c in r["checks"]],
                    "unseen_final": cu.get("final"),
                    "unseen_sharpe": cu.get("sharpe"),
                    "trades": cu.get("trades"),
                    "pooled_trades": r.get("numbers", {}).get("pooled", {}).get("candidate", {}).get("trades"),
                }
            )
            print(
                f"  degen placebo seed {seed + i}: {full} (without the power check: {r['status']})  DSR {out[-1]['dsr'] or 0:.2f}  "
                f"unseen {(cu.get('final') or 0) / L.START - 1:+.1%} Sharpe {cu.get('sharpe') or 0:.2f}  {cu.get('trades')} trades",
                flush=True,
            )
    finally:
        DG.MENU = menu
    print(f"  (entry probability per coin-hour p = {p:.4f}, matched to {inc['name']} dip {inc.get('dip')})")
    return out


def placebo_fund(n: int, seed: int) -> list[dict]:
    """Random-pick fund: lab S1 with the momentum ranking replaced by a seeded random order of the same eligible names."""
    from . import lab

    base, knob = FUND_INCUMBENT, "atr_mult"

    def rand_entry(sd):
        def ent(X, d):
            names = lab._uptrend(X, d)
            names = names[names].index
            rng = np.random.default_rng([sd, d.toordinal()])  # same order for a date in every run of this seed
            return pd.Series(rng.random(len(names)), index=names).sort_values(ascending=False)

        return ent

    inc_o = _fund_run(FUND_INCUMBENT, {}, *lab.OOS, nav=True)
    inc_t = _fund_run(FUND_INCUMBENT, {}, *lab.IS, nav=True)
    years = (lab.panels()["P"].close.index[-1] - pd.Timestamp(lab.OOS[0])).days / 365.25
    spy_t, spy_o = _spy_sharpe(*lab.IS), _spy_sharpe(*lab.OOS)
    val = lab.STRATEGIES[base][knob]
    out = []
    for i in range(n):
        ch = {"entry": rand_entry(seed + i)}
        r, oos = _fund_run(base, ch, *lab.IS, nav=True), _fund_run(base, ch, *lab.OOS, nav=True)
        pr = power_check(r["daily"], inc_t["daily"], years, 252, "fund")["provable"]
        nudged = [
            _fund_run(base, {**ch, knob: val * k}, *lab.OOS)
            for k in (1 - GATE["robust_shift"], 1 + GATE["robust_shift"])
        ]
        a = argparse.Namespace(
            tune_sharpe=r["sharpe"],
            spy_tune_sharpe=spy_t,
            oos_sharpe=oos["sharpe"],
            oos_dd=oos["max_dd"],
            trades=oos["trades"],
            robust="yes" if all(x["sharpe"] > spy_o for x in nudged) else "no",
            inc_oos_sharpe=inc_o["sharpe"],
            inc_oos_dd=inc_o["max_dd"],
            spy_oos_sharpe=spy_o,
            dsr=edge_dsr(oos["daily"], inc_o["daily"], "fund", 252),
        )
        res = judge_fund({"id": "PLACEBO"}, a)  # judge only: no finish(), nothing registered
        out.append(
            {
                "seed": seed + i,
                "status": res["status"] if pr else "NOT PROVABLE",
                "status_without_power": res["status"],
                "provable": pr,
                "dsr": a.dsr["dsr"],
                "checks": [(c[0], bool(c[1]), c[2]) for c in res["checks"]],
                "tune_sharpe": r["sharpe"],
                "unseen_sharpe": oos["sharpe"],
                "trades": oos["trades"],
            }
        )
        print(
            f"  fund placebo seed {seed + i}: {res['status']}  unseen Sharpe {oos['sharpe']:.2f} (incumbent {inc_o['sharpe']:.2f}, "
            f"SPY {spy_o:.2f})  tune {r['sharpe']:.2f}",
            flush=True,
        )
    return out


def placebo(arena: str, n: int, seed: int) -> str:
    rows = placebo_degen(n, seed) if arena == "degen" else placebo_fund(n, seed)
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / f"placebo_{arena}.json").write_text(json.dumps(rows, indent=1, default=str))
    names = [c[0] for c in rows[0]["checks"]] if rows else []
    lines = [
        f"Placebo ({arena}, n={len(rows)}, seed {seed}): false PASS {sum(r['status'] == 'PASSED' for r in rows)}/{len(rows)} "
        f"(full gate) · {sum(r.get('status_without_power') == 'PASSED' for r in rows)}/{len(rows)} without the power check · "
        f"{sum(r['status'] == 'NOT PROVABLE' for r in rows)} stopped as NOT PROVABLE"
    ]
    for k in names:
        lines.append(
            f"  {sum(dict((c[0], c[1]) for c in r['checks']).get(k, False) for r in rows):>3}/{len(rows)} passed: {k}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------- CLI
def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="fund.research")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("report")
    rd = sub.add_parser("round")
    rd.add_argument("--force", action="store_true")
    a = sub.add_parser("add")
    a.add_argument("arena")
    a.add_argument("title")
    a.add_argument("--rules", default="{}")
    a.add_argument("--source", default="")
    a.add_argument("--why", default="")
    u = sub.add_parser("untestable")
    u.add_argument("id")
    u.add_argument("reason")
    t = sub.add_parser("test")
    t.add_argument("id")
    t.add_argument("--retest", action="store_true")
    r = sub.add_parser("record")
    r.add_argument("id")
    r.add_argument("--retest", action="store_true")
    r.add_argument("--dry", action="store_true", help="run fund.lab and print; store nothing")
    r.add_argument("--base", default=None, help="JSON lab settings for both sides (default: the idea's rules['base'])")
    r.add_argument("--end", default=None, help="last day of the unseen window (default: latest data)")
    pl = sub.add_parser("placebo")
    pl.add_argument("kind", nargs="?", choices=["tweak"])
    pl.add_argument("--arena", choices=["degen", "fund"])
    pl.add_argument("--n", type=int, default=None)
    pl.add_argument("--seed", type=int, default=None)
    sub.add_parser("selftest")
    a = ap.parse_args(argv)

    if a.cmd in ("list", "report"):
        print(report())
    elif a.cmd == "round":
        print(research_round(a.force))
    elif a.cmd == "selftest":
        selftest()
    elif a.cmd == "placebo" and a.kind == "tweak":
        from . import gate as G

        o = G.tweak_placebo_fund(a.n or 12, 0 if a.seed is None else a.seed)
        print(
            f"Tweak placebo (fund, n={o['n']}): incumbent Sharpe {o['incumbent_sharpe']:.3f} DSR {o['incumbent_dsr']:.3f} "
            f"({o['n_trials']} trials). Pass the gate's bar (DSR of the edge ≥ {o['bar']}): {o['pass_edge']}/{o['n']} · "
            f"absolute DSR: {o['pass_abs']}/{o['n']} · old +margin: {o['pass_old_margin']}/{o['n']} · "
            f"{o['n'] - o['n_effective']} tweak(s) identical to the incumbent (tested nothing)"
        )
    elif a.cmd == "placebo":
        if not a.arena:
            sys.exit("placebo needs --arena degen|fund (or `placebo tweak`)")
        print(placebo(a.arena, a.n or 20, 1 if a.seed is None else a.seed))
    elif a.cmd == "record":
        idea = get(a.id)
        if idea["arena"] != "fund":
            sys.exit("degen ideas are tested with `test`")
        if idea["attempts"] and not (a.retest or a.dry):
            sys.exit(
                f"{idea['id']} was already tested; the unseen window is used once per idea. "
                "Changed the rules? Log it as a new idea. Must rerun? Use --retest (it counts as another test)."
            )
        if a.dry and not (
            idea["attempts"] or idea.get("status") in ("PASSED", "FAILED")
        ):  # dry peeks uncounted: reruns only
            sys.exit(
                f"{idea['id']} is untested: --dry would peek at the unseen window without counting the run. "
                "Judge it with `record` (it counts); --dry only reproduces ideas already tested."
            )
        rules = idea["rules"] or {}
        if not rules.get("lab_strategy"):
            sys.exit(
                f'{idea["id"]} has no lab rules. Set rules {{"lab_strategy": "S1 Momentum", "changes": {{...}}, '
                '"knob": "<setting nudged ±20%>"}} (numbers come from fund.lab, not typed by hand)'
            )
        changes = rules.get("changes") or {}
        knob = rules.get("knob") or next(iter(changes), "atr_mult")
        common = json.loads(a.base) if a.base else rules.get("base") or {}
        res = test_fund(idea, rules["lab_strategy"], changes, knob, common=common, end=a.end, store=not a.dry)
        if a.dry:
            n = res["numbers"]
            print(f"{idea['id']} (dry, nothing stored) {res['status']}: {res['summary']}")
            print(
                f"  tune Sharpe {n['tune']['sharpe']:.4f} (incumbent {n['incumbent_tune']['sharpe']:.4f}) · unseen Sharpe "
                f"{n['unseen']['sharpe']:.4f} (incumbent {n['incumbent_unseen']['sharpe']:.4f}, SPY {n['spy_unseen']:.4f}) · "
                f"trades {n['unseen']['trades']} · DSR {res['dsr']['dsr']:.3f} · old margin "
                f"{'pass' if res['old_margin']['would_pass'] else 'fail'}"
            )
            logged = (idea.get("verdict") or {}).get("numbers") or {}
            for k in ("tune", "unseen", "incumbent_unseen"):
                if isinstance(logged.get(k), dict) and k in n:
                    print(
                        f"  logged {k} Sharpe {logged[k]['sharpe']:.4f} -> rerun {n[k]['sharpe']:.4f} "
                        f"(diff {n[k]['sharpe'] - logged[k]['sharpe']:+.4f})"
                    )
    elif a.cmd == "add":
        idea = add(a.arena, a.title, json.loads(a.rules), a.source, a.why)
        write_note(idea)
        report()
        print(f"logged {idea['id']}")
    elif a.cmd == "untestable":
        idea = get(a.id)
        finish(idea, {"status": "UNTESTABLE", "summary": a.reason, "checks": [("Data check", False, a.reason)]})
    elif a.cmd == "test":
        idea = get(a.id)
        if idea["attempts"] and not a.retest:
            sys.exit(
                f"{idea['id']} was already tested; the unseen window is used once per idea. "
                "Changed the rules? Log it as a new idea. Must rerun? Use --retest (it counts as another test)."
            )
        if idea["arena"] != "degen":
            sys.exit("fund ideas are tested from fund.lab with `record`")
        result = test_degen(idea)
        if result["status"] not in NO_RUN:
            idea["attempts"] += 1  # only real test runs count toward the overfitting guard
        finish(idea, result)


def selftest() -> None:
    """Asserts on the round's dedupe and the power check. Writes nothing."""
    fresh = {"name": "dip13", "lev": 1.0, "dip": 0.0123, "stop_pct": 0.0077, "tp_pct": 0.0231, "hold": 7}
    assert not_gated([(fresh, {})]) == [(fresh, {})], "untested settings must pass the dedupe"
    real = ideas
    done = {"arena": "degen", "status": "FAILED", "attempts": 1, "rules": {"strategy": {**fresh, "lev": 2.0}}}
    globals()["ideas"] = lambda: [done]
    try:
        assert not_gated([(fresh, {})]) == [], "settings that went to the gate with other leverage must be refused"
    finally:
        globals()["ideas"] = real
    idx = pd.date_range("2020-01-01", periods=400, freq="D")
    g = np.random.default_rng(0)
    inc = pd.Series(g.normal(0, 0.01, len(idx)), index=idx)
    assert not power_check(inc, inc, 3, 365)["provable"], "zero edge is never provable"
    assert not power_check(inc - 0.001, inc, 3, 365)["provable"], "a negative edge is never provable"
    assert power_check(inc + 0.002 + g.normal(0, 0.002, len(idx)), inc, 3, 365)["provable"], (
        "a big steady edge is provable"
    )
    assert not_provable(power_check(inc, inc, 3, 365))["summary"].startswith("NOT PROVABLE (needs ∞ years)")
    z = g.normal(0, 1, len(idx))
    z = (z - z.mean()) / z.std()
    from . import gate as G

    G.n_trials_for = lambda *_: 63  # a fixed trial count: an empty ideas.json has none
    t2 = inc + 0.0004 + 0.006 * z  # tuning IR 1.27 exactly: t >= 2 over 5 yrs, short of the DSR bar
    assert power_check(t2, inc, 5, 365)["provable"] and not power_check(t2, inc, 5, 365, "degen")["provable"], (
        "an edge that reaches t = 2 but not the deflated bar must be NOT PROVABLE"
    )
    print("research selftest OK")


if __name__ == "__main__":
    main(sys.argv[1:])
