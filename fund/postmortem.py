"""Post-trade review: a report card for every closed stock trade, plus the weekly scorecard. Plain code, no AI;
the CIO adds the two judgement fields (did the thesis play out, one-line lesson).

  python -m fund.postmortem                  refresh data/trade_reviews.csv, print what the CIO must do next
  python -m fund.postmortem judge TICKER CLOSED_DATE --thesis YES|PARTLY|NO --lesson "..."
  python -m fund.postmortem improved "<Ops/Changelog.md heading>"   mark the judged trades that change answered
  python -m fund.postmortem weekly           weekly scorecard: win rate, avg win/loss, fund vs SPY, idle cash
  python -m fund.postmortem lessons [T ...]  past lessons for a meeting: these tickers + the 5 latest

Code fills, per closed lot (FIFO, SPY sleeve excluded, same as fund.review):
  * return vs SPY over the same days, open to open (our fills are at the open)
  * stop:  replays the rules' stop (initial 4xATR/20%, trailing, never down); LATE if a close hit it and we sold later
  * size:  cost <= 20% and risk (entry - initial stop) <= RISK_PER_TRADE of NAV at entry, 10% slack for rounding
  * exit:  STOP / TRIM / DECISION (a meeting call must carry a written reason, RULES.md section 4)
Improvement loop: every 2 judged trades the CIO makes one change from the lessons and logs it in Ops/Changelog.md, whether
the fund is winning or losing. A change to a trading rule still needs a Crucible PASS and the owner's approval.
"""

from __future__ import annotations

import argparse
import re
import sys

import pandas as pd

from . import config as C
from . import data as D
from . import portfolio as P
from . import review as V
from . import rules as R

F = C.DATA / "trade_reviews.csv"
JUDGED = ["thesis_ok", "lesson", "improvement"]  # written by the CIO, kept across refreshes
EVERY = 2


def _open_on(df: pd.DataFrame, d) -> float | None:
    s = df.loc[df.index >= pd.Timestamp(d), "Open"]
    return float(s.iloc[0]) if len(s) else None


def _nav_before(nav: pd.DataFrame, d) -> float:
    s = nav.loc[nav.date < pd.Timestamp(d), "nav"]
    return float(s.iloc[-1]) if len(s) else C.STARTING_CAPITAL


def _card(t: dict, buys: pd.DataFrame, nav: pd.DataFrame, spy: pd.DataFrame | None) -> dict:
    row = {k: t[k] for k in ("ticker", "opened", "closed", "shares", "entry", "exit", "ret")}
    b = buys[(buys.ticker == t["ticker"]) & (buys.date == t["opened"])]
    row["thesis"] = str(b.reason.iloc[0])[:160] if len(b) else ""
    s0, s1 = (_open_on(spy, t["opened"]), _open_on(spy, t["closed"])) if spy is not None else (None, None)
    row["spy_ret"] = round(s1 / s0 - 1, 4) if s0 and s1 else None
    row["vs_spy"] = round(t["ret"] - row["spy_ret"], 4) if row["spy_ret"] is not None else None
    why = str(t["reason"]).lower()
    row["exit_kind"] = "STOP" if "stop" in why else "TRIM" if "trim" in why else "DECISION"
    row["exit_ok"] = "YES" if row["exit_kind"] != "DECISION" or len(why.strip()) > 10 else "NO (no written reason)"
    px = D.load(t["ticker"])
    if px is None or pd.Timestamp(t["opened"]) not in px.index:
        row["stop_ok"] = row["size_ok"] = "n/a (no price data)"
        return row
    atr = R.atr(px)
    i0 = px.index.get_loc(pd.Timestamp(t["opened"]))
    init = R.initial_stop(t["entry"], float(atr.iloc[i0 - 1]))
    hold = px.iloc[i0:][px.index[i0:] < pd.Timestamp(t["closed"])]
    hi = hold.Close.cummax()
    cand = pd.concat([hi - C.ATR_MULT * atr.loc[hold.index], hi * (1 - C.MIN_STOP_PCT)], axis=1).min(axis=1)
    stop = cand.cummax().clip(lower=init)
    hits = hold.index[hold.Close <= stop]
    # shortcut: replays the stop from price data, so a Risk-set stop that differs shows as LATE?; check by hand then
    if len(hits) and hits[0] < hold.index[-1]:
        row["stop_ok"] = f"LATE? close {hold.Close[hits[0]]:.2f} <= stop {stop[hits[0]]:.2f} on {hits[0].date()}"
    else:
        row["stop_ok"] = "YES"
    sh = float(b.shares.iloc[0] * b.price.iloc[0]) / t["entry"] if len(b) else t["shares"]  # in shares of today
    n = _nav_before(nav, t["opened"])
    cost, risk = sh * t["entry"] / n, sh * (t["entry"] - init) / n
    bad = [f"cost {cost:.1%} > {C.MAX_POSITION_PCT:.0%}"] * (cost > C.MAX_POSITION_PCT * 1.1) + [
        f"risk {risk:.1%} > {C.RISK_PER_TRADE:.0%}"
    ] * (risk > C.RISK_PER_TRADE * 1.1)
    row["size_ok"] = "NO (" + ", ".join(bad) + ")" if bad else f"YES (cost {cost:.1%}, risk {risk:.1%})"
    return row


