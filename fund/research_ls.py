"""Research-only long/short Degen strategies + a funding-rate signal.

The live menu is long-only. `patch_ls()` swaps short-capable engine functions into
fund.degen_live INSIDE THIS PROCESS ONLY, so fund.research's sim and gate (robustness shifts, every A-grade price
source) test these with the live engine's costs. Long positions still run the live code untouched.

Short mechanics (mirror of the live engine): sell at price - slippage, buy back at price + slippage (take-profit =
maker, no slippage), stop on the hour's HIGH, take-profit on the hour's LOW, liquidation on the HIGH, and the same
funding charge as a long (conservative: in real perps shorts usually RECEIVE funding when it's positive).
A signal opens a short by starting its reason with "SHORT|".

    .venv/bin/python -m fund.research_ls tune brk_ls|dip_ls|fundrev
    .venv/bin/python -m fund.research_ls gate <idea id> ...
"""

from __future__ import annotations

import itertools
import json
import sys

import pandas as pd

from . import degen_live as L
from . import research as R
from . import research_strats as X

NAMES_LS = ("brk_ls", "dip_ls", "fundrev")
_FUNDING: dict[str, pd.Series] = {}


def funding() -> dict[str, pd.Series]:
    """Binance perp funding (every 8h) from the Archive."""
    if not _FUNDING:
        for c in ("BTC", "ETH", "SOL", "XRP", "BNB"):
            df = pd.read_csv(R.C.DATA / "lab" / "funding" / "binance" / f"{c}.csv", parse_dates=["time"])
            _FUNDING[f"{c}-USD"] = df.set_index("time")["rate"].sort_index()
    return _FUNDING


def _rate(c: str, now) -> float | None:
    """Last funding rate settled at or before `now` (no look-ahead)."""
    s = funding().get(c)
    if s is None:
        return None
    j = s.index.searchsorted(pd.Timestamp(now), side="right") - 1
    return float(s.iloc[j]) if j >= 0 else None


def ls_signals(strat: dict, positions: dict, closes: dict, now) -> list:
    name = strat["name"]
    out_x, out_e = [], []
    for c, v in closes.items():
        held, coin = positions.get(c), c[:-4]
        side = held.get("side", 1) if held else 0
        if name == "brk_ls":
            # breakout both ways: long a new N-hour high in an uptrend, short a new N-hour low in a downtrend
            N, T, Xm = int(strat["look"]), int(strat.get("trend", 1200)), int(strat.get("exit_ma", 24))
            if len(v) < max(N + 1, T, Xm):
                continue
            xma, tma = sum(v[-Xm:]) / Xm, sum(v[-T:]) / T
            if held:
                if (side > 0 and v[-1] < xma) or (side < 0 and v[-1] > xma):
                    out_x.append(("exit", c, f"{coin} crossed its {Xm}h average: trend reversing"))
                elif X._age(held, now) >= float(strat.get("hold", 240)):
                    out_x.append(("exit", c, f"{coin} breakout time exit"))
            elif strat.get("longs", True) and v[-1] > max(v[-N - 1 : -1]) and v[-1] > tma:
                out_e.append(("enter", c, f"{coin} broke its {N}h high in an uptrend"))
            elif strat.get("shorts", True) and v[-1] < min(v[-N - 1 : -1]) and v[-1] < tma:
                out_e.append(("enter", c, f"SHORT|{coin} broke its {N}h low in a downtrend"))
        elif name == "dip_ls":
            # dip13 both ways: buy a sharp 1h drop, short a sharp 1h pop
            d, hold = float(strat.get("dip", 0.02)), float(strat.get("hold", 48))
            if held:
                if X._age(held, now) >= hold:
                    out_x.append(("exit", c, f"{coin} time exit"))
            elif len(v) >= 2:
                r1 = v[-1] / v[-2] - 1
                if strat.get("longs", True) and r1 <= -d:
                    out_e.append(("enter", c, f"{coin} dropped {r1:+.2%} in 1h: dip buy"))
                elif strat.get("shorts", True) and r1 >= d:
                    out_e.append(("enter", c, f"SHORT|{coin} popped {r1:+.2%} in 1h: fade it"))
        elif name == "fundrev":
            # crowded positioning: very positive funding = crowded longs -> short; very negative -> long.
            # Optional trend filter: only short below / only long above the T-hour average.
            hi, hold = float(strat["thr"]), float(strat.get("hold", 72))
            r = _rate(c, now)
            if held:
                if X._age(held, now) >= hold:
                    out_x.append(("exit", c, f"{coin} funding trade time exit"))
            elif r is not None:
                T = int(strat.get("trend", 0))
                up = None if not T or len(v) < T else v[-1] > sum(v[-T:]) / T
                if r >= hi and strat.get("shorts", True) and up is not True:
                    out_e.append(("enter", c, f"SHORT|{coin} funding {r:+.4%}: crowded longs"))
                elif r <= -hi and strat.get("longs", True) and up is not False:
                    out_e.append(("enter", c, f"{coin} funding {r:+.4%}: crowded shorts"))
    return out_x + out_e


