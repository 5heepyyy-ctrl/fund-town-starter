"""The Bastion's jail: probation for Degens who fall OFF TARGET. A program, no AI.

How it works (RULES.md, "The Degen"):
  1. Every 25 closed trades the Bastion reviews the alley Degen. ON TARGET -> he stays. OFF TARGET -> jail.
  2. In jail he KEEPS TRADING his own account from his cell. The alley is vacant until the owner picks his
     successor (A/B/C/D, D = the Crucible's pick; the recommended plan starts automatically at the deadline).
  3. 5 days of probation. He proves himself if he made money over those 5 days AND did better than the alley
     Degen over the same 5 days. Then he takes the alley back and the alley Degen goes to jail in his place.
     Otherwise he's kicked out of town.
  4. The jail has 2 cells. If it's full when a third Degen is jailed, the one jailed longest ago is kicked out first.
  5. Kicked out or dead (equity under 5% of the starting money), a Degen leaves his handbook entry (lives.json: strategy, results,
     lesson). Every later Degen inherits all of it, and the A/B/C/D options never offer a strategy that failed.

Files (data/degen/): jail.json (the cells), jail_nav.csv (their equity), events.json (what the town animates).
Trades of jailed Degens go to trades.csv like everyone's, tagged with their own number ("life").
"""

from __future__ import annotations

import json
from datetime import timedelta

import pandas as pd

from . import degen as DG
from . import degen_live as L

F_JAIL, F_JAIL_NAV, F_EVENTS = DG.DIR / "jail.json", DG.DIR / "jail_nav.csv", DG.DIR / "events.json"
CELLS, PROBATION_DAYS = 2, 5
STRAT_KEYS = ("name", "lev", "stop_pct", "tp_pct", "dip", "hold", "look", "min_move", "trend")


# ---------------------------------------------------------------- files
def cells() -> list[dict]:
    return json.loads(F_JAIL.read_text()) if F_JAIL.exists() else []


def save_cells(xs: list[dict]) -> None:
    F_JAIL.write_text(json.dumps(xs, indent=2, default=str))


def events() -> list[dict]:
    return json.loads(F_EVENTS.read_text()) if F_EVENTS.exists() else []


def event(kind: str, who: dict, text: str) -> None:
    """kind: jail | expel | release | swap | death | arrive. The town animates the recent ones."""
    xs = events()
    xs.append(
        {
            "time": L.now_utc().isoformat(timespec="minutes"),
            "kind": kind,
            "life": who.get("life"),
            "name": (who.get("persona") or {}).get("name"),
            "look": (who.get("persona") or {}).get("look"),
            "lines": (who.get("persona") or {}).get("lines", [])[:2],
            "text": text,
        }
    )
    F_EVENTS.write_text(json.dumps(xs[-200:], indent=2))


def lives() -> list[dict]:
    return json.loads(L.F_LIVES.read_text()) if L.F_LIVES.exists() else []


def next_life(alley: dict) -> int:
    """Every Degen gets his own number, never reused."""
    seen = [alley.get("life", 0)] + [c["life"] for c in cells()] + [x["life"] for x in lives()]
    return max(seen) + 1


def strat_key(s: dict) -> str:
    return json.dumps({k: s.get(k) for k in STRAT_KEYS if s.get(k) is not None}, sort_keys=True)


def retired_keys() -> set[str]:
    """Strategies that failed (handbook) or are failing right now (in jail): never offered again."""
    return {strat_key(x["strategy"]) for x in lives()} | {strat_key(c["strategy"]) for c in cells()}


# ---------------------------------------------------------------- jailing the alley Degen
def jail_alley(st: dict, strat: dict, eq: float, why: str, H: dict, live: dict, when: str) -> dict:
    """Move the alley Degen (account, positions and all) into a cell; leave the alley vacant for a successor."""
    from . import degen_lab as LAB

    xs = cells()
    while len(xs) >= CELLS:  # jail full: the one jailed longest ago goes first
        oldest = min(xs, key=lambda c: c["jailed_at"])
        expel(oldest, "kicked out to make room: the jail was full", live)
        xs = cells()
    cell = {
        **st,
        "status": "JAILED",
        "strategy": {k: v for k, v in strat.items()},
        "jailed_at": when,
        "probation_until": (L.now_utc() + timedelta(days=PROBATION_DAYS)).isoformat(timespec="minutes"),
        "equity_at_jail": round(eq, 2),
        "why": why,
    }
    xs.append(cell)
    save_cells(xs)
    event("jail", st, f"jailed by the Bastion: {why}. 5 days of probation, still trading from his cell.")
    LAB.make_options(H, strat, f"jailed ({why})", st["life"])
    vacant = {**st, "cash": 0.0, "positions": {}, "status": "AWAITING_PICK", "vacant_reason": "jailed"}
    print(f"JAILED #{st['life']} ({why}). Alley vacant: options A/B/C/D ready on the degen page.")
    return vacant


