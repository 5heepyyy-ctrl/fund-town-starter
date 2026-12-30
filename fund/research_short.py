"""Research-only: run any long Degen strategy as a SHORT.

The live menu is long-only. This reuses the short mechanics in fund/research_ls.py
(same costs as the live engine; shorts pay funding like longs, which is conservative) and adds one switch to any
strategy dict:

  "short": "flip"    same trigger as the long version, but sell short instead of buying
                     (e.g. dip13 flip: a coin drops 2% in an hour -> short it, betting the drop keeps going)
  "short": "mirror"  the upside-down version: the strategy sees prices turned upside down (1/price), so every
                     "buy the drop" becomes "short the pop", every "buy the breakout" becomes "short the breakdown"

Honest testing: `screen` runs every strategy tested so far both ways on the TUNING window only.
Only the best few that keep the Degen's rules there go to the Crucible gate (one look at the unseen window each).

    .venv/bin/python -m fund.research_short screen
    .venv/bin/python -m fund.research_short gate <idea id> ...
"""

from __future__ import annotations

import json
import sys
import time

from . import degen as DG
from . import degen_live as L
from . import research as R
from . import research_ls as LS
from . import research_strats as X


def patch_short() -> None:
    LS.patch_ls()
    if getattr(L.signals, "_short", False):
        return
    base = L.signals

    def signals(strat, positions, closes, now):
        mode = strat.get("short")
        if not mode:
            return base(strat, positions, closes, now)
        s = {k: v for k, v in strat.items() if k != "short"}
        if mode == "mirror":
            closes = {c: [1 / x for x in v] for c, v in closes.items()}
            positions = {c: {**p, "entry": 1 / p["entry"]} for c, p in positions.items()}
        out = base(s, positions, closes, now)
        return [(a, c, ("SHORT|" + why) if a == "enter" else why) for a, c, why in out]

    signals._short = True
    signals._patched = True
    L.signals = signals


def old_strategies() -> list[tuple[str, dict]]:
    """Every long-only strategy we've tested: the live menu plus the Crucible's hourly long ideas."""
    live = {k: v for k, v in DG.strategy().items() if not k.startswith(("set_", "reason"))}
    out = [
        (f"live {live['name']}", live),
        ("chase 1h", {"name": "chase", "lev": 1.0, "look": 1, "stop_pct": 0.02, "tp_pct": 0.06}),
        ("trend 24h", {"name": "trend", "lev": 1.0, "look": 24, "stop_pct": 0.02, "tp_pct": 0.06}),
        ("dip 1%", {"name": "dip", "lev": 1.0, "dip": 0.01, "stop_pct": 0.02, "tp_pct": 0.06}),
        ("hodl (short = hold a short on all five)", {"name": "hodl", "lev": 1.0, "stop_pct": None, "tp_pct": None}),
    ]
    for i in R.ideas():
        s = (i.get("rules") or {}).get("strategy")
        if i["arena"] != "degen" or not isinstance(s, dict) or s.get("name") in LS.NAMES_LS:
            continue  # brk_ls/dip_ls/fundrev already short
        out.append((f"{i['id']} {i['title'][:60]}", s))
    return out


def screen() -> None:
    patch_short()
    H = R.hourly_with_volume()
    t0, t1 = R.GATE["degen"]["tune"]
    g = R.GATE["degen"]
    rows, t = [], time.time()
    for label, s in old_strategies():
        long_ = R.sim(H, s, t0, t1)
        for mode in ("flip", "mirror"):
            r = R.sim(H, {**s, "short": mode}, t0, t1)
            ok = (r["win_rate"] or 0) >= g["min_win"] and (r["rr"] or 0) >= g["min_rr"]
            rows.append(
                {
                    "label": label,
                    "mode": mode,
                    "strat": {**s, "short": mode},
                    "long_final": long_["final"],
                    "final": r["final"],
                    "trades": r["trades"],
                    "win": r["win_rate"],
                    "rr": r["rr"],
                    "dd": r["max_dd"],
                    "dead": r["dead"],
                    "rules_ok": ok,
                }
            )
        print(
            f"  {label[:50]:<50} long ${long_['final']:.0f} | flip ${rows[-2]['final']:.0f} | mirror ${rows[-1]['final']:.0f}"
            f"  ({time.time() - t:.0f}s)",
            flush=True,
        )
    rows.sort(key=lambda x: -x["final"])
    R.DIR.mkdir(parents=True, exist_ok=True)
    (R.DIR / "tuning_short_screen.json").write_text(json.dumps(rows, indent=1, default=str))
    print(
        f"\n== tuning window {t0} to {t1}: {sum(x['final'] > L.START for x in rows)}/{len(rows)} short versions profitable"
    )
    for x in rows[:12]:
        print(
            f"  ${x['final']:>8.2f} tr {x['trades']:>4} win {(x['win'] or 0):.0%} rr {(x['rr'] or 0):.2f} "
            f"dd {x['dd']:+.0%} {'OK' if x['rules_ok'] else '  '} {x['mode']:<6} {x['label']}"
        )


if __name__ == "__main__":
    if sys.argv[1] == "screen":
        screen()
    elif sys.argv[1] == "gate":
        patch_short()
        X.gate(sys.argv[2:])