def refresh() -> pd.DataFrame:
    ts = V.closed_trades()
    old = pd.read_csv(F, dtype=str).fillna("") if F.exists() else pd.DataFrame()
    if not ts:
        return old
    tr = pd.read_csv(C.DATA / "trades.csv")
    nav = P.nav()
    cards = pd.DataFrame([_card(t, tr[tr.side == "BUY"], nav, D.load(C.BENCHMARK)) for t in ts])
    if len(old):
        cards = cards.merge(old[["ticker", "opened", "closed"] + JUDGED], on=["ticker", "opened", "closed"], how="left")
    for c in JUDGED:
        cards[c] = cards[c].fillna("") if c in cards else ""
    cards.to_csv(F, index=False)
    return cards.astype({c: str for c in JUDGED})


def _trades(df: pd.DataFrame) -> int:
    return len(df[["ticker", "closed"]].drop_duplicates())  # lots of one sell are one trade


def _stats(b: pd.DataFrame) -> dict:
    t = b.drop_duplicates(
        ["ticker", "closed"]
    )  # shortcut: first lot stands for the trade; fine while we buy in one lot
    ok = lambda c: t[c].astype(str).str.startswith("YES")
    return {
        "n": len(t),
        "vs_spy": pd.to_numeric(t.vs_spy, errors="coerce").mean(),
        "win": (pd.to_numeric(t.ret) > 0).mean(),
        "thesis": (t.thesis_ok == "YES").mean(),
        "breaks": int((~(ok("stop_ok") & ok("size_ok") & ok("exit_ok"))).sum()),
    }


def scoreboard(df: pd.DataFrame) -> list[str]:
    """Judge each post-trade change on the trades after it vs the trades that prompted it.
    Main metric: average return vs SPY per trade. BETTER = it rose with no more rule breaks; WORSE = it fell and the
    win rate didn't rise; else MIXED. 2-trade samples are noisy: one WORSE is a flag, two in a row is a revert."""
    j = df[df.thesis_ok != ""] if len(df) else df
    heads = list(dict.fromkeys(h for h in j.improvement if h)) if len(j) else []
    if not heads:
        return []
    batches = [j[j.improvement == h] for h in heads] + [j[j.improvement == ""]]
    out, verdicts = [], []
    for k, h in enumerate(heads):
        b, a = _stats(batches[k]), _stats(batches[k + 1])
        if a["n"] < EVERY:
            v = f"TOO EARLY ({a['n']}/{EVERY} trades since)"
        elif a["vs_spy"] > b["vs_spy"] and a["breaks"] <= b["breaks"]:
            v = "BETTER"
        elif a["vs_spy"] < b["vs_spy"] and a["win"] <= b["win"]:
            v = "WORSE"
        else:
            v = "MIXED"
        verdicts.append(v)
        out.append(
            f"  {v}: {h[:70]} | vs SPY/trade {b['vs_spy']:+.1%} -> "
            + (
                f"{a['vs_spy']:+.1%}, win {b['win']:.0%} -> {a['win']:.0%}, thesis {b['thesis']:.0%} -> {a['thesis']:.0%}, "
                f"rule breaks {b['breaks']} -> {a['breaks']}"
                if a["n"]
                else "?"
            )
        )
    done = [v for v in verdicts if not v.startswith("TOO")]
    rec = f"Loop record: {len(heads)} changes, {done.count('BETTER')} better, {done.count('WORSE')} worse, {done.count('MIXED')} mixed"
    d0 = heads[0][:10]
    nav = P.nav()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d0) and (nav.date < pd.Timestamp(d0)).any():
        s = nav[nav.date >= nav.date[nav.date < pd.Timestamp(d0)].iloc[-1]]
        f, sp = s.nav.iloc[-1] / s.nav.iloc[0] - 1, s.spy_nav.iloc[-1] / s.spy_nav.iloc[0] - 1
        rec += f"; fund since the first change {f:+.2%} vs SPY {sp:+.2%}"
    out.insert(0, rec)
    if done[-2:] == ["WORSE", "WORSE"]:
        out.append(
            "  TWO WORSE IN A ROW: revert both and try a different kind of change next time (not more of the same)."
        )
    elif done[-1:] == ["WORSE"]:
        out.append(
            "  LAST CHANGE WORSE: keep it one more batch unless the lessons say it caused the losses; then revert."
        )
    return out


