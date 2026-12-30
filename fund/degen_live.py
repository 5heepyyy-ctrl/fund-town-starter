"""Degen Alley, LIVE: hourly, 24/7 paper crypto trading across ALL FIVE markets at once.
A program, not an AI: zero tokens. NOT the fund.

Five slots (BTC, ETH, SOL, XRP, BNB). Every completed hour each coin is checked on its own
and can hold its own position (isolated margin = one slot of equity, times leverage):
  chase  long a coin while it's up over the last `look` hours (default 1) by more than `min_move`;
         exit when that turns negative
  trend  the same over a slower window (`look`, default 24h)
  trenddip  buy a sharp 1-hour drop (`dip`, default 2%) ONLY while the coin is above its `trend`-hour
            average (default 1200h = 50 days); take profit at +`tp_pct` (checked every hour on the high),
            stop at -`stop_pct`, give up after `hold` hours (default 48)
  dip13  the 1:3 strategy: buy a coin whose last hour fell `dip` (default 2%) or
         more; stop -`stop_pct` (1%), take-profit +`tp_pct` (3%), give up after `hold` hours (48)
  dip    buy a coin that just dropped more than `dip` (default 1%) in an hour; take profit when it's
         up `dip` from entry, or exit after 24h
  hodl   hold all five, equal slots
A liquidation wipes only that coin's slot. He DIES when total equity < 5% of the starting money: post-mortem, then
A/B/C/D plans (fund/degen_lab.py; D = the Crucible's pick) for the owner to pick on the degen page.

Each tick: risk on every open position for each new hour (funding, stop, liquidation on the low),
then exits and entries at the LIVE price (latest 1-minute quote) +/- slippage, plus fees.

CLI:
  python -m fund.degen_live tick | status | health | report
"""

from __future__ import annotations

import json
import os
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import yfinance as yf

from . import config as C
from . import degen as DG

