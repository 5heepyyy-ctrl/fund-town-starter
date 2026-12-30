"""Obsidian vault writer: turns every report in data/ into a readable note. Plain code, no AI, no tokens.

  python -m fund.vault all        everything below
  python -m fund.vault degen      Degen/Degen Alley.md (live summary, refreshed every hourly tick)
  python -m fund.vault evening    Reports/Evening/<date>.md (residents' reports + patrol + check)
  python -m fund.vault review     Reports/Fund Review.md (fund vs SPY, closed trades, triggers)
  python -m fund.vault tokens     Ops/Token Usage.md (from data/tokens.csv)
  python -m fund.vault home       Home.md (start page, rebuilt from data)

Notes written here are OVERWRITTEN by code: don't hand-edit them. Hand-written notes (memos, stock notes,
the changelog) are never touched, except that Ops/Changelog.md is created if missing.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

from . import config as C
from . import degen as DG

ROOT = C.ROOT
AUTO = "> Written by code from `data/` (no AI). Don't edit: it's rebuilt automatically.\n"


def _j(p: Path, default=None):
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except Exception:
        return default


def _csv(p: Path) -> pd.DataFrame:
    return pd.read_csv(p) if p.exists() and p.stat().st_size > 40 else pd.DataFrame()


def _write(rel: str, front: dict, body: str) -> Path:
    p = ROOT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    fm = (
        "---\n"
        + "".join(f"{k}: {json.dumps(v) if isinstance(v, (list, dict)) else v}\n" for k, v in front.items())
        + "---\n"
    )
    p.write_text(fm + body.rstrip() + "\n")
    return p


def _box(kind: str, title: str, body: str = "") -> str:
    """Obsidian callout: colored box. kind: success (green) / danger (red) / warning (orange) / info (blue) / tip / note."""
    return f"> [!{kind}] {title}" + (("\n> " + body.replace("\n", "\n> ")) if body else "") + "\n"


def _money(v) -> str:
    return "no data" if v is None or (isinstance(v, float) and pd.isna(v)) else f"${float(v):,.2f}"


def _lvl(v, sign: str) -> str:
    return "none" if not v else f"{sign}{float(v) * 100:g}%"


def _pct(v, d=1) -> str:
    return "–" if v is None else f"{float(v) * 100:+.{d}f}%"


# ------------------------------------------------------------------ Degen
def degen() -> Path:
    d = C.DATA / "degen"
    st, s, h = _j(d / "state.json", {}), DG.strategy(), _j(d / "health.json")
    nav, notes = _csv(d / "nav.csv"), _j(d / "trade_notes.json", [])
    if len(nav) and "life" in nav:
        nav = nav[nav.life == st.get("life")]  # his own equity rows only
    notes = [n for n in notes if n.get("life") == st.get("life")]
    pz = st.get("persona") or {}
    jail, lives = _j(d / "jail.json", []), _j(d / "lives.json", [])
    eq = float(nav.equity.iloc[-1]) if len(nav) else st.get("cash")
    pos = st.get("positions", {})
    lines = [
        "# Degen Alley\n",
        AUTO,
        "Paper crypto sandbox, a **program, not an AI**. Rules: [[RULES]]. Live page: http://127.0.0.1:8787\n",
        _box(
            {"ALIVE": "success", "AWAITING_PICK": "warning"}.get(st.get("status"), "danger"),
            {
                "ALIVE": "✅ ALIVE",
                "AWAITING_PICK": (
                    "🟠 JAILED: pick his successor (A/B/C/D)"
                    if st.get("vacant_reason") == "jailed"
                    else "🟠 DEAD: waiting for your A/B/C/D pick"
                ),
            }.get(st.get("status"), f"🔴 {st.get('status')}")
            + f" · #{st.get('life', 1)} {pz.get('name', '')}",
        ),
        f'*{pz.get("age", "?")}, {pz.get("vibe", "?")}. Says things like: "{(pz.get("lines") or ["..."])[0].capitalize()}"*\n'
        if pz
        else "",
        "## Now",
        f"- Equity: **{_money(eq)}** (every life starts at {_money(C.DEGEN_CAPITAL)}) · cash {_money(st.get('cash'))}",
        f"- Holding: {', '.join(c.split('-')[0] for c in pos) or 'nothing (all in cash)'} ({len(pos)}/5 slots)",
        f"- Strategy: **{s.get('name', '?')}** {s.get('lev', '?')}× · stop {_lvl(s.get('stop_pct'), '-')} · target {_lvl(s.get('tp_pct'), '+')}"
        f" · set {s.get('set_on', '?')} by {s.get('set_by', '?')}",
        f"- Fees + funding paid: {_money((st.get('fees_paid') or 0) + (st.get('funding_paid') or 0))}",
        f"- Last tick: {nav.time.iloc[-1] if len(nav) else 'none'} (UTC)\n",
    ]
    if h:
        lines += [
            "## Scorecard (per trade)",
            _box(
                {"ON TARGET": "success", "OFF TARGET": "danger"}.get(h["verdict"], "warning"),
                {"ON TARGET": "✅ ON TARGET", "OFF TARGET": "🔴 OFF TARGET"}.get(h["verdict"], "🟠 " + h["verdict"]),
                h["why"],
            ),
            f"- Win rate (last {h['window']}): {'–' if h['win_rate'] is None else f'{h["win_rate"]:.0%}'} · target ≥ 28%",
            f"- Real risk:reward: {'–' if not h['rr'] else f'1:{h["rr"]:.1f}'} · target 1:3 (floor 1:2)",
            f"- Trades on this strategy: {h['trades']} ({h.get('bets', '?')} separate bets: same-hour entries are one bet) · the Bastion reviews him every {h['review_every']}"
            f" ({'DUE' if h['review_due'] else str(h['trades_to_review']) + ' to go'}; OFF TARGET = jail)\n",
        ]
    lines += [f"## The Bastion's jail ({len(jail)}/2) · [[Degen/The Jail|details]]"]
    lines += [
        f"- #{c['life']} {(c.get('persona') or {}).get('name', '')}: jailed {c['jailed_at']} for {c['why']}; "
        f"probation until {c['probation_until']} UTC"
        for c in jail
    ] or ["- Empty."]
    lines += [""]
    lines += [
        "## Last 10 closed trades",
        "| Closed (UTC) | Coin | Held | Price move | On margin | Why |",
        "|---|---|---|---|---|---|",
    ]
    for n in notes[-10:][::-1]:
        lines.append(
            f"| {n['closed_at']} | {n['coin'].split('-')[0]} | {n['hours_held']}h | {_pct(n['price_move'], 2)} "
            f"| {_pct(n['pnl_on_margin'], 2)} | {n['why_closed']} |"
        )
    if not notes:
        lines.append("| – | – | – | – | – | no closed trades yet |")
    wk = sorted((d / "weekly").glob("*.json")) if (d / "weekly").exists() else []
    if wk:
        lines += ["\n## Weekly reports"] + [f"- [[Degen/Weekly/{p.stem}|Week ending {p.stem}]]" for p in wk[::-1][:8]]
        for p in wk:
            weekly(_j(p, {}), p.stem)
    if lives:
        lines += [f"\n## The handbook ({len(lives)} entries) · [[Degen/The Handbook|read it]]"]
        lines += [f"- #{l['life']} {l.get('name') or ''}: {l.get('lesson') or l['cause']}" for l in lives[::-1][:5]]
    jail_note(jail)
    handbook_note(lives)
    return _write(
        "Degen/Degen Alley.md",
        {
            "type": "report",
            "tags": ["degen", "auto"],
            "cssclasses": ["fund-degen"],
            "updated": C.today().isoformat(),
        },
        "\n".join(lines),
    )


def jail_note(jail: list) -> Path:
    lines = [
        "# The Bastion's jail\n",
        AUTO,
        "Back to [[Degen/Degen Alley|Degen Alley]] · Rules: [[RULES]]\n",
        "Every 25 closed trades the Bastion reviews the alley Degen. OFF TARGET means jail: he keeps trading from his cell "
        "for 5 days. If he makes money AND beats the alley Degen over those 5 days, they swap places; otherwise he's kicked "
        "out of town and leaves his handbook entry. 2 cells; when full, the one jailed longest ago goes first.\n",
    ]
    for c in jail:
        pz = c.get("persona") or {}
        lines += [
            f"## #{c['life']} {pz.get('name', '')}",
            f"- Jailed {c['jailed_at']} UTC for: {c['why']}",
            f"- Equity at jailing {_money(c['equity_at_jail'])} · cash now {_money(c['cash'])} · holding "
            f"{', '.join(k.split('-')[0] for k in c['positions']) or 'nothing'}",
            f"- Strategy: {c['strategy'].get('name')} {c['strategy'].get('lev')}× · probation until **{c['probation_until']} UTC**\n",
        ]
    if not jail:
        lines.append("Both cells are empty.")
    return _write(
        "Degen/The Jail.md",
        {
            "type": "report",
            "tags": ["degen", "auto"],
            "cssclasses": ["fund-degen"],
            "updated": C.today().isoformat(),
        },
        "\n".join(lines),
    )


def handbook_note(lives: list) -> Path:
    lines = [
        "# The handbook\n",
        AUTO,
        "Back to [[Degen/Degen Alley|Degen Alley]]\n",
        "Every Degen who leaves town (kicked out or dead) writes down what happened. Every new Degen inherits it, and the "
        "A/B/C/D options never offer a strategy written down here.\n",
        "| # | Who | Strategy | Ended | Why | Closed trades | Won | Best | Worst |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for l in lives[::-1]:
        s_ = l.get("strategy") or {}
        lines.append(
            f"| {l['life']} | {l.get('name') or ''} | {s_.get('name')} {s_.get('lev')}× | {l['ended']} | {l['cause']} | "
            f"{l.get('closed_trades', '–')} | {'–' if l.get('win_rate') is None else f'{l["win_rate"]:.0%}'} | "
            f"{l.get('best') or '–'} | {l.get('worst') or '–'} |"
        )
    if not lives:
        lines.append("| – | – | – | – | nobody has left town yet | – | – | – | – |")
    return _write(
        "Degen/The Handbook.md",
        {
            "type": "report",
            "tags": ["degen", "auto"],
            "cssclasses": ["fund-degen"],
            "updated": C.today().isoformat(),
        },
        "\n".join(lines),
    )


def weekly(rep: dict, stem: str) -> Path:
    s = rep.get("strategy_now", {})
    body = "\n".join(
        [
            f"# Degen weekly report: week ending {stem}\n",
            AUTO,
            "Back to [[Degen/Degen Alley|Degen Alley]]\n",
            f"- Survived the week: **{'yes' if rep.get('survived_week') else 'no'}** (lives lost: {rep.get('lives_lost_this_week', 0)})",
            f"- Equity now: {_money(rep.get('equity_now'))} · BTC buy-and-hold: {_money(rep.get('btc_hold_now'))}",
            f"- Trades: {rep.get('trades', 0)} · fees {_money(rep.get('fees'))} · slot liquidations {rep.get('slot_liquidations', 0)}",
            f"- Strategy: {s.get('name', '?')} {s.get('lev', '?')}×",
        ]
    )
    return _write(
        f"Degen/Weekly/{stem}.md",
        {"type": "report", "tags": ["degen", "weekly", "auto"], "cssclasses": ["fund-degen"], "date": stem},
        body,
    )


# ------------------------------------------------------------------ evening reports
def evening(day: str | None = None) -> Path | None:
    chk = _j(C.DATA / "evening_check.json")
    ev = _j(C.DATA / "events.json", {})
    if not chk:
        return None
    day = day or chk.get("date") or C.today().isoformat()
    who = {
        "cio": "CIO",
        "research": "Research Analyst",
        "quant": "Quant Analyst",
        "devil": "Devil's Advocate",
        "risk": "Risk Manager",
        "ops": "Operations",
    }
    rep = [e for e in ev.get("events", []) if e.get("type") == "report"]
    pr = _j(C.DATA / "patrol.json")
    lines = [
        f"# Evening reports: {day}\n",
        AUTO,
        "Back to [[Home]]\n",
        _box("warning", "🟠 MEETING NEEDED: " + ", ".join(chk["reasons"]))
        if chk.get("needs_meeting")
        else _box("success", "✅ QUIET NIGHT: no meeting needed, no AI ran, zero tokens"),
    ]
    for e in rep:
        lines += [f"## {who.get(e['from'], e['from'])} → CIO", e.get("full") or e.get("text", ""), ""]
    if pr:
        icon = {"ok": "✅", "warn": "🟠", "alert": "🔴"}
        lines += [
            f"## Patrol ({pr['time']})",
            _box(
                {"ok": "success", "warn": "warning"}.get(pr["status"], "danger"),
                f"{icon.get(pr['status'], '🔴')} PATROL {pr['status'].upper()}",
            ),
            "| Check | Status | Detail |",
            "|---|---|---|",
        ]
        lines += [
            f"| {c['check']} | {icon.get(c['status'], '🔴')} {c['status'].upper()} | {c['detail']} |"
            for c in pr["checks"]
        ]
    return _write(
        f"Reports/Evening/{day}.md",
        {"type": "report", "tags": ["report", "evening", "auto"], "cssclasses": ["fund-report"], "date": day},
        "\n".join(lines),
    )


# ------------------------------------------------------------------ fund review
def review() -> Path | None:
    r = _j(C.DATA / "review.json")
    if not r:
        return None
    si, t = r.get("since_inception"), r.get("trades", {})
    lines = [
        "# Fund review\n",
        AUTO,
        "How the stock fund is doing vs SPY. The strategy itself is judged only at the "
        "quarterly review (needs 20 closed trades and a full quarter). Back to [[Home]]\n",
    ]
    for k, label in (
        ("since_inception", "Since inception"),
        ("this_quarter", "This quarter"),
        ("this_month", "This month"),
    ):
        x = r.get(k)
        if x:
            lines.append(
                f"- **{label}** ({x['from']} → {x['to']}): fund {_pct(x['fund']['return'], 2)} (Sharpe {x['fund']['sharpe']}, "
                f"worst drop {_pct(x['fund']['max_drawdown'])}) vs SPY {_pct(x['spy']['return'], 2)} (Sharpe {x['spy']['sharpe']}, "
                f"worst drop {_pct(x['spy']['max_drawdown'])})"
            )
    if not si:
        lines.append("- Not enough history yet.")
    lines += ["", "## Closed stock trades"]
    if t.get("closed"):
        lines += [
            f"- {t['closed']} closed · win rate {t['win_rate']:.0%} · avg win {_money(t['avg_win'])} · avg loss {_money(t['avg_loss'])}",
            f"- Payoff {t['payoff']} · profit factor {t['profit_factor']} · expectancy {_money(t['expectancy'])} per trade · total {_money(t['total_pnl'])}",
        ]
    else:
        lines.append("- None yet.")
    lines += [
        "",
        _box("danger", "🔴 EARLY REVIEW TRIGGERED", "; ".join(r["early_review"]))
        if r["early_review"]
        else _box("success", "✅ No early-review triggers"),
        _box("info", "Verdict status", r["verdict_note"]),
    ]
    e = r.get("echo") or {}
    if e.get("pitches"):
        lines += [
            "",
            "## Echo meter (are the reviewers independent?)",
            f"- Last {e['meetings']} meetings, {e['pitches']} pitches · unanimous {e['unanimous_rate']:.0%}",
            "- Dissent rate: " + " · ".join(f"{k} {v:.0%}" for k, v in e["dissent_rate"].items()),
            f"- Dissent changed the outcome {e['dissent_changed_outcome']} times · Devil's strong objections: "
            f"{e['devil_bear_high_or_medium']} ({e['of_which_passed']} ended in no trade)",
        ]
        lines += [_box("warning", "🟠 ECHO WARNING", w) for w in e.get("warnings", [])]
    return _write(
        "Reports/Fund Review.md",
        {
            "type": "report",
            "tags": ["report", "fund", "auto"],
            "cssclasses": ["fund-report"],
            "updated": C.today().isoformat(),
        },
        "\n".join(lines),
    )


# ------------------------------------------------------------------ tokens
def tokens() -> Path | None:
    p = C.DATA / "tokens.csv"
    df = _csv(p)
    lines = [
        "# Token usage\n",
        AUTO,
        "Every AI run of this fund, measured from Claude Code's run logs on this computer (`python -m fund.tokens`). "
        "**Weighted** = cost-equivalent tokens (input 1, cache write 1.25, cache read 0.1, output 5). "
        "Aim: keep each routine close to its **leanest complete run**. Changes: [[Ops/Changelog]]\n",
    ]
    if df.empty:
        lines.append("No AI routine runs measured yet.")
    else:
        df = df.sort_values("start")
        lines += [
            "## By routine",
            "| Routine | Runs | Last (weighted) | Leanest | Last vs leanest | Avg |",
            "|---|---|---|---|---|---|",
        ]
        for k, g in df.groupby("routine"):
            last, lean = g.weighted.iloc[-1], g.weighted.min()
            lines.append(
                f"| {k} | {len(g)} | {last:,.0f} | {lean:,.0f} | {(last / lean - 1) * 100:+.0f}% | {g.weighted.mean():,.0f} |"
            )
        lines += [
            "",
            "## Last 15 runs",
            "| Start (UTC) | Routine | Weighted | Input | Cache write | Cache read | Output | Subagents |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in df.tail(15)[::-1].itertuples():
            lines.append(
                f"| {r.start} | {r.routine} | {r.weighted:,.0f} | {r.input:,.0f} | {r.cache_write:,.0f} | {r.cache_read:,.0f} "
                f"| {r.output:,.0f} | {r.subagents} |"
            )
    _changelog()
    return _write(
        "Ops/Token Usage.md",
        {
            "type": "report",
            "tags": ["ops", "tokens", "auto"],
            "cssclasses": ["fund-ops"],
            "updated": C.today().isoformat(),
        },
        "\n".join(lines),
    )


def _changelog() -> None:
    p = ROOT / "Ops" / "Changelog.md"
    if not p.exists():
        p.parent.mkdir(exist_ok=True)
        p.write_text(
            "---\ntype: log\ntags: [ops]\ncssclasses: [fund-ops]\n---\n# Changelog\n\nEvery change to the fund: what, why, "
            "expected effect, how to undo it (git), and a `**Judge by:** YYYY-MM-DD <metric, pass bar>` line. Newest first.\n\n"
        )


# ------------------------------------------------------------------ Home
def glance() -> list[str]:
    """One line per department, from the same files their own reports use. Each line fails on its own."""
    out = ["## Departments at a glance (refreshed every hour)"]

    def line(fn):
        try:
            out.append(fn())
        except FileNotFoundError as e:  # not {e}: it holds the full path, and Home.md may be pushed
            out.append(f"- (nothing yet: {Path(e.filename or '').name} comes with the first run that makes it)")
        except Exception as e:  # a broken line must never break Home
            out.append(f"- (unavailable: {type(e).__name__})")

    def fund():
        cash = json.loads((C.DATA / "cash.json").read_text())["cash"]
        pos, pend = _csv(C.DATA / "portfolio.csv"), _csv(C.DATA / "pending_orders.csv")
        n = len([t for t in pos.ticker if t != C.SLEEVE]) if len(pos) else 0
        return f"- **The fund:** cash ${cash:,.2f} · {n} stock holdings · orders waiting: {len(pend)} · [[Reports/Fund Review|review]]"

    def degen_():
        st = json.loads((C.DATA / "degen" / "state.json").read_text())
        h = (
            json.loads((C.DATA / "degen" / "health.json").read_text())
            if (C.DATA / "degen" / "health.json").exists()
            else {}
        )
        strat = DG.strategy()
        jail = (
            json.loads((C.DATA / "degen" / "jail.json").read_text())
            if (C.DATA / "degen" / "jail.json").exists()
            else []
        )
        who = (st.get("persona") or {}).get("name", "")
        return (
            f"- **The Degen** (lone wolf): #{st['life']} {who} · {st['status']} · cash ${st['cash']:,.2f} · {strat.get('name')} "
            f"{strat.get('lev')}× · next review in {h.get('trades_to_review', '?')} trades · jail {len(jail)}/2 · [[Degen/Degen Alley|details]]"
        )

    def crucible():
        from . import research as RS

        xs, last = RS.ideas(), RS.latest_round()
        n = lambda st: sum(x["status"] == st for x in xs)
        return (
            f"- **The Crucible:** {n('PASSED')} passed · {n('FAILED')} failed · {n('NOT PROVABLE')} not provable · {n('UNTESTABLE')} untestable · {n('QUEUED')} in the inbox"
            + (f" · last round {last['time'].replace('T', ' ')}" if last else "")
            + " · [[Research/The Crucible|details]]"
        )

    def wire():
        w = json.loads((C.DATA / "scanner" / "latest.json").read_text())
        return f"- **The Wire:** last sweep {str(w['time']).replace('T', ' ')} UTC · {w.get('total_headlines', 0)} headlines kept · [[Scanner/The Wire|details]]"

    for fn in (fund, degen_, crucible, wire):
        line(fn)
    return out + [""]


def home() -> Path:
    memos = sorted((ROOT / "memos").glob("*.md"))
    pos, pend, wl = _csv(C.DATA / "portfolio.csv"), _csv(C.DATA / "pending_orders.csv"), _csv(C.DATA / "watchlist.csv")
    stock_link = lambda t: f"[[stocks/{t}|{t}]]" if (ROOT / "stocks" / f"{t}.md").exists() else t
    held = [stock_link(t) for t in pos.ticker if t != C.SLEEVE] if len(pos) else []
    sleeve = C.SLEEVE in set(pos.ticker) if len(pos) else False
    pending = [f"{r.side} {r.shares:g} {stock_link(r.ticker)}" for r in pend.itertuples()] if len(pend) else []
    verdict = lambda v: (
        [stock_link(r.ticker) for r in wl.itertuples() if str(r.verdict).upper().startswith(v)] if len(wl) else []
    )
    evenings = sorted((ROOT / "Reports" / "Evening").glob("*.md")) if (ROOT / "Reports" / "Evening").exists() else []
    lines = [
        f"# {C.NAME}: Home\n",
        "**Paper money only.** Owner: you. CIO: Claude.\n",
        AUTO,
        "## Start here",
        "- [[RULES]]: the fund's rules and Degen Alley's rules (only the owner edits them) · [[data/decisions|Decision log]]",
        f"- Latest memo: {f'[[memos/{memos[-1].stem}|{memos[-1].stem}]]' if memos else 'none yet'}"
        + (
            " · recent: " + " · ".join(f"[[memos/{m.stem}|{m.stem}]]" for m in memos[-6:-1][::-1])
            if len(memos) > 1
            else ""
        ),
        "",
        *glance(),
        "## Reports (rebuilt by code, no AI)",
        "- [[Reports/Fund Review|Fund review]]: fund vs SPY, closed trades, early-review triggers",
        f"- Evening reports: {' · '.join(f'[[Reports/Evening/{e.stem}|{e.stem}]]' for e in evenings[-5:][::-1]) or 'none yet'}",
        "- [[Degen/Degen Alley|Degen Alley]]: live summary, scorecard, trades, weekly reports",
        "- [[People/Company|The company]]: every resident's personnel file (track record, notebook, work log) and full meeting records",
        "- [[Ops/Token Usage|Token usage]] · [[Ops/Changelog|Changelog]]",
        "- [[Scanner/The Wire|The Wire]]: news, SEC filings, macro, earnings for our stocks (swept every 3 hours, no AI)",
        "- [[Research/The Crucible|The Crucible]]: every strategy idea tested before anyone suggests it (inbox daily, rounds every other day)",
        "",
        "## Stocks",
        f"- Held: {' · '.join(held) or 'none'}{' · plus the SPY sleeve' if sleeve else ''}",
        f"- Orders waiting for the next open: {' · '.join(pending) or 'none'}",
        f"- Watching: {' · '.join(verdict('WATCH')) or 'none'}",
        f"- Passed / vetoed: {' · '.join(verdict('VETO') + verdict('PASS')) or 'none'}",
        "",
        "## Folders",
        "- 📝 `memos` CIO memos · 📈 `stocks` one note per stock · 🗣️ `Meetings` full transcripts · 👥 `People` residents",
        "- 📊 `Reports` · 🎲 `Degen` · 📡 `Scanner` · ⚙️ `Ops`: written by code · 🧪 `Research`: open "
        "[[Research/The Crucible|The Crucible]] for every test verdict",
    ]
    p = ROOT / "Home.md"
    p.write_text("---\ncssclasses: [fund-home]\ntags: [home]\n---\n" + "\n".join(lines) + "\n")
    return p


def all_() -> None:
    from . import people

    for f in (degen, evening, review, tokens, people.build, home):
        try:
            f()
        except Exception as e:  # one broken report must never stop the others
            print(f"vault: {f.__name__} failed: {e}")


if __name__ == "__main__":
    cmd = (sys.argv[1:] or ["all"])[0]
    {"all": all_, "degen": degen, "evening": evening, "review": review, "tokens": tokens, "home": home}.get(
        cmd, all_
    )()  # people: fund.people
    sys.exit(0)
