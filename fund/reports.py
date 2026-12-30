"""Evening reports to the CIO, built from data/ with NO AI (free).

Each resident files a short report to the CIO, logged as events so Fund Town
replays them (the courier carries each one to Headquarters). Then it decides
whether tonight needs a real AI meeting.

A full meeting is needed only if:
  - the patrol found a WARN or ALERT
  - a stop was hit (a mandatory SELL is queued)
  - this morning's assignments asked for pitches (data/assignments.json: "pitch_requested": true)
    AND at least one top unheld, un-vetoed screen name passes the pre-screen (`_prescreen`)
Otherwise it's a quiet night: the CIO writes a short memo and no subagents run.

CLI: python -m fund.reports evening     (prints JSON: needs_meeting + reasons)
     python -m fund.reports quiet       (quiet night: decision entry + memo by code, no AI)
"""

from __future__ import annotations

import json
import sys

from . import config as C
from . import data as D
from . import events as E
from . import portfolio as P
from .chatter import _degen_line, _trend


def _meeting_number(day: str) -> int:
    """The number that US session already has (a second run the same day keeps it), else the next one."""
    p = C.DATA / "decisions.md"
    import re

    txt = p.read_text() if p.exists() else ""
    same = re.search(rf"^## {day}: Meeting #(\d+)", txt, flags=re.M)
    return int(same[1]) if same else len(re.findall(r"^## .*Meeting #\d+", txt, flags=re.M)) + 1


def _pitches_answered(asg_date: str) -> bool:
    """True if a real (non-quiet) meeting was logged for that US session or a later one."""
    import re

    p = C.DATA / "decisions.md"
    days = (
        re.findall(r"^## (\d{4}-\d{2}-\d{2}): Meeting #\d+(?! \(quiet\))", p.read_text(), flags=re.M)
        if p.exists()
        else []
    )
    return any(d >= asg_date for d in days)


def _pitch_open(asg: dict, last_close: str | None) -> bool:
    """Pitches were asked for, not answered yet, and a US close was booked since (market holiday = same prices, no meeting)."""
    if not (asg.get("pitch_requested") and asg.get("date")):
        return False
    return str(last_close or "") >= asg["date"] and not _pitches_answered(asg["date"])


def _standing_no(wl, today=None, cool_days: int = 7) -> set[str]:
    """Names kept off the screen: VETO/DROPPED for good; a PASS for cool_days after its verdict date,
    so the same idea isn't reviewed again with nothing new."""
    import pandas as pd

    v = wl.verdict.astype(str)
    age = (pd.Timestamp(today or C.today()) - pd.to_datetime(wl.updated, errors="coerce")).dt.days
    return set(wl[v.str.match(r"(VETO|DROPPED)") | (v.str.match("PASS") & (age < cool_days))].ticker)


def _prescreen(held: set[str], n: int = 6) -> tuple[list[str], str]:
    """Evening pitch gate in code (was the CIO's step 3): top unheld screen names that pass the sanity checks.
    Skips names with a standing VETO/DROPPED watchlist verdict."""
    import pandas as pd

    from . import signals as S

    dead = _standing_no(P.read(P.F_WATCH))
    names = [t for t in S.screen(25).index if t not in held and t not in dead][:n]
    if not names:
        return [], "screen: no unheld, un-vetoed uptrend names"
    tb, ok, why = S.table(names), [], []
    for t, r in tb.iterrows():
        g = lambda k: r.get(k) if k in r and pd.notna(r.get(k)) else None
        fail = (
            "no data"
            if g("error")
            else "not in uptrend"
            if not g("uptrend")
            else "fwd P/E missing or not 0-60"
            if not (g("pe_fwd") and 0 < g("pe_fwd") < 60)
            else "margin not positive"
            if not (g("op_margin") and g("op_margin") > 0)
            else "print in last 2 days"
            if g("earn_ago") is not None and g("earn_ago") <= 2
            else "print in next 5 days"
            if g("earn_next") is not None and g("earn_next") <= 5
            else None
        )
        (why.append(f"{t} {fail}") if fail else ok.append(t))
    # SEC second opinion on Yahoo's forward EPS for survivors: a note for Research, never a block (see fund/secpe.py)
    from . import secpe

    sec = "; ".join(
        f"{t} {secpe.check(t, tb.loc[t].get('close'), tb.loc[t].get('eps_fwd'))['note']}"
        + (f" | {tb.loc[t, 'eps_flag']}" if "eps_flag" in tb and isinstance(tb.loc[t, "eps_flag"], str) else "")
        for t in ok
    )
    return ok, (
        "screen: "
        + ("; ".join(why) or "all pass")
        + (f"; skipped vetoed {', '.join(sorted(dead))}" if dead else "")
        + (f" | SEC check: {sec}" if sec else "")
    )