DIR = DG.DIR
F_STATE, F_TRADES, F_NAV, F_LIVES = DIR / "state.json", DIR / "trades.csv", DIR / "nav.csv", DIR / "lives.json"
COINS = ["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "BNB-USD"]
SLOTS = len(COINS)
START = C.DEGEN_CAPITAL
BROKE = 0.05 * START  # below this he is finished
# futures costs: market orders 0.05% fee + 0.05% slippage, take-profit limit orders 0.02%, no slippage
FEE, SLIP, FEE_MAKER, MAINT = 0.0005, 0.0005, 0.0002, DG.MAINT
F_HEALTH = DIR / "health.json"
WIN_FLOOR, RR_FLOOR, WINDOW = 0.28, 2.0, 30
REVIEW_EVERY = 25  # probation: the Bastion reviews him every 25 closed trades (fund/degen_jail.py)
FUND_H = DG.FUNDING / 24
TRADE_COLS = ["time", "side", "coin", "qty", "price", "fee", "note", "life"]
NAV_COLS = ["time", "equity", "status", "coin", "btc_hold", "life"]


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------- data
HIST = 1201  # hours of closes the signals see (trenddip's 50-day average needs 1200)


def hourly(days: int = 60) -> dict[str, pd.DataFrame]:
    raw = yf.download(COINS, period=f"{days}d", interval="1h", group_by="ticker", progress=False, auto_adjust=False)
    out, cutoff = {}, now_utc() - timedelta(hours=1)
    for c in COINS:
        try:
            df = raw[c][["Open", "High", "Low", "Close"]].dropna()
        except KeyError:
            continue
        df.index = pd.to_datetime(df.index).tz_convert("UTC").tz_localize(None)
        out[c] = df[df.index <= cutoff]
    return out


def live_prices() -> dict[str, float]:
    raw = yf.download(COINS, period="1d", interval="1m", group_by="ticker", progress=False, auto_adjust=False)
    out = {}
    for c in COINS:
        try:
            s = raw[c]["Close"].dropna()
            if len(s):
                out[c] = float(s.iloc[-1])
        except KeyError:
            pass
    return out


# ---------------------------------------------------------------- per-coin signals
def signals(strat: dict, positions: dict, closes: dict[str, list], now) -> list[tuple[str, str, str]]:
    """List of (action, coin, reason) with action in {"exit", "enter"}. Exits come first."""
    name = strat.get("name", "chase")
    out_x, out_e = [], []
    for c, v in closes.items():
        held = positions.get(c)
        if name in ("chase", "trend"):
            L = int(strat.get("look", 1 if name == "chase" else 24))
            if len(v) <= L:
                continue
            r = v[-1] / v[-1 - L] - 1
            if held and r < 0:
                out_x.append(("exit", c, f"{c[:-4]} turned down {r:+.2%} over {L}h"))
            elif not held and r > float(strat.get("min_move", 0.0)):
                out_e.append(("enter", c, f"{c[:-4]} up {r:+.2%} over {L}h"))
        elif name == "dip":
            d = float(strat.get("dip", 0.01))
            if len(v) < 2:
                continue
            r1 = v[-1] / v[-2] - 1
            if held:
                gain = v[-1] / held["entry"] - 1
                age = (pd.Timestamp(now) - pd.Timestamp(held["opened"])).total_seconds() / 3600
                if gain >= d:
                    out_x.append(("exit", c, f"{c[:-4]} bounced {gain:+.2%}: take profit"))
                elif age >= 24:
                    out_x.append(("exit", c, f"{c[:-4]} no bounce in 24h"))
            elif r1 < -d:
                out_e.append(("enter", c, f"buying the dip in {c[:-4]} {r1:+.2%}"))
        elif name == "dip13":
            d, hold = float(strat.get("dip", 0.02)), float(strat.get("hold", 48))
            if held:
                age = (pd.Timestamp(now) - pd.Timestamp(held["opened"])).total_seconds() / 3600
                if age >= hold:
                    out_x.append(("exit", c, f"{c[:-4]} hit neither stop nor target in {hold:.0f}h"))
            elif len(v) >= 2 and v[-1] / v[-2] - 1 <= -d:
                out_e.append(("enter", c, f"{c[:-4]} dropped {v[-1] / v[-2] - 1:+.2%} in 1h: 1:3 dip buy"))
        elif name == "trenddip":
            d, T, hold = float(strat.get("dip", 0.02)), int(strat.get("trend", 1200)), float(strat.get("hold", 48))
            if held:
                age = (pd.Timestamp(now) - pd.Timestamp(held["opened"])).total_seconds() / 3600
                if age >= hold:
                    out_x.append(("exit", c, f"{c[:-4]} no bounce in {hold:.0f}h"))
            elif len(v) > T and v[-1] / v[-2] - 1 <= -d:
                avg = sum(v[-T:]) / T
                if v[-1] > avg:
                    out_e.append(
                        (
                            "enter",
                            c,
                            f"{c[:-4]} dropped {v[-1] / v[-2] - 1:+.2%} in 1h while above its {T // 24}-day average",
                        )
                    )
        elif name == "hodl":
            if not held:
                out_e.append(("enter", c, f"HODL {c[:-4]}"))
    return out_x + out_e


# ---------------------------------------------------------------- account mechanics (isolated margin per coin)
def fresh(life: int, cash: float = START) -> dict:
    from .degen_persona import make

    return {
        "cash": cash,
        "start": START,  # config reads it back, so a later change in town.toml can't move his goalposts
        "positions": {},
        "status": "ALIVE",
        "last_bar": None,
        "life": life,
        "life_started": now_utc().isoformat(timespec="minutes"),
        "fees_paid": 0.0,
        "funding_paid": 0.0,
        "liquidations": 0,
        "reloads": [],
        "mode": "live-hourly-multi",
        "persona": make(life),
        "reviewed_at": 0,
    }


def migrate(st: dict) -> dict:
    """Old one-coin state -> multi-position state (keeps cash, life and history); every Degen gets a character."""
    if "persona" not in st:
        from .degen_persona import make

        st["persona"] = make(st.get("life", 1))
    if "positions" in st:
        return st
    pos = {}
    if st.get("coin"):
        pos[st["coin"]] = {
            "qty": st["qty"],
            "entry": st["entry"],
            "collateral": st["collateral"],
            "lev": st["lev"],
            "opened": st.get("last_bar") or now_utc().isoformat(timespec="minutes"),
        }
    for k in ("coin", "qty", "entry", "collateral", "lev"):
        st.pop(k, None)
    st["positions"], st["mode"] = pos, "live-hourly-multi"
    return st


def pos_value(p: dict, price: float) -> float:
    if p.get("side", 1) < 0:  # a short (tsmom); readers outside a tick must value it right
        return max(0.0, p["collateral"] - p["qty"] * (price - p["entry"]))
    return max(0.0, p["collateral"] + p["qty"] * (price - p["entry"]))


def equity(st: dict, prices: dict) -> float:
    return st["cash"] + sum(pos_value(p, prices[c]) for c, p in st["positions"].items() if c in prices)


def close_pos(st, coin, price, note, when, log, maker=False):
    """maker=True: a resting limit order (take-profit): maker fee, no slippage."""
    p = st["positions"].pop(coin)
    px = price if maker else price * (1 - SLIP)
    val = p["collateral"] + p["qty"] * (px - p["entry"])
    fee = p["qty"] * px * (FEE_MAKER if maker else FEE)
    st["cash"] += max(0.0, val - fee)
    st["fees_paid"] += fee
    log(when, "SELL", coin, p["qty"], px, fee, note)


def open_pos(st, coin, price, lev, margin, note, when, log):
    margin = min(margin, st["cash"])
    if margin < 1:
        return
    px = price * (1 + SLIP)
    fee = margin * lev * FEE
    col = margin - fee
    st["cash"] -= margin
    st["fees_paid"] += fee
    st["positions"][coin] = {"qty": col * lev / px, "entry": px, "collateral": col, "lev": lev, "opened": str(when)}
    log(when, "BUY", coin, st["positions"][coin]["qty"], px, fee, f"{note} ({lev:g}x)")


def risk_hour(st, coin, bar, stop_pct, when, log, tp_pct=None):
    p = st["positions"].get(coin)
    if not p:
        return
    f = p["qty"] * p["entry"] * (1 - 1 / p["lev"]) * FUND_H
    p["collateral"] -= f
    st["funding_paid"] += f
    if stop_pct and bar["Low"] <= p["entry"] * (1 - stop_pct):
        close_pos(st, coin, min(p["entry"] * (1 - stop_pct), bar["Open"]), f"stop-loss {stop_pct:.0%}", when, log)
        return
    if tp_pct and bar["High"] >= p["entry"] * (1 + tp_pct):
        close_pos(
            st, coin, max(p["entry"] * (1 + tp_pct), bar["Open"]), f"take-profit +{tp_pct:.1%}", when, log, maker=True
        )
        return
    if p["collateral"] + p["qty"] * (bar["Low"] - p["entry"]) <= MAINT * p["qty"] * bar["Low"]:
        st["positions"].pop(coin)
        log(when, "LIQUIDATED", coin, p["qty"], float(bar["Low"]), 0.0, "margin call: this slot wiped")
        st["liquidations"] += 1


def slot_margin(st: dict, prices: dict) -> float:
    return equity(st, prices) / SLOTS


# ---------------------------------------------------------------- backtest (used by the A/B/C/D review)
def sim(H: dict, strat: dict, start: datetime) -> dict:
    """Hourly backtest from `start`: decide at each hour's close, fill at the next hour's open."""
    idx = sorted(set().union(*[set(df.index) for df in H.values()]))
    st, logs, orders, eqs = fresh(0), [], [], []
    log = lambda *a: logs.append(a)
    lev = float(strat.get("lev", 1))
    for i, ts in enumerate(idx):
        if ts < start or i < 73:
            continue
        bars = {c: H[c].loc[ts] for c in H if ts in H[c].index}
        opens = {c: float(b["Open"]) for c, b in bars.items()}
        for act, c, why in orders:
            if c not in bars:
                continue
            if act == "exit" and c in st["positions"]:
                close_pos(st, c, opens[c], why, ts, log)
            elif act == "enter" and c not in st["positions"]:
                open_pos(st, c, opens[c], lev, slot_margin(st, opens), why, ts, log)
        orders = []
        for c in list(st["positions"]):
            if c in bars:
                risk_hour(st, c, bars[c], strat.get("stop_pct"), ts, log, strat.get("tp_pct"))
        closes_now = {c: float(b["Close"]) for c, b in bars.items()}
        eqs.append(equity(st, closes_now))
        if eqs[-1] < BROKE:
            return {"final": eqs[-1], "dead": True, "trades": len(logs), "max_dd": -1.0}
        closes = {c: H[c]["Close"].loc[:ts].tail(HIST).tolist() for c in H}
        orders = signals(strat, st["positions"], closes, ts)
    e = np.array(eqs) if eqs else np.array([START])
    return {
        "final": float(e[-1]),
        "dead": False,
        "trades": len(logs),
        "max_dd": float((e / np.maximum.accumulate(e) - 1).min()),
    }


# ---------------------------------------------------------------- live
def load() -> dict:
    if not F_STATE.exists():
        return fresh(1)
    return migrate(json.loads(F_STATE.read_text()))


def save(st: dict) -> None:
    F_STATE.write_text(json.dumps(st, indent=2, default=str))


def _append(path, rows, cols):
    if not rows:
        return
    old = pd.read_csv(path) if path.exists() and path.stat().st_size > 0 else pd.DataFrame(columns=cols)
    pd.concat([old, pd.DataFrame(rows, columns=cols)], ignore_index=True).to_csv(path, index=False)


def holding_label(st: dict) -> str:
    ps = st["positions"]
    return "+".join(c[:-4] for c in ps) if ps else "CASH"


@contextmanager
def _locked():
    """Exclusive file lock so the hourly timer and the web page never run at once.
    Mac/Linux: flock. Windows: msvcrt byte-range lock on the first byte, waiting as long as it takes."""
    DIR.mkdir(parents=True, exist_ok=True)
    with open(DIR / ".lock", "a+") as fh:
        if os.name == "nt":
            import msvcrt

            while True:
                fh.seek(0)
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)  # itself retries for ~10 s before giving up
                    break
                except OSError:
                    time.sleep(1)
            try:
                yield
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh, fcntl.LOCK_EX)
            yield  # closing the file releases the lock