# ---------------------------------------------------------------- the cells, every hour
def tick_cells(H: dict, live: dict, when: str, alley: dict, alley_strat: dict) -> tuple[dict, dict, list]:
    """Trade every jailed Degen for the new hours, then check probation. Returns the (maybe new) alley Degen,
    his strategy, and the trade rows to append."""
    nav = []
    for cell in list(cells()):
        rows = []
        log = L.logger(rows, cell["life"])
        s = cell["strategy"]
        new = L.risk_new_bars(cell, s, H, log)
        if new:
            L.decide(cell, s, H, live, when, log)
        eq = L.equity(cell, live)
        nav.append([when, round(eq, 2), cell["life"], L.holding_label(cell)])
        L._append(L.F_TRADES, rows, L.TRADE_COLS)  # on file before any verdict reads them
        _put(cell)
        if eq < L.BROKE:
            expel(cell, f"bled out in jail (${eq:,.2f})", live)
        elif L.now_utc().isoformat(timespec="minutes") >= cell["probation_until"]:
            mine = (
                round(eq, 2) / cell["equity_at_jail"] - 1 if cell["equity_at_jail"] else -1.0
            )  # whole cents: no float dust
            theirs = alley_return_since(alley, cell["jailed_at"])
            if mine > 0 and mine > theirs:
                alley, alley_strat = release(cell, alley, alley_strat, live, when, mine, theirs)
            else:
                expel(cell, f"failed probation: {mine:+.1%} in 5 days vs the alley's {theirs:+.1%}", live)
    if nav:
        L._append(F_JAIL_NAV, nav, ["time", "equity", "life", "holding"])
    return alley, alley_strat, []


def _put(cell: dict) -> None:
    xs = [c for c in cells() if c["life"] != cell["life"]] + [cell]
    save_cells(sorted(xs, key=lambda c: c["jailed_at"]))


def alley_return_since(alley: dict, since: str) -> float:
    """The alley Degen's return over the same window (0 if the alley was vacant)."""
    if alley.get("status") != "ALIVE" or not L.F_NAV.exists():
        return 0.0
    nav = pd.read_csv(L.F_NAV)
    nav = nav[(nav.life == alley["life"]) & (nav.time >= since)]
    return float(nav.equity.iloc[-1] / nav.equity.iloc[0] - 1) if len(nav) >= 2 and nav.equity.iloc[0] > 0 else 0.0


def release(cell: dict, alley: dict, alley_strat: dict, live: dict, when: str, mine: float, theirs: float):
    """He proved himself: he takes the alley back. The alley Degen (if any) goes to jail in his place."""
    from . import degen_lab as LAB

    xs = [c for c in cells() if c["life"] != cell["life"]]
    if alley.get("status") == "ALIVE":
        eq = L.equity(alley, live)
        xs.append(
            {
                **alley,
                "status": "JAILED",
                "strategy": dict(alley_strat),
                "jailed_at": when,
                "probation_until": (L.now_utc() + timedelta(days=PROBATION_DAYS)).isoformat(timespec="minutes"),
                "equity_at_jail": round(eq, 2),
                "why": f"swapped out: #{cell['life']} beat him over 5 days",
            }
        )
        event(
            "swap",
            alley,
            f"swapped into jail: #{cell['life']} did better over the same 5 days ({mine:+.1%} vs {theirs:+.1%})",
        )
    elif LAB.F_OPTIONS.exists():  # alley was vacant: cancel the pending pick
        d = json.loads(LAB.F_OPTIONS.read_text())
        if not d.get("picked"):
            d["picked"], d["picked_by"] = "-", f"cancelled: #{cell['life']} was released back to the alley"
            LAB.F_OPTIONS.write_text(json.dumps(d, indent=2))
    save_cells(xs)
    s = cell["strategy"]
    DG.set_strategy(
        s["name"],
        float(s["lev"]),
        s.get("stop_pct"),
        f"#{cell['life']} passed probation and is back in the alley",
        by="the Bastion",
        extra=s,
    )
    back = {
        k: v
        for k, v in cell.items()
        if k not in ("strategy", "jailed_at", "probation_until", "equity_at_jail", "why", "vacant_reason")
    }
    back.update({"status": "ALIVE", "reviewed_at": 0})
    for k in ("fees_paid", "funding_paid", "liquidations", "btc_base", "opened", "last_bar", "reloads"):
        if k in alley:
            back.setdefault(k, alley[k])
    event("release", cell, f"passed probation ({mine:+.1%} vs the alley's {theirs:+.1%}) and is back in the alley")
    print(f"RELEASED #{cell['life']}: back in the alley.")
    return back, DG.strategy()


def expel(cell: dict, cause: str, live: dict | None) -> None:
    """Kicked out of town: close his positions, write his handbook entry, free the cell."""
    rows = []
    if live:
        log = L.logger(rows, cell["life"])
        for c in list(cell["positions"]):
            if c in live:
                L.close_pos(cell, c, live[c], "kicked out of town", L.now_utc().isoformat(timespec="minutes"), log)
    L._append(L.F_TRADES, rows, L.TRADE_COLS)
    L.postmortem(cell, cause, cell["strategy"])
    save_cells([c for c in cells() if c["life"] != cell["life"]])
    event("expel", cell, f"kicked out of town: {cause}. Left his handbook to the next Degen.")
    print(f"EXPELLED #{cell['life']}: {cause}")


def summary(live: dict | None = None) -> list[dict]:
    """The cells, for the live page, the town and Obsidian."""
    out = []
    for c in cells():
        eq = (
            L.equity(c, live)
            if live and all(k in live for k in c["positions"])
            else c["cash"] + sum(p["collateral"] for p in c["positions"].values())
        )
        out.append(
            {
                "life": c["life"],
                "persona": c.get("persona"),
                "strategy": c["strategy"],
                "equity": round(eq, 2),
                "equity_at_jail": c["equity_at_jail"],
                "since_jail": round(eq / c["equity_at_jail"] - 1, 4) if c["equity_at_jail"] else None,
                "jailed_at": c["jailed_at"],
                "probation_until": c["probation_until"],
                "why": c["why"],
                "positions": [k[:-4] for k in c["positions"]],
            }
        )
    return out