def evening() -> dict:
    pos, pend, st = P.read(P.F_POS), P.read(P.F_PENDING), P.cash_state()
    trades = P.read(P.F_TRADES)
    nav = P.read(P.F_NAV)
    patrol = json.loads((C.DATA / "patrol.json").read_text()) if (C.DATA / "patrol.json").exists() else None
    asg_p = C.DATA / "assignments.json"
    asg = json.loads(asg_p.read_text()) if asg_p.exists() else {}
    stocks = pos[pos.ticker != C.SLEEVE]
    last_day = nav.date.iloc[-1] if not nav.empty else None

    # the US session these reports cover: every evening record carries this date, whatever the local date is
    day = last_day or D.last_session().isoformat()
    E.start(_meeting_number(day), dry_run=False, day=day, kind="evening")
    # Operations: fills, cash, NAV
    today_fills = trades[trades.date == last_day] if last_day is not None and not trades.empty else trades.iloc[0:0]
    fills = (
        ", ".join(f"{r.side} {r.shares:g} {r.ticker} @ {r.price:.2f}" for r in today_fills.itertuples()) or "no fills"
    )
    navtxt = (
        f"NAV ${nav.nav.iloc[-1]:,.2f} vs SPY-equivalent ${nav.spy_nav.iloc[-1]:,.2f}"
        if not nav.empty
        else "no NAV yet"
    )
    E.add(
        "ops",
        "cio",
        "report",
        f"Fills: {fills}"[:88],
        f"Fills on {last_day}: {fills}.\n{navtxt}.\nCash ${st['cash']:,.2f}. Pending orders: {len(pend)}.",
    )
    # Risk Manager: patrol
    if patrol:
        s = patrol["summary"]
        E.add(
            "risk",
            "cio",
            "report",
            f"Patrol: {s['ok']} OK, {s['warn']} WARN, {s['alert']} ALERT",
            "\n".join(f"[{c['status'].upper()}] {c['check']}: {c['detail']}" for c in patrol["checks"]),
        )
    # Quant: trend on every holding / pending buy
    names = (
        sorted(set(stocks.ticker) | set(pend[(pend.side == "BUY") & (pend.ticker != C.SLEEVE)].ticker))
        if not pend.empty
        else sorted(set(stocks.ticker))
    )
    lines = []
    for t in names:
        tr = _trend(t)
        if tr:
            lines.append(
                f"{t}: 50d vs 200d {tr['gap']:+.1f}%, price vs 200d {tr['vs200']:+.1f}%, 1y vol {tr['vol']:.0f}%"
            )
    spy = _trend(C.BENCHMARK)
    if spy:
        lines.append(
            f"SPY: price vs 200d {spy['vs200']:+.1f}% (sleeve {'ON' if spy['vs200'] > 0 or not C.SLEEVE_TREND_GATE else 'OFF'})"
        )
    E.add(
        "quant",
        "cio",
        "report",
        (lines[0] if lines else "No holdings to check.")[:88],
        "\n".join(lines) or "No holdings to check.",
    )
    # Devil's Advocate: the weakest spot in the book, from data only
    if not stocks.empty:
        d = stocks.stop / stocks.last_close - 1
        r = stocks.loc[d.idxmax()]
        E.add(
            "devil",
            "cio",
            "report",
            f"Weakest: {r.ticker}, {(r.stop / r.last_close - 1):+.1%} to its stop",
            f"Closest to its stop: {r.ticker} (close {r.last_close:.2f}, stop {r.stop:.2f}).",
        )
    else:
        E.add("devil", "cio", "report", "Nothing held yet. Nothing to attack.", "No open stock positions tonight.")
    # Research: assignment status + degen gossip
    dl = _degen_line()
    pitch_open = _pitch_open(asg, last_day)
    E.add(
        "research",
        "cio",
        "report",
        "Pitches requested: meeting needed." if pitch_open else "No new research tonight (quiet mode).",
        f"Morning assignment: {asg.get('tasks', {}).get('research', 'none')}\nDegen Alley: {dl or 'no data'}.",
    )

    reasons = []
    sleeve_queued = not pend.empty and (pend.ticker == C.SLEEVE).any()
    # a sleeve warn whose order is already queued is handled by code; it needs no meeting
    bad = [
        c
        for c in (patrol or {}).get("checks", [])
        if c["status"] != "ok" and not (c["check"] == "sleeve" and sleeve_queued)
    ]
    if bad:
        reasons.append(f"patrol {patrol['status']}")
    if not pend.empty and pend.reason.astype(str).str.startswith("stop hit").any():
        reasons.append("stop hit")
    out = {"date": day}
    if pitch_open:
        try:
            out["candidates"], out["prescreen"] = _prescreen(set(stocks.ticker))
        except Exception as e:  # can't screen: let the AI meeting decide, as before
            out["candidates"], out["prescreen"] = None, f"prescreen failed ({type(e).__name__}): AI screens"
        if out["candidates"] is None or out["candidates"]:
            reasons.append("morning asked for pitches")
    out = {"needs_meeting": bool(reasons), "reasons": reasons, **out}
    (C.DATA / "evening_check.json").write_text(json.dumps(out, indent=2))
    return out