def tick() -> None:
    """One hourly step, under a file lock so the timer and the web page never run at once."""
    with _locked():
        _tick()


def logger(rows: list, life: int):
    """A trade logger that tags every fill with the Degen's number."""
    return lambda t, side, coin, qty, px, fee, note: rows.append(
        [pd.Timestamp(t).strftime("%Y-%m-%dT%H:%M"), side, coin, round(qty, 8), round(px, 6), round(fee, 4), note, life]
    )  # one time format


def risk_new_bars(st: dict, strat: dict, H: dict, log) -> list:
    """Funding, stop, take-profit and liquidation for every completed hour since his last one. Returns the new hours."""
    idx = sorted(set().union(*[set(df.index) for df in H.values()]))
    last = pd.Timestamp(st["last_bar"]) if st.get("last_bar") else None
    new = [ts for ts in idx if last is None or ts > last]
    if last is not None:
        for ts in new:
            for c in list(st["positions"]):
                if ts in H[c].index:
                    risk_hour(st, c, H[c].loc[ts], strat.get("stop_pct"), ts, log, strat.get("tp_pct"))
    if new:
        st["last_bar"] = new[-1].isoformat()
    return new


def decide(st: dict, strat: dict, H: dict, live: dict, when: str, log) -> None:
    """One decision on the latest completed hour, filled at the live price."""
    closes = {c: H[c]["Close"].tail(HIST).tolist() for c in H}
    lev = float(strat.get("lev", 3))
    for act, c, why in signals(strat, st["positions"], closes, when):
        if act == "exit" and c in st["positions"]:
            close_pos(st, c, live[c], why, when, log)
        elif act == "enter" and c not in st["positions"]:
            open_pos(st, c, live[c], lev, slot_margin(st, live), why, when, log)


