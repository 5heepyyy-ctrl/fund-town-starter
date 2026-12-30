"""Degen Alley: shared settings and the strategy menu for the live Degen (see RULES.md). NOT the fund.

The live engine is fund/degen_live.py (hourly, 5 coins); the jail and probation are in fund/degen_jail.py, the
A/B/C/D plans in fund/degen_lab.py, and each Degen's character in fund/degen_persona.py.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from . import config as C

DIR = C.DATA / "degen"
F_STRAT = DIR / "strategy.json"
FUNDING, MAINT = 0.0003, 0.005  # funding per day on the borrowed part; maintenance margin

# The strategy menu (fund/degen_live.py signals()). Plans only ever pick from this list (no free-form code).
MENU = {"chase", "trend", "dip", "hodl", "trenddip", "dip13"}
LIVE_RESEARCH = {"tsmom"}  # Crucible-passed research engines he can run live; they reach him only as plan D
DEFAULT_STRAT = {"name": "chase", "lev": 3.0, "stop_pct": None}


def strategy() -> dict:
    return json.loads(F_STRAT.read_text()) if F_STRAT.exists() else dict(DEFAULT_STRAT)


def set_strategy(name: str, lev: float, stop: float | None, reason: str, by: str = "CIO", extra: dict | None = None):
    if name not in MENU | LIVE_RESEARCH:
        raise SystemExit(f"strategy must be one of {sorted(MENU)}")
    if by == "CIO":  # he's a lone wolf: the CIO reports on him, never steers him
        raise SystemExit(
            "The CIO never changes the Degen's strategy. It changes only through the A/B/C/D pick or probation."
        )
    if not 1 <= lev <= 5:
        raise SystemExit("leverage must be between 1 and 5")
    if stop is not None and not 0 < stop <= 0.5:
        raise SystemExit("stop must be between 0 and 0.5 (e.g. 0.15 = 15%)")
    extra = dict(extra or {})
    if stop and not extra.get("tp_pct"):
        extra["tp_pct"] = round(3 * stop, 4)  # risk:reward 1:3
    new = {
        "name": name,
        "lev": lev,
        "stop_pct": stop,
        **{k: v for k, v in (extra or {}).items() if k in ("look", "dip", "min_move", "trend", "tp_pct", "hold")},
        "set_by": by,
        "set_on": datetime.now(timezone.utc).date().isoformat(),
        "set_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="minutes"),
        "reason": reason,
    }
    DIR.mkdir(parents=True, exist_ok=True)
    hist = json.loads((DIR / "strategy_log.json").read_text()) if (DIR / "strategy_log.json").exists() else []
    hist.append(new)
    (DIR / "strategy_log.json").write_text(json.dumps(hist, indent=2))
    F_STRAT.write_text(json.dumps(new, indent=2))
    print(f"Degen strategy set: {name} {lev:g}x, stop {stop if stop else 'none'} ({reason})")
