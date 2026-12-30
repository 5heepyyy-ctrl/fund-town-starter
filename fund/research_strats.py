"""Research-only Degen strategies: moving-average crossover, RSI, scalping.

NOT on the live menu. `patch()` wraps fund.degen_live.signals in-process so fund.research's sim (and the
gate, the robustness shifts and the A-grade price sources) can backtest these names with the live engine's
exact mechanics and costs. The live hourly Degen never runs these names.

    .venv/bin/python -m fund.research_strats tune            # sweep each family on the TUNING window only
    .venv/bin/python -m fund.research_strats gate <idea id> ...   # run logged ideas through the Crucible gate
"""

from __future__ import annotations

import itertools
import json
import sys
import time

import pandas as pd

from . import degen_live as L
from . import research as R

NAMES = ("macross", "rsi", "scalp", "breakout", "bollinger", "macdbb")


def _age(held: dict, now) -> float:
    return (pd.Timestamp(now) - pd.Timestamp(held["opened"])).total_seconds() / 3600


def _rsi(v: list, n: int) -> float | None:
    """Simple-average RSI over the last n hourly changes (Cutler's RSI)."""
    if len(v) <= n:
        return None
    up = dn = 0.0
    for a, b in zip(v[-n - 1 : -1], v[-n:]):
        d = b - a
        if d > 0:
            up += d
        else:
            dn -= d
    if dn == 0:
        return 100.0
    return 100 - 100 / (1 + up / dn)


def extra_signals(strat: dict, positions: dict, closes: dict, now) -> list:
    name = strat["name"]
    out_x, out_e = [], []
    for c, v in closes.items():
        held = positions.get(c)
        coin = c[:-4]
        if name == "macross":
            f, s = int(strat["fast"]), int(strat["slow"])
            if len(v) < s + 1:
                continue
            fm, sm = sum(v[-f:]) / f, sum(v[-s:]) / s
            fp, sp = sum(v[-f - 1 : -1]) / f, sum(v[-s - 1 : -1]) / s
            if held:
                if fm < sm:
                    out_x.append(("exit", c, f"{coin} {f}h average crossed below {s}h"))
                elif strat.get("hold") and _age(held, now) >= float(strat["hold"]):
                    out_x.append(("exit", c, f"{coin} time exit"))
            elif fp <= sp and fm > sm:
                out_e.append(("enter", c, f"{coin} {f}h average crossed above {s}h"))
        elif name == "rsi":
            n = int(strat.get("n", 14))
            r = _rsi(v, n)
            if r is None:
                continue
            if held:
                if r >= float(strat["exit"]):
                    out_x.append(("exit", c, f"{coin} RSI back to {r:.0f}"))
                elif _age(held, now) >= float(strat.get("hold", 48)):
                    out_x.append(("exit", c, f"{coin} RSI time exit"))
            elif r <= float(strat["low"]):
                T = int(strat.get("trend", 0))
                if T and (len(v) < T or v[-1] < sum(v[-T:]) / T):
                    continue
                out_e.append(("enter", c, f"{coin} RSI {r:.0f} oversold"))
        elif name == "breakout":
            # Trend-following breakout. Enter when the close breaks the
            # highest close of the last N hours while the coin is above its T-hour average (an uptrend);
            # hard stop + take-profit from the engine; exit early if the close drops below the X-hour average.
            N, T, X = int(strat["look"]), int(strat.get("trend", 1200)), int(strat.get("exit_ma", 48))
            if len(v) < max(N + 1, T, X):
                continue
            if held:
                if v[-1] < sum(v[-X:]) / X:
                    out_x.append(("exit", c, f"{coin} closed below its {X}h average: trend reversing"))
                elif _age(held, now) >= float(strat.get("hold", 240)):
                    out_x.append(("exit", c, f"{coin} breakout time exit"))
            elif v[-1] > max(v[-N - 1 : -1]) and v[-1] > sum(v[-T:]) / T:
                out_e.append(("enter", c, f"{coin} broke its {N}h high above its {T // 24}-day average"))
        elif name in ("bollinger", "macdbb"):
            # hummingbot's bollinger_v1 / macd_bb_v1 long signals, defaults: 100-bar bands at 2 std,
            # buy when the close is below the lower band (%B < 0); macdbb also needs MACD(21,42,9) histogram > 0
            # with MACD < 0 (momentum turning up from below). Exits: the engine's stop / take-profit, plus `hold`.
            n = int(strat.get("bb_len", 100))
            if len(v) < max(n, 200):
                continue
            if held:
                if _age(held, now) >= float(strat.get("hold", 48)):
                    out_x.append(("exit", c, f"{coin} time exit"))
                continue
            w = pd.Series(v[-n:])
            m, sd = w.mean(), w.std(ddof=0)
            if not sd or (v[-1] - (m - 2 * sd)) / (4 * sd) >= 0:
                continue
            if name == "macdbb":
                s = pd.Series(v)
                macd = s.ewm(span=21, adjust=False).mean() - s.ewm(span=42, adjust=False).mean()
                hist = macd - macd.ewm(span=9, adjust=False).mean()
                if not (hist.iloc[-1] > 0 and macd.iloc[-1] < 0):
                    continue
            out_e.append(("enter", c, f"{coin} closed below its lower Bollinger band ({name})"))
        elif name == "scalp":
            if held:
                if _age(held, now) >= float(strat.get("hold", 3)):
                    out_x.append(("exit", c, f"{coin} scalp time exit"))
            elif len(v) >= 2 and v[-1] / v[-2] - 1 >= float(strat["min_move"]):
                out_e.append(("enter", c, f"{coin} burst {v[-1] / v[-2] - 1:+.2%}: scalp"))
    return out_x + out_e