def _tick() -> None:
    from . import degen_jail as JAIL
    from . import degen_lab as LAB
    from .research_regime import patch_regime

    patch_regime()  # same signal/short code the Crucible tested (tsmom); other strategies fall through unchanged
    st, strat = load(), DG.strategy()
    H, live = hourly(), live_prices()
    if not H or len(live) < len(COINS) or "BTC-USD" not in live:
        print("Data missing: skipped this hour (no trades on missing data).")
        save(st)
        return
    trades, when = [], now_utc().isoformat(timespec="minutes")
    log = logger(trades, st["life"])
    new = risk_new_bars(st, strat, H, log)
    eq = equity(st, live)
    if st["status"] == "ALIVE" and eq < BROKE:
        for c in list(st["positions"]):
            close_pos(st, c, live[c], "bled out", when, log)
        st["status"] = "BROKE"
    if st["status"] == "ALIVE":  # the Bastion's review, every 25 closed trades
        h = health(st, strat, write=False)
        if h["review_due"]:
            if h["verdict"] == "OFF TARGET":
                _append(F_TRADES, trades, TRADE_COLS)
                trades.clear()
                st = JAIL.jail_alley(st, strat, eq, h["why"], H, live, when)
            else:
                st["reviewed_at"] = h["trades"]  # passed: next review after 25 more trades
                print(f"REVIEW passed at {h['trades']} trades: {h['why']}")
    if st["status"] in ("REKT", "BROKE"):
        _append(F_TRADES, trades, TRADE_COLS)
        trades.clear()
        LAB.analyze_trades()
        cause = f"bled out (${eq:,.2f})"
        postmortem(st, cause, strat)
        JAIL.event("death", st, f"died: {cause}. Left his handbook to the next Degen.")
        LAB.make_options(H, strat, cause, st["life"])
        st["status"] = "AWAITING_PICK"
        st["vacant_reason"] = "died"
        print(f"DEAD ({cause}). Options A/B/C/D ready on the degen page; waiting for the owner's pick.")
    if st["status"] == "AWAITING_PICK" and LAB.F_OPTIONS.exists():
        d = json.loads(LAB.F_OPTIONS.read_text())
        if not d.get("picked") and LAB.deadline_passed(d):
            LAB.pick(d["recommended"], "auto (deadline passed)")
            d = json.loads(LAB.F_OPTIONS.read_text())
        if d.get("picked") and d["picked"] != "-":
            st = _reload_with(st, d)
            strat = DG.strategy()
            log = logger(trades, st["life"])
            new = new or [True]
    st, strat, jail_rows = JAIL.tick_cells(H, live, when, st, strat)  # jailed Degens trade too; probation verdicts
    trades += jail_rows
    log = logger(trades, st["life"])
    if st["status"] == "ALIVE" and new:  # one decision per completed hour
        decide(st, strat, H, live, when, log)
    st.setdefault("btc_base", live["BTC-USD"])
    st.setdefault("opened", when)
    eq = equity(st, live)
    _append(F_TRADES, trades, TRADE_COLS)
    _append(
        F_NAV,
        [
            [
                when,
                round(eq, 2),
                st["status"],
                holding_label(st),
                round(START * live["BTC-USD"] / st["btc_base"], 2),
                st["life"],
            ]
        ],
        NAV_COLS,
    )
    save(st)
    for t in trades:
        print(f"#{t[7]} {t[0]} {t[1]} {t[2]} @ {t[4]} fee ${t[5]} ({t[6]})")
    LAB.analyze_trades()
    health()
    status()