def change_checks() -> list[str]:
    """Any Ops/Changelog.md entry whose '**Judge by:** YYYY-MM-DD <metric, pass bar>' date has come and has no '**Verdict:**'."""
    p = C.ROOT / "Ops" / "Changelog.md"
    today, out = pd.Timestamp(C.today()), []
    for e in re.split(r"(?m)^## ", p.read_text(encoding="utf-8"))[1:] if p.exists() else []:
        m = re.search(r"\*\*Judge by:\*\*\s*(\d{4}-\d{2}-\d{2})\s*(.*)", e)
        if m and "**Verdict:**" not in e and pd.Timestamp(m[1]) <= today:
            out.append(f"CHANGE CHECK DUE ({m[1]}) {e.splitlines()[0][:80]}: {m[2].strip()}")
    return out


def status() -> None:
    for line in change_checks():
        print(line)
    df = refresh()
    if df.empty:
        print("Post-trade review: no closed stock trades yet.")
        return
    for line in scoreboard(df):
        print(line)
    todo = df[df.thesis_ok == ""]
    for r in todo[["ticker", "closed"]].drop_duplicates().itertuples():
        c = df[(df.ticker == r.ticker) & (df.closed == r.closed)].iloc[0]
        print(
            f"JUDGE {r.ticker} closed {r.closed}: {float(c.ret):+.1%} vs SPY {float(c.spy_ret or 'nan'):+.1%} | stop {c.stop_ok} | size {c.size_ok} "
            f"| exit {c.exit_kind} {c.exit_ok} | thesis: {c.thesis[:90]}"
        )
    if len(todo):
        print('  -> python -m fund.postmortem judge TICKER CLOSED --thesis YES|PARTLY|NO --lesson "..."')
    judged = df[(df.thesis_ok != "") & (df.improvement == "")]
    navv = P.latest_nav()
    n = _trades(judged)
    if n >= EVERY:
        mode = "WINNING: learn what wins and do more of it" if navv >= C.STARTING_CAPITAL else "STUCK: fix what loses"
        print(f"IMPROVE DUE ({mode}): {n} judged trades since the last post-trade change, NAV ${navv:,.0f}. Lessons:")
        for r in judged.itertuples():
            print(f"  {r.ticker} {r.closed} thesis {r.thesis_ok}: {r.lesson}")
        print(
            '  -> ship ONE change from these lessons (Ops/Changelog.md entry), then: python -m fund.postmortem improved "<heading>"'
        )
    else:
        print(
            f"Post-trade: {_trades(df)} closed trades reviewed; next improvement after {EVERY - n} more judged trade(s)."
        )


def lessons(tickers: list[str]) -> None:
    """Recall for the meeting: only judged trades (what was known by today), labelled with outcome and sample size."""
    df = pd.read_csv(F, dtype=str).fillna("") if F.exists() else pd.DataFrame()
    df = df[df.lesson != ""].drop_duplicates(["ticker", "closed"]) if len(df) else df
    if df.empty:
        print("Lessons: none yet (no judged closed trades).")
        return
    want = {t.upper() for t in tickers}
    pick = pd.concat([df[df.ticker.isin(want)], df.tail(5)]).drop_duplicates(["ticker", "closed"])
    print(f"Lessons from {len(df)} judged trades (small sample: evidence to weigh, not rules):")
    for r in pick.itertuples():
        print(
            f"  {r.ticker} {r.opened}..{r.closed} {float(r.ret):+.1%} vs SPY {float(r.vs_spy or 'nan'):+.1%}, "
            f"thesis {r.thesis_ok}: {r.lesson}"
        )