def patch_ls() -> None:
    X.patch()
    if getattr(L.open_pos, "_ls", False):
        return
    base_sig, base_open, base_close, base_risk, base_val = L.signals, L.open_pos, L.close_pos, L.risk_hour, L.pos_value

    def signals(strat, positions, closes, now):
        if strat.get("name") in NAMES_LS:
            return ls_signals(strat, positions, closes, now)
        return base_sig(strat, positions, closes, now)

    def pos_value(p, price):
        if p.get("side", 1) > 0:
            return base_val(p, price)
        return max(0.0, p["collateral"] - p["qty"] * (price - p["entry"]))

    def open_pos(st, coin, price, lev, margin, note, when, log):
        if not note.startswith("SHORT|"):
            return base_open(st, coin, price, lev, margin, note, when, log)
        margin = min(margin, st["cash"])
        if margin < 1:
            return
        px = price * (1 - L.SLIP)
        fee = margin * lev * L.FEE
        col = margin - fee
        st["cash"] -= margin
        st["fees_paid"] += fee
        st["positions"][coin] = {
            "qty": col * lev / px,
            "entry": px,
            "collateral": col,
            "lev": lev,
            "opened": str(when),
            "side": -1,
        }
        log(when, "SHORT", coin, st["positions"][coin]["qty"], px, fee, f"{note[6:]} ({lev:g}x)")

    def close_pos(st, coin, price, note, when, log, maker=False):
        p = st["positions"][coin]
        if p.get("side", 1) > 0:
            return base_close(st, coin, price, note, when, log, maker)
        st["positions"].pop(coin)
        px = price if maker else price * (1 + L.SLIP)
        val = p["collateral"] - p["qty"] * (px - p["entry"])
        fee = p["qty"] * px * (L.FEE_MAKER if maker else L.FEE)
        st["cash"] += max(0.0, val - fee)
        st["fees_paid"] += fee
        log(when, "COVER", coin, p["qty"], px, fee, note)

    def risk_hour(st, coin, bar, stop_pct, when, log, tp_pct=None):
        p = st["positions"].get(coin)
        if not p or p.get("side", 1) > 0:
            return base_risk(st, coin, bar, stop_pct, when, log, tp_pct)
        f = p["qty"] * p["entry"] * (1 - 1 / p["lev"]) * L.FUND_H
        p["collateral"] -= f
        st["funding_paid"] += f
        if stop_pct and bar["High"] >= p["entry"] * (1 + stop_pct):
            close_pos(st, coin, max(p["entry"] * (1 + stop_pct), bar["Open"]), f"stop-loss {stop_pct:.0%}", when, log)
            return
        if tp_pct and bar["Low"] <= p["entry"] * (1 - tp_pct):
            close_pos(
                st,
                coin,
                min(p["entry"] * (1 - tp_pct), bar["Open"]),
                f"take-profit +{tp_pct:.1%}",
                when,
                log,
                maker=True,
            )
            return
        if p["collateral"] - p["qty"] * (bar["High"] - p["entry"]) <= L.MAINT * p["qty"] * bar["High"]:
            st["positions"].pop(coin)
            log(when, "LIQUIDATED", coin, p["qty"], float(bar["High"]), 0.0, "margin call: this slot wiped")
            st["liquidations"] += 1

    open_pos._ls = True
    L.signals, L.open_pos, L.close_pos, L.risk_hour, L.pos_value = signals, open_pos, close_pos, risk_hour, pos_value