def health(st: dict | None = None, strat: dict | None = None, write: bool = True) -> dict:
    """Per-trade scorecard against his targets: rolling win rate and realised risk:reward over the
    last 30 closed trades of this Degen's CURRENT strategy, plus how close the Bastion's next review is."""
    from . import degen_lab as LAB

    notes = json.loads(LAB.F_NOTES.read_text()) if LAB.F_NOTES.exists() else []
    st = st or load()
    s = strat or DG.strategy()
    since = s.get("set_at") or s.get("set_on") or ""
    mine = [n for n in notes if n["opened_at"] >= since and n.get("life") == st["life"]]  # his trades, this strategy
    last = mine[-WINDOW:]
    wins = [n["pnl_on_margin"] for n in last if n["pnl_on_margin"] > 0]
    losses = [-n["pnl_on_margin"] for n in last if n["pnl_on_margin"] <= 0]
    win = len(wins) / len(last) if last else None
    rr = (sum(wins) / len(wins)) / (sum(losses) / len(losses)) if wins and losses else None
    if len(last) < 10:
        verdict, why = "WARMING UP", f"{len(last)} trades so far; judged from 10"
    elif win < WIN_FLOOR or (rr is not None and rr < RR_FLOOR):
        verdict = "OFF TARGET"
        why = "; ".join(
            x
            for x in (
                f"win rate {win:.0%} < {WIN_FLOOR:.0%}" if win < WIN_FLOOR else "",
                f"risk:reward 1:{rr:.1f} < 1:{RR_FLOOR:g}" if rr is not None and rr < RR_FLOOR else "",
            )
            if x
        )
    else:
        verdict, why = "ON TARGET", f"win rate {win:.0%}, risk:reward 1:{rr:.1f}" if rr else f"win rate {win:.0%}"
    h = {
        "time": now_utc().isoformat(timespec="minutes"),
        "strategy": s.get("name"),
        "since": since,
        "trades": len(mine),
        "window": len(last),
        "bets": len({n["opened_at"] for n in mine}),  # same-hour entries are one bet on one dip
        "win_rate": win,
        "rr": rr,
        "net_on_margin": round(sum(n["pnl_on_margin"] for n in last), 4) if last else 0.0,
        "verdict": verdict,
        "why": why,
        "review_every": REVIEW_EVERY,
        "trades_to_review": max(0, st.get("reviewed_at", 0) + REVIEW_EVERY - len(mine)),
        "review_due": len(mine) >= st.get("reviewed_at", 0) + REVIEW_EVERY,
        "targets": {"win_floor": WIN_FLOOR, "rr_floor": RR_FLOOR, "rr_target": 3.0},
    }
    if write:
        DIR.mkdir(parents=True, exist_ok=True)
        F_HEALTH.write_text(json.dumps(h, indent=2))
    return h