def quiet() -> str:
    """A quiet night, handled by code (no AI): decision-log entry + short memo, written once per day."""
    p = C.DATA / "evening_check.json"
    if not p.exists():
        return "no evening reports yet: run python -m fund.reports evening first"
    chk = json.loads(p.read_text())
    if chk.get("needs_meeting"):
        return "meeting needed: not a quiet night"
    today = chk["date"]
    dec = C.DATA / "decisions.md"
    logged = dec.read_text() if dec.exists() else ""
    if f"## {today}: Meeting #" in logged:
        # evening() just restarted tonight's message log, so put the decision back
        if f"## {today}: Meeting #{_meeting_number(today)} (quiet)" in logged and not any(
            e["type"] == "decision" for e in E.load()["events"]
        ):
            E.add("cio", "ops", "decision", "No stock trade tonight.")
        return "already logged today"
    nav, trades, pend = P.read(P.F_NAV), P.read(P.F_TRADES), P.read(P.F_PENDING)
    patrol = json.loads((C.DATA / "patrol.json").read_text()) if (C.DATA / "patrol.json").exists() else None
    last_day = nav.date.iloc[-1] if not nav.empty else None
    fills = trades[trades.date == last_day] if last_day is not None and not trades.empty else trades.iloc[0:0]
    filltxt = ", ".join(f"{r.side} {r.shares:g} {r.ticker} @ {r.price:.2f}" for r in fills.itertuples()) or "no fills"
    navtxt = (
        (
            f"NAV ${nav.nav.iloc[-1]:,.2f} vs SPY-equivalent ${nav.spy_nav.iloc[-1]:,.2f} "
            f"({nav.nav.iloc[-1] / nav.spy_nav.iloc[-1] - 1:+.2%})"
        )
        if not nav.empty
        else "no NAV yet"
    )
    ptxt = f"patrol {patrol['status'].upper()} ({patrol['summary']['ok']} ok)" if patrol else "no patrol"
    n = _meeting_number(today)
    with open(dec, "a") as fh:
        fh.write(
            f"\n## {today}: Meeting #{n} (quiet)\nQuiet night, no trade (written by code, no AI meeting). "
            f"{navtxt}. Fills: {filltxt}. Pending orders: {len(pend)}. {ptxt.capitalize()}.\n"
        )
    memo = C.ROOT / "memos" / f"{today}.md"
    if not memo.exists():
        memo.parent.mkdir(exist_ok=True)
        memo.write_text(
            f"---\ntype: memo\ndate: {today}\nmeeting: {n}\nkind: quiet\ntags: [memo, quiet]\n---\n"
            f"# Quiet night: {today}\n\nNo meeting needed, so no AI ran (zero tokens).\n\n"
            f"- {navtxt}\n- Fills: {filltxt}\n- Pending orders: {len(pend)}\n- {ptxt.capitalize()}\n\n"
            f"Residents' reports: [[Reports/Evening/{today}|{today}]]\n"
        )
    E.add("cio", "ops", "decision", "No stock trade tonight.")
    return f"quiet night logged as meeting #{n}"


if __name__ == "__main__":
    cmd = (sys.argv[1:] or ["evening"])[0]
    if cmd == "evening":
        print(json.dumps(evening(), indent=2))
    elif cmd == "quiet":
        print(quiet())
    sys.exit(0)
