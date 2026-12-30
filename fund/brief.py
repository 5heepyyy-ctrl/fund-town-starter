"""CIO brief: everything the CIO needs for a routine, on one page, so a run reads ONE output instead of
a dozen files. Plain code, no AI.

  python -m fund.brief
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from . import config as C
from . import data as D


def _j(name, default=None):
    p = C.DATA / name
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except Exception:
        return default


def _run(*args) -> str:
    r = subprocess.run([sys.executable, "-m", *args], cwd=C.ROOT, capture_output=True, text=True, timeout=120)
    return (r.stdout or r.stderr).strip()


# Each writes only its own file and none reads another's output, so they can run side by side.
SCRIPTS = (
    ("fund.portfolio", "status"),
    ("fund.riskx",),
    ("fund.review",),
    ("fund.shadow",),
    ("fund.postmortem",),
    ("fund.scorecard", "report"),
    ("fund.degen_live", "status"),
)


def check_alert(logs, now=None) -> str:
    """'' when the newest health-check receipt is OK and under 30 h old (scripts/run.sh check writes it)."""
    found = sorted(logs.glob("*-check.log"))
    if not found:
        return "## Health check: MISSING, no logs/*-check.log. Run scripts/run.sh check"
    age = ((now or time.time()) - found[-1].stat().st_mtime) / 3600
    words = found[-1].read_text(encoding="utf-8", errors="replace").split()
    if words[-2:] != ["CHECK", "OK"]:
        return f"## Health check: FAILED or cut short, see logs/{found[-1].name}"
    return (
        f"## Health check: STALE, last receipt {age:.0f} h ago (logs/{found[-1].name}). Run scripts/run.sh check"
        if age > 30
        else ""
    )


def brief() -> str:
    out = [
        "# CIO BRIEF (all numbers from scripts/data)",
        f'Next US trading day: {D.next_session()} (the "date" to write in data/assignments.json)',
    ]
    with ThreadPoolExecutor(4) as ex:  # 4 at a time: the hourly Degen tick shares this computer
        got = dict(zip(SCRIPTS, ex.map(lambda a: _run(*a), SCRIPTS)))
    st = got["fund.portfolio", "status"].splitlines()
    keep = [
        l
        for l in st
        if l.strip()
        and not l.startswith(" ")
        and not l.startswith("20")
        and "Pending orders" not in l
        and not l.startswith("ticker ")
        and not l.lstrip().startswith("created")
    ]
    out.append("## Books\n" + "\n".join(keep))
    pos = C.DATA / "portfolio.csv"
    if pos.exists() and pos.stat().st_size > 60:
        out.append(
            "Holdings: "
            + "; ".join(
                f"{r.ticker} {r.shares:g} @ {r.entry_price:.2f}, last {r.last_close:.2f}, stop {r.stop:.2f}"
                if r.ticker != C.SLEEVE
                else f"SPY sleeve {r.shares:g} sh"
                for r in pd.read_csv(pos).itertuples()
            )
        )
    out.append(got["fund.riskx",])
    pend = C.DATA / "pending_orders.csv"
    if pend.exists() and pend.stat().st_size > 40:
        out.append("Pending: " + "; ".join(f"{r.side} {r.shares:g} {r.ticker}" for r in pd.read_csv(pend).itertuples()))
    cl = C.DATA / "clamps.csv"
    if cl.exists():
        out.append(
            "Size cuts at fill (last 3): "
            + "; ".join(
                f"{r.date} {r.ticker} {r.ordered:g}->{r.filled:g} ({r.why})"
                for r in pd.read_csv(cl).tail(3).itertuples()
            )
        )
    dec = (C.DATA / "decisions.md").read_text() if (C.DATA / "decisions.md").exists() else ""
    parts = re.split(r"(?m)^## ", dec)
    if len(parts) > 1:
        last = "## " + parts[-1].strip()
        out.append("## Last decision\n" + "\n".join(last.splitlines()[:6]))
    pr = _j("patrol.json")
    if pr:
        bad = [f"[{c['status'].upper()}] {c['check']}: {c['detail']}" for c in pr["checks"] if c["status"] != "ok"]
        out.append(
            f"## Patrol: {pr['status'].upper()} ({pr['summary']['ok']} ok)" + ("\n" + "\n".join(bad) if bad else "")
        )
    ev = _j("evening_check.json")
    if ev:
        out.append(
            f"## Last evening check ({ev.get('date')}): meeting {'NEEDED: ' + ', '.join(ev['reasons']) if ev['needs_meeting'] else 'not needed'}"
        )
    if C.TOWN["auto_push"]:
        bk = subprocess.run(
            ["git", "log", "-1", "--format=%cs", "@{upstream}"], cwd=C.ROOT, capture_output=True, text=True
        ).stdout.strip()
        if bk and (pd.Timestamp(C.today()) - pd.Timestamp(bk)).days > 5:  # a long weekend is a normal gap
            out.append(f"## Backup: STALE, the last pushed commit is from {bk}. See logs/*-mech.log")
    if alert := check_alert(C.ROOT / "logs"):
        out.append(alert)
    out.append("## Fund vs SPY\n" + got["fund.review",] + "\n" + got["fund.shadow",] + "\n" + got["fund.postmortem",])
    out.append("## Scorecard\n" + "\n".join(got["fund.scorecard", "report"].splitlines()[:12]))
    h = _j("degen/health.json")
    out.append(
        "## Degen (program, no AI)\n"
        + got["fund.degen_live", "status"]
        + (
            f"\nScorecard: {h['verdict']} ({h['why']}); {h['trades']} trades ({h.get('bets', '?')} separate bets: same-hour entries are one bet), review at {h['review_every']}"
            if h
            else ""
        )
        + "\n"
    )
    tk = C.DATA / "tokens.csv"
    if tk.exists() and tk.stat().st_size > 60:
        df = pd.read_csv(tk)
        df = df[df.routine != "manual"]
        if len(df):
            out.append(
                "## Tokens (weighted; keep each routine near its leanest complete run)\n"
                + "\n".join(
                    f"{k}: last {g.weighted.iloc[-1]:,.0f} | leanest {g.weighted.min():,.0f} | runs {len(g)}"
                    for k, g in df.sort_values("start").groupby("routine")
                )
            )
            met = df[(df.subagents > 0) & df.residents.notna()].sort_values("start") if "residents" in df else df[:0]
            for r in met.groupby("routine").tail(1).itertuples():
                split = sorted((x.split("=") for x in r.residents.split(";")), key=lambda x: -int(x[1]))
                out[-1] += (
                    f"\nSplit of the last {r.routine} run with residents ({r.start} UTC, {r.weighted:,.0f}): "
                    + ", ".join(f"{who} {int(n):,}" for who, n in split)
                )
    w = _j("scanner/latest.json")
    if w:
        hot = ", ".join(f"{t} {n}" for t, n in sorted(w.get("per_ticker_24h", {}).items(), key=lambda x: -x[1]) if n)
        mk = w.get("macro", {})
        gauges = " | ".join(
            f"{v['name'].split(' (')[0]} {v['last']:,} ({v['chg_1d'] * 100:+.1f}%)"
            for k, v in mk.items()
            if k in ("^TNX", "^VIX", "^GSPC")
        )
        eco = " | ".join(
            f"{e['name']}: {e['yoy'] * 100:+.1f}%" if "yoy" in e else f"{e['name']}: {e['value']}"
            for e in w.get("economy", {}).values()
        )
        fresh = [
            f"{f['ticker']} {f['form']} {f['date']}"
            for f in w.get("recent_filings", [])
            if f["form"] in ("8-K", "4", "SC 13D", "SC 13D/A")
        ][:6]
        out.append(
            f"## The Wire (scanner, last sweep {w['time']} UTC; details in Scanner/ notes)\n"
            f"New headlines 24h: {hot or 'none'}\nEarnings within 14 days: {w.get('earnings_soon') or 'none'}\n"
            f"Markets: {gauges}\nEconomy: {eco}\nRecent 8-K/insider filings: {', '.join(fresh) or 'none'}"
            + (f"\nSource errors: {len(w['errors'])}" if w.get("errors") else "")
        )
    try:
        from . import research as RS

        last, xs = RS.latest_round(), RS.ideas()
        if xs or last:
            fin = RS.get(last["finalist"]) if last and last.get("finalist") else None
            out.append(
                "## The Crucible (Research/ notes)\n"
                + (
                    f"Last round {last['time']}: search space fully explored, nothing left to sweep; rounds only test the inbox"
                    if last
                    and not last["tried"]
                    and not last.get("fund_tried")
                    and not fin
                    and not last.get("fund_finalist")
                    else f"Last round {last['time']}: Degen {len(last['tried'])} settings explored, "
                    + (f"finalist {fin['id']} {fin['status']}" if fin else "no finalist")
                    + f"; fund {len(last.get('fund_tried', []))} explored, "
                    + (
                        f"finalist {last['fund_finalist']} {RS.get(last['fund_finalist'])['status']}"
                        if last.get("fund_finalist")
                        else "no finalist"
                    )
                    if last
                    else "No round yet"
                )
                + "\nIdeas: "
                + ", ".join(
                    f"{s} {sum(x['status'] == s for x in xs)}"
                    for s in ("QUEUED", "PASSED", "FAILED", "NOT PROVABLE", "UNTESTABLE")
                )
                + "\nA PASS means ready to decide: the owner approves a rule change (RULES.md section 8)."
            )
    except Exception as e:  # the brief must never fail because of the Crucible
        out.append(f"## The Crucible: unreadable ({e})")
    nbs = []
    for k in ("research", "quant", "devil", "risk", "ops", "cio"):
        p = C.DATA / "notebooks" / f"{k}.json"
        if p.exists():
            last = json.loads(p.read_text())[-1:]
            nbs += [f"{k}: {r['kind']} {r['text']}" for r in last]
    if nbs:
        out.append(
            "## Latest notebook lines (People/ notes; `fund.people show <who>` / `ticker <T>` to pull a record)\n"
            + "\n".join(nbs)
        )
    asg = _j("assignments.json")
    if asg:
        out.append(f"## Last assignments ({asg.get('date')}): pitch_requested={asg.get('pitch_requested')}")
    cl = C.ROOT / "Ops" / "Changelog.md"
    if cl.exists():
        entries = [l for l in cl.read_text().splitlines() if l.startswith("## ")][:3]
        if entries:
            out.append("## Recent changes\n" + "\n".join(entries))
    return "\n\n".join(out)


if __name__ == "__main__":
    print(brief())
    sys.exit(0)