def postmortem(st: dict, cause: str, strat: dict) -> None:
    """His handbook entry (lives.json): strategy, results and the lesson. Every later Degen inherits it."""
    from . import degen_lab as LAB

    LAB.analyze_trades()
    nav = pd.read_csv(F_NAV) if F_NAV.exists() else pd.DataFrame(columns=NAV_COLS)
    ln = nav[nav.life == st["life"]] if len(nav) else nav
    tr = (
        pd.read_csv(F_TRADES)
        if F_TRADES.exists() and F_TRADES.stat().st_size > 60
        else pd.DataFrame(columns=TRADE_COLS)
    )
    lt = tr[tr.life == st["life"]] if len(tr) else tr
    notes = [
        n for n in (json.loads(LAB.F_NOTES.read_text()) if LAB.F_NOTES.exists() else []) if n.get("life") == st["life"]
    ]
    wins = [n for n in notes if n["pnl_on_margin"] > 0]
    best = max(notes, key=lambda n: n["pnl_on_margin"]) if notes else None
    worst = min(notes, key=lambda n: n["pnl_on_margin"]) if notes else None
    s_ = {
        k: v
        for k, v in strat.items()
        if k in ("name", "lev", "stop_pct", "tp_pct", "dip", "hold", "look", "min_move", "trend")
    }
    desc = f"{s_.get('name')} {s_.get('lev')}x" + (f", stop {s_['stop_pct']:.1%}" if s_.get("stop_pct") else "")
    lesson = (
        f"{desc}: {cause} after {len(notes)} closed trades"
        + (f", won {len(wins) / len(notes):.0%}" if notes else "")
        + ". These exact settings are retired."
    )
    lives = json.loads(F_LIVES.read_text()) if F_LIVES.exists() else []
    lives.append(
        {
            "life": st["life"],
            "name": (st.get("persona") or {}).get("name"),
            "strategy": strat,
            "started": st.get("life_started"),
            "ended": now_utc().isoformat(timespec="minutes"),
            "cause": cause,
            "peak_equity": float(ln.equity.max()) if len(ln) else None,
            "trades": int(len(lt)),
            "closed_trades": len(notes),
            "win_rate": round(len(wins) / len(notes), 3) if notes else None,
            "best": f"{best['coin'][:-4]} {best['pnl_on_margin']:+.1%}" if best else None,
            "worst": f"{worst['coin'][:-4]} {worst['pnl_on_margin']:+.1%}" if worst else None,
            "liquidated_slots": int((lt.side == "LIQUIDATED").sum()) if len(lt) else 0,
            "fees": round(float(lt.fee.sum()) if len(lt) else 0.0, 2),
            "lesson": lesson,
        }
    )
    F_LIVES.write_text(json.dumps(lives, indent=2))