def patch() -> None:
    if getattr(L.signals, "_patched", False):
        return
    base = L.signals

    def signals(strat, positions, closes, now):
        if strat.get("name") in NAMES:
            return extra_signals(strat, positions, closes, now)
        return base(strat, positions, closes, now)

    signals._patched = True
    L.signals = signals


# ---------------------------------------------------------------- tuning grids (tuning window only)
def grids() -> dict[str, list[dict]]:
    g = {"macross": [], "rsi": [], "scalp": [], "breakout": []}
    for lev, (f, s), stop in itertools.product(
        (1.0, 2.0), ((12, 48), (24, 120), (24, 240), (48, 480), (72, 720), (120, 1200)), (0.03, 0.06, 0.10, None)
    ):
        g["macross"].append({"name": "macross", "lev": lev, "fast": f, "slow": s, "stop_pct": stop, "tp_pct": None})
    for lev, low, ex, stop, trend in itertools.product((1.0, 2.0), (20, 25, 30), (50, 65), (0.02, 0.04), (0, 1200)):
        g["rsi"].append(
            {
                "name": "rsi",
                "lev": lev,
                "n": 14,
                "low": low,
                "exit": ex,
                "stop_pct": stop,
                "tp_pct": 3 * stop,
                "hold": 72,
                "trend": trend,
            }
        )
    for lev, mm, stop, k, hold in itertools.product(
        (1.0, 2.0), (0.005, 0.01, 0.015), (0.004, 0.008), (1.5, 3.0), (2, 6)
    ):
        g["scalp"].append(
            {"name": "scalp", "lev": lev, "min_move": mm, "stop_pct": stop, "tp_pct": round(k * stop, 4), "hold": hold}
        )
    for lev, look, stop, k, xma in itertools.product(
        (1.0, 2.0), (48, 96, 240), (0.03, 0.05, 0.08), (2.0, 3.0), (24, 72)
    ):
        g["breakout"].append(
            {
                "name": "breakout",
                "lev": lev,
                "look": look,
                "trend": 1200,
                "exit_ma": xma,
                "stop_pct": stop,
                "tp_pct": round(k * stop, 4),
                "hold": 240,
            }
        )
    return g


def tune(families: list[str]) -> None:
    patch()
    H = R.hourly_with_volume()
    t0, t1 = R.GATE["degen"]["tune"]
    gmin_w, gmin_rr = R.GATE["degen"]["min_win"], R.GATE["degen"]["min_rr"]
    out = {}
    for fam in families:
        rows, t = [], time.time()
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
                    "dead": r["dead"],
                }
            )
        rows.sort(key=lambda x: -x["final"])
        out[fam] = rows
        print(f"\n== {fam}: {len(rows)} settings on the tuning window ({time.time() - t:.0f}s)")
        for x in rows[:8]:
            ok = (x["win"] or 0) >= gmin_w and (x["rr"] or 0) >= gmin_rr
            print(
                f"  ${x['final']:>8.2f} trades {x['trades']:>4} win {(x['win'] or 0):.0%} rr {(x['rr'] or 0):.2f} "
                f"dd {x['dd']:+.0%} {'RULES-OK' if ok else '        '} {json.dumps({k: v for k, v in x['strat'].items() if k != 'name'})}"
            )
        print(f"  worst ${rows[-1]['final']:.2f} · profitable {sum(x['final'] > L.START for x in rows)}/{len(rows)}")
    R.DIR.mkdir(parents=True, exist_ok=True)
    for fam, rows in out.items():  # one file per family, so families can tune in parallel
        (R.DIR / f"tuning_extra_{fam}.json").write_text(json.dumps(rows, indent=1, default=str))


def gate(ids: list[str]) -> None:
    patch()
    H = R.hourly_with_volume()
    for i in ids:
        idea = R.get(i)
        if idea["attempts"]:
            sys.exit(f"{i} was already tested; the unseen window is used once per idea.")
        res = R.test_degen(idea, H)
        if res["status"] not in ("UNTESTABLE", "NOT PROVABLE"):
            idea["attempts"] += 1
        R.finish(idea, res)


if __name__ == "__main__":
    cmd, rest = sys.argv[1], sys.argv[2:]
    if cmd == "tune":
        tune(rest or list(NAMES))
    elif cmd == "gate":
        gate(rest)
