"""First start: make empty paper books and let the first Degen in if there are none, build the town and serve it.

CLI: python -m fund.start [--no-serve]
It never touches books that already exist, so it is safe to run every time.
"""

from __future__ import annotations

import json
import sys

from . import config as C
from . import data as D

BOOKS = {
    "portfolio.csv": "ticker,shares,entry_date,entry_price,stop,highest_close,last_close,last_date,reason",
    "trades.csv": "date,ticker,side,shares,price,slippage_bps,value,cash_after,reason",
    "pending_orders.csv": "created,ticker,side,shares,stop,reason",
    "watchlist.csv": "ticker,added,thesis,catalyst,wrong_if,verdict,updated",
    "nav.csv": "date,cash,positions_value,nav,spy_close,spy_nav,n_positions",
    "scorecard.csv": "date,role,ticker,call,detail,outcome,scored_on",
    "decisions.md": '# Decision log\n\nAppend-only. Every meeting\'s decisions with reasoning, including "no trade".',
}


def books() -> list[str]:
    """Create the missing books and return their names."""
    C.DATA.mkdir(parents=True, exist_ok=True)
    cash = {
        "cash": C.STARTING_CAPITAL,
        "starting_capital": C.STARTING_CAPITAL,
        "inception": D.last_session().isoformat(),  # SPY is measured from this close
        "paper_only": True,
    }
    trades = C.DATA / "trades.csv"
    if (
        not (C.DATA / "cash.json").exists()
        and trades.exists()
        and len(trades.read_text(encoding="utf-8").splitlines()) > 1
    ):
        sys.exit("data/cash.json is missing but trades.csv has trades. Restore it from a backup; it won't be reset.")
    made = []
    for name, text in {**BOOKS, "cash.json": json.dumps(cash, indent=2)}.items():
        p = C.DATA / name
        if not p.exists():
            p.write_text(text + "\n", encoding="utf-8")
            made.append(name)
    return made


def degen() -> bool:
    """The first Degen moves in, unless somebody lives there already. He trades once `scripts/run.sh degen` runs."""
    from . import degen_jail, degen_live

    if degen_live.F_STATE.exists():
        return False
    degen_live.DIR.mkdir(parents=True, exist_ok=True)
    first = degen_live.fresh(1)
    degen_live.save(first)
    degen_jail.event("arrive", first, "moved into the alley")
    return True


if __name__ == "__main__":
    made = books()
    print(f"New books: {', '.join(made)}" if made else "Books already exist: left alone.")
    for key, used in (("starting_capital", C.STARTING_CAPITAL), ("degen_capital", C.DEGEN_CAPITAL)):
        if C.TOWN[key] != used:
            print(f"Note: {key} in town.toml is {C.TOWN[key]:,}, but this town started with {used:,.0f} and keeps it.")
    if degen():
        print("The first Degen moved into the alley.")
    from . import dashboard

    print(f"Town built: {dashboard.build()}")
    if "--no-serve" not in sys.argv:
        from . import degen_web

        degen_web.main([])