def _reload_with(st: dict, d: dict) -> dict:
    opt = next(o for o in d["options"] if o["label"] == d["picked"])
    s_ = opt["strategy"]
    DG.set_strategy(
        s_["name"],
        float(s_["lev"]),
        s_.get("stop_pct"),
        f"option {d['picked']} ({opt['idea'].split(':')[0]}) after life {d['after_life']}, picked by {d['picked_by']}",
        by=d["picked_by"],
        extra=s_,
    )
    from . import degen_jail as JAIL

    new = fresh(JAIL.next_life(st))
    new["reloads"] = st.get("reloads", []) + [
        {
            "time": now_utc().isoformat(timespec="minutes"),
            "amount": START,
            "by": d["picked_by"],
            "option": d["picked"],
            "after_life": st["life"],
        }
    ]
    for k in ("fees_paid", "funding_paid", "liquidations", "btc_base", "opened", "last_bar"):
        if k in st:
            new[k] = st[k]
    JAIL.event(
        "arrive", new, f"moved into the alley with plan {d['picked']} and the handbook of every Degen before him"
    )
    print(f"Reloaded ${START:,.0f} as #{new['life']} {new['persona']['name']} with option {d['picked']}: {s_}")
    return new


def apply_pick(label: str, by: str = "owner") -> dict:
    from . import degen_lab as LAB

    opt = LAB.pick(label, by)
    tick()
    return opt


def flatten(reason: str) -> None:
    """Close every open position at the live price (used when the owner switches strategy)."""
    with _locked():
        st, live, trades = load(), live_prices(), []
        when = now_utc().isoformat(timespec="minutes")
        log = lambda t, side, coin, qty, px, fee, note: trades.append(
            [str(t), side, coin, round(qty, 8), round(px, 6), round(fee, 4), note, st["life"]]
        )
        for c in list(st["positions"]):
            if c in live:
                close_pos(st, c, live[c], reason, when, log)
        _append(F_TRADES, trades, TRADE_COLS)
        save(st)
        for t in trades:
            print(f"{t[0]} {t[1]} {t[2]} @ {t[4]} fee ${t[5]} ({t[6]})")
    from . import degen_lab as LAB

    LAB.analyze_trades()
    health()


