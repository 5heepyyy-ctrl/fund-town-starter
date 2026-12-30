"""Research-only trend strategies for the Degen .

NOT on the live menu: the live Degen never runs these names. Patches fund.degen_live.signals in-process only (on top
of research_short / research_ls / research_strats), so the Crucible gate tests them with the live engine's costs.

  tsmom_d each coin on its own: long while its `look`-day return is above +min_move, short (if `shorts`) while it's
          below -min_move; exit when the sign turns. Decides once a day (00:00 UTC hour) so it doesn't churn.
  rotate  hold the `k` strongest coins by `look`-day return, only while that return is positive; drop a coin when it
          leaves the top k or turns negative. Decides once a day.
  Both keep the 1:3 rule: stop + take-profit 3x the stop, checked every hour by the engine.

    .venv/bin/python -m fund.research_trend tune tsmom_d|rotate
    .venv/bin/python -m fund.research_trend gate <idea id> ...
"""

from __future__ import annotations

import itertools
import json
import sys

import pandas as pd

from . import degen_live as L
from . import research as R
from . import research_short as S
from . import research_strats as X

NAMES_T = ("tsmom_d", "rotate")


def _daily(now) -> bool:
    return pd.Timestamp(now).hour == 0


def t_signals(strat: dict, positions: dict, closes: dict, now) -> list:
    if not _daily(now):
        return []
    name, look = strat["name"], int(strat["look"]) * 24
    mm = float(strat.get("min_move", 0.0))
    ret = {c: v[-1] / v[-1 - look] - 1 for c, v in closes.items() if len(v) > look}
    out_x, out_e = [], []
    if name == "tsmom_d":
        for c, r in ret.items():
            held, coin = positions.get(c), c[:-4]
            side = held.get("side", 1) if held else 0
            if held:
                if (side > 0 and r < 0) or (side < 0 and r > 0):
                    out_x.append(("exit", c, f"{coin} {strat['look']}-day trend turned ({r:+.1%})"))
                elif X._age(held, now) >= float(strat.get("hold", 1e9)):
                    out_x.append(("exit", c, f"{coin} trend time exit"))
            elif r > mm and strat.get("longs", True):
                out_e.append(("enter", c, f"{coin} up {r:+.1%} over {strat['look']} days: ride the trend"))
            elif r < -mm and strat.get("shorts", False):
                out_e.append(("enter", c, f"SHORT|{coin} down {r:+.1%} over {strat['look']} days: ride the trend down"))
    elif name == "rotate":
        k = int(strat.get("k", 2))
        top = [c for c, r in sorted(ret.items(), key=lambda x: -x[1])[:k] if r > mm]
        for c in list(positions):
            if c in ret and c not in top:
                out_x.append(("exit", c, f"{c[:-4]} left the top {k} ({ret[c]:+.1%} over {strat['look']} days)"))
        for c in top:
            if c not in positions:
                out_e.append(("enter", c, f"{c[:-4]} is a top-{k} coin ({ret[c]:+.1%} over {strat['look']} days)"))
    return out_x + out_e


def patch_trend() -> None:
    S.patch_short()
    if getattr(L.signals, "_trend", False):
        return
    base = L.signals

    def signals(strat, positions, closes, now):
        if strat.get("name") in NAMES_T:
            return t_signals(strat, positions, closes, now)
        return base(strat, positions, closes, now)

    signals._trend = signals._short = signals._patched = True
    L.signals = signals


def grids() -> dict[str, list[dict]]:
    g = {"tsmom_d": [], "rotate": []}
    for lev, look, stop, shorts in itertools.product((1.0, 2.0), (7, 14, 20, 30), (0.05, 0.08, 0.12), (False, True)):
        g["tsmom_d"].append(
            {
                "name": "tsmom_d",
                "lev": lev,
                "look": look,
                "stop_pct": stop,
                "tp_pct": round(3 * stop, 4),
                "longs": True,
                "shorts": shorts,
            }
        )
    for lev, look, stop, k in itertools.product((1.0, 2.0), (7, 14, 28), (0.05, 0.08, 0.12), (1, 2)):
        g["rotate"].append(
            {"name": "rotate", "lev": lev, "look": look, "k": k, "stop_pct": stop, "tp_pct": round(3 * stop, 4)}
        )
    return g


def tune(fam: str, extra: list[dict] | None = None) -> None:
    patch_trend()
    H = R.hourly_with_volume()
    t0, t1 = R.GATE["degen"]["tune"]
    rows = []
    for s in extra or grids()[fam]:
        r = R.sim(H, s, t0, t1)
        ok = (r["win_rate"] or 0) >= R.GATE["degen"]["min_win"] and (r["rr"] or 0) >= R.GATE["degen"]["min_rr"]
        rows.append(
            {
                "strat": s,
                "final": r["final"],
                "trades": r["trades"],
                "win": r["win_rate"],
                "rr": r["rr"],
                "dd": r["max_dd"],
                "rules_ok": ok,
            }
        )
    rows.sort(key=lambda x: -x["final"])
    R.DIR.mkdir(parents=True, exist_ok=True)
    (R.DIR / f"tuning_extra_{fam}.json").write_text(json.dumps(rows, indent=1, default=str))
    print(
        f"== {fam}: profitable {sum(x['final'] > L.START for x in rows)}/{len(rows)} on the tuning window {t0} to {t1}"
    )
    for x in rows[:10]:
        print(
            f"  ${x['final']:>8.2f} tr {x['trades']:>4} win {(x['win'] or 0):.0%} rr {(x['rr'] or 0):.2f} "
            f"dd {x['dd']:+.0%} {'OK' if x['rules_ok'] else '  '} {json.dumps({k: v for k, v in x['strat'].items() if k != 'name'})}"
        )


if __name__ == "__main__":
    if sys.argv[1] == "tune":
        tune(sys.argv[2])
    elif sys.argv[1] == "gate":
        patch_trend()
        X.gate(sys.argv[2:])