def grids() -> dict[str, list[dict]]:
    g = {"brk_ls": [], "dip_ls": [], "fundrev": []}
    for lev, look, stop, xma, longs in itertools.product((1.0, 2.0), (96, 240), (0.05, 0.08), (24, 72), (True, False)):
        g["brk_ls"].append(
            {
                "name": "brk_ls",
                "lev": lev,
                "look": look,
                "trend": 1200,
                "exit_ma": xma,
                "stop_pct": stop,
                "tp_pct": round(3 * stop, 4),
                "hold": 240,
                "longs": longs,
                "shorts": True,
            }
        )
    for lev, dip, stop, hold, longs in itertools.product(
        (1.0, 2.0), (0.02, 0.025, 0.03), (0.01, 0.015), (24, 48), (True, False)
    ):
        g["dip_ls"].append(
            {
                "name": "dip_ls",
                "lev": lev,
                "dip": dip,
                "stop_pct": stop,
                "tp_pct": round(3 * stop, 4),
                "hold": hold,
                "longs": longs,
                "shorts": True,
            }
        )
    for lev, thr, stop, hold, trend in itertools.product(
        (1.0, 2.0), (0.0002, 0.0004, 0.0008), (0.03, 0.06), (24, 72), (0, 1200)
    ):
        g["fundrev"].append(
            {
                "name": "fundrev",
                "lev": lev,
                "thr": thr,
                "stop_pct": stop,
                "tp_pct": round(3 * stop, 4),
                "hold": hold,
                "trend": trend,
            }
        )
    return g


def tune(fam: str) -> None:
    patch_ls()
    H = R.hourly_with_volume()
    t0, t1 = R.GATE["degen"]["tune"]
    rows = []
    for s in grids()[fam]:
        r = R.sim(H, s, t0, t1)
        rows.append(
            {
                "strat": s,
                "final": r["final"],
                "trades": r["trades"],
                "win": r["win_rate"],
                "rr": r["rr"],
                "dd": r["max_dd"],
            }
        )
    rows.sort(key=lambda x: -x["final"])
    R.DIR.mkdir(parents=True, exist_ok=True)
    (R.DIR / f"tuning_extra_{fam}.json").write_text(json.dumps(rows, indent=1, default=str))
    print(f"== {fam}: profitable {sum(x['final'] > L.START for x in rows)}/{len(rows)} on the tuning window")
    for x in rows[:10]:
        ok = (x["win"] or 0) >= R.GATE["degen"]["min_win"] and (x["rr"] or 0) >= R.GATE["degen"]["min_rr"]
        print(
            f"  ${x['final']:>8.2f} tr {x['trades']:>4} win {(x['win'] or 0):.0%} rr {(x['rr'] or 0):.2f} "
            f"dd {x['dd']:+.0%} {'OK' if ok else '  '} {json.dumps({k: v for k, v in x['strat'].items() if k != 'name'})}"
        )


if __name__ == "__main__":
    if sys.argv[1] == "tune":
        tune(sys.argv[2])
    elif sys.argv[1] == "gate":
        patch_ls()
        X.gate(sys.argv[2:])