def judge(ticker: str, closed: str, thesis: str, lesson: str) -> None:
    df = refresh()
    m = (df.ticker == ticker.upper()) & (df.closed == closed)
    if not m.any():
        raise SystemExit(f"No closed trade {ticker} on {closed} in {F.name}.")
    df.loc[m, "thesis_ok"], df.loc[m, "lesson"] = thesis.upper(), lesson.strip()
    df.to_csv(F, index=False)
    print(f"Judged {ticker.upper()} {closed}: thesis {thesis.upper()}.")


def improved(heading: str) -> None:
    df = refresh()
    m = (df.thesis_ok != "") & (df.improvement == "")
    df.loc[m, "improvement"] = heading.strip()
    df.to_csv(F, index=False)
    print(f"Stamped {_trades(df[m])} judged trades with: {heading.strip()}")


def weekly() -> None:
    nav = P.nav()
    if nav.empty:
        print("Weekly scorecard: no NAV yet. Run scripts/run.sh mech after a US close.")
        return
    start = nav.date.iloc[-1] - pd.Timedelta(days=6)
    p = V.periods(nav)["week"]
    if p:
        print(
            f"Week {p['from']}..{p['to']}: fund {p['fund']['return']:+.2%} vs SPY {p['spy']['return']:+.2%} "
            f"({p['fund']['return'] - p['spy']['return']:+.2%})"
        )
    ts = V.closed_trades()
    for label, sub in (("this week", [t for t in ts if pd.Timestamp(t["closed"]) >= start]), ("since inception", ts)):
        s = V.trade_stats(sub)
        print(
            f"Closed stock trades {label}: {s['closed']}"
            + (
                f" | win rate {s['win_rate']:.0%} | avg win ${s['avg_win']} vs avg loss ${s['avg_loss']} | payoff {s['payoff']}"
                f" | total ${s['total_pnl']}"
                if s["closed"]
                else ""
            )
        )
    w = nav[nav.date >= start]
    cash, stocks_spy = w.cash / w.nav, w.positions_value / w.nav
    p = C.ROOT / "Ops" / "Changelog.md"
    log = p.read_text(encoding="utf-8") if p.exists() else ""
    week = [e for e in re.split(r"(?m)^## ", log)[1:] if e[:10] >= str(start.date())]
    print(
        f"Change discipline: {len(week)} changes logged this week, {sum('**Judge by:**' in e for e in week)} with a Judge-by test, "
        f"{len(change_checks())} checks overdue, {sum('REVERT' in e for e in week)} reverted"
    )
    print(
        f"Idle cash: avg {cash.mean():.0%} of NAV this week, now {cash.iloc[-1]:.0%} (invested incl. SPY sleeve: now {stocks_spy.iloc[-1]:.0%})"
    )
    df = refresh()
    if not df.empty:
        wk = df[pd.to_datetime(df.closed) >= start]
        broke = wk[
            ~wk.stop_ok.str.startswith("YES") | ~wk.size_ok.str.startswith("YES") | ~wk.exit_ok.str.startswith("YES")
        ]
        beat = pd.to_numeric(wk.vs_spy, errors="coerce")
        for line in scoreboard(df):
            print(line)
        print(
            f"Post-trade this week: {_trades(wk)} trades, {int((beat > 0).sum())} beat SPY, {_trades(broke) if len(broke) else 0} broke a rule"
            + "".join(
                f"\n  {r.ticker} {r.closed}: stop {r.stop_ok} | size {r.size_ok} | exit {r.exit_ok}"
                for r in broke.itertuples()
            )
        )


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="fund.postmortem")
    sub = ap.add_subparsers(dest="cmd")
    j = sub.add_parser("judge")
    j.add_argument("ticker")
    j.add_argument("closed")
    j.add_argument("--thesis", required=True, choices=["YES", "PARTLY", "NO", "yes", "partly", "no"])
    j.add_argument("--lesson", required=True)
    i = sub.add_parser("improved")
    i.add_argument("heading")
    sub.add_parser("weekly")
    ls = sub.add_parser("lessons")
    ls.add_argument("tickers", nargs="*")
    a = ap.parse_args(argv)
    if a.cmd == "judge":
        judge(a.ticker, a.closed, a.thesis, a.lesson)
    elif a.cmd == "improved":
        improved(a.heading)
    elif a.cmd == "lessons":
        lessons(a.tickers)
    elif a.cmd == "weekly":
        weekly()
    else:
        status()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