def status() -> None:
    from . import degen_jail as JAIL

    st = load()
    nav = pd.read_csv(F_NAV) if F_NAV.exists() else None
    nav = nav[nav.life == st["life"]] if nav is not None and len(nav) else nav
    last = nav.iloc[-1] if nav is not None and len(nav) else None
    s = DG.strategy()
    for c in JAIL.summary():
        print(
            f"JAIL #{c['life']} {c['persona']['name'] if c['persona'] else ''}: equity ${c['equity']:,.2f} "
            f"({c['since_jail']:+.1%} since jailed), probation until {c['probation_until']} UTC"
        )
    print(
        f"DEGEN [life {st['life']} · {st['status']}] equity ${last.equity if last is not None else st['cash']:,.2f} | "
        f"holding {holding_label(st)} ({len(st['positions'])}/{SLOTS} slots) | strategy {s['name']} {s['lev']:g}x "
        f"stop {s.get('stop_pct') or 'none'} | cash ${st['cash']:,.2f} | fees ${st['fees_paid']:,.2f} "
        f"funding ${st['funding_paid']:,.2f} | slot liquidations {st['liquidations']} | reloads {len(st.get('reloads', []))}"
    )


def report() -> dict:
    st = load()
    if not F_NAV.exists():
        return {"note": "the Degen has not traded yet: run python -m fund.degen_live tick"}
    nav = pd.read_csv(F_NAV)
    nav["time"] = pd.to_datetime(nav["time"], format="mixed")
    end = nav.time.max()
    wk = nav[nav.time > end - pd.Timedelta(days=7)]
    tr = (
        pd.read_csv(F_TRADES)
        if F_TRADES.exists() and F_TRADES.stat().st_size > 60
        else pd.DataFrame(columns=TRADE_COLS)
    )
    if len(tr):
        tr["time"] = pd.to_datetime(tr["time"], format="mixed")
        tr = tr[tr.time > end - pd.Timedelta(days=7)]
    lives = json.loads(F_LIVES.read_text()) if F_LIVES.exists() else []
    died = [l for l in lives if pd.Timestamp(l["ended"]) > end - pd.Timedelta(days=7)]
    rep = {
        "week_ending": end.isoformat(timespec="minutes"),
        "strategy_now": DG.strategy(),
        "life_now": st["life"],
        "lives_lost_this_week": len(died),
        "deaths": [{"life": l["life"], "cause": l["cause"], "strategy": l["strategy"]} for l in died],
        "survived_week": not died,
        "equity_now": float(wk.equity.iloc[-1]) if len(wk) else None,
        "open_positions": list(st["positions"]),
        "trades": int(len(tr)),
        "slot_liquidations": int((tr.side == "LIQUIDATED").sum()) if len(tr) else 0,
        "fees": round(float(tr.fee.sum()) if len(tr) else 0.0, 2),
        "btc_hold_now": float(wk.btc_hold.iloc[-1]) if len(wk) else None,
    }
    wkdir = DIR / "weekly"
    wkdir.mkdir(exist_ok=True)
    (wkdir / f"{end.date().isoformat()}.json").write_text(json.dumps(rep, indent=2, default=str))
    return rep


if __name__ == "__main__":
    cmd = (sys.argv[1:] or ["tick"])[0]
    if cmd == "tick":
        tick()
    elif cmd == "status":
        status()
    elif cmd == "health":
        print(json.dumps(health(), indent=2))
    elif cmd == "report":
        print(json.dumps(report(), indent=2, default=str))
    else:
        print(__doc__)
    sys.exit(0)
