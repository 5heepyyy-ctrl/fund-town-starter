"""Regression self-test of the fund's pure rules, so a loop's code change can't silently break trading logic.
Plain asserts, no test framework. Runs in `scripts/run.sh check`.
Numbers come from fund.config, so a changed parameter doesn't fail it; a broken rule does.

  python -m fund.selftest        -> "SELFTEST OK (n checks)" or the first failure, exit 1
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

import pandas as pd

from . import config as C
from . import postmortem as M
from . import review as V
from . import rules as R

CHECKS = []


def check(fn):
    CHECKS.append(fn)
    return fn


@check
def stops():
    s = R.initial_stop(100.0, 2.0)
    assert s <= 100 * (1 - C.MIN_STOP_PCT) + 1e-9 and s <= 100 - C.ATR_MULT * 2.0 + 1e-9, s
    assert R.trail_stop(90.0, 50.0, 1.0) == 90.0, "a stop must never move down"
    assert R.trail_stop(10.0, 200.0, 1.0) > 10.0, "a new high must raise the stop"


@check
def us_sessions():
    """An order gets the next US open and a close counts once it is final, wherever the town's clock is."""
    from datetime import date as day
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from . import data as D

    def at(zone, d, t):  # January 2026: Thu 8, Fri 9, Mon 12. New York is UTC-5
        return datetime.fromisoformat(f"2026-01-{d:02}T{t}").replace(tzinfo=ZoneInfo(zone))

    LA, LON, SIN, SYD = "America/Los_Angeles", "Europe/London", "Asia/Singapore", "Australia/Sydney"
    for zone, d, t, fills, closed in (
        # before the open       during the session        after the close
        (LA, 8, "06:00", 8, 7), (LA, 8, "10:00", 9, 7), (LA, 8, "14:00", 9, 8), (LA, 8, "23:00", 9, 8),
        (LON, 8, "14:00", 8, 7), (LON, 8, "18:00", 9, 7), (LON, 8, "22:00", 9, 8), (LON, 9, "01:00", 9, 8),
        (SIN, 8, "20:30", 8, 7), (SIN, 9, "02:00", 9, 7), (SIN, 9, "05:45", 9, 8), (SIN, 9, "20:30", 9, 8),
        (SYD, 9, "01:00", 8, 7), (SYD, 9, "05:00", 9, 7), (SYD, 9, "09:00", 9, 8), (SYD, 9, "22:00", 9, 8),
        # weekend: Friday after the close, Saturday, Sunday, and Monday before the US open
        (LA, 9, "14:00", 12, 9), (LA, 11, "12:00", 12, 9), (LON, 10, "12:00", 12, 9), (LON, 12, "09:00", 12, 9),
        (SIN, 10, "05:45", 12, 9), (SIN, 12, "12:00", 12, 9), (SYD, 10, "09:00", 12, 9), (SYD, 12, "09:00", 12, 9),
        # the minutes around the bell, and a bar that isn't final yet at 16:10
        ("America/New_York", 8, "09:29", 8, 7), ("America/New_York", 8, "09:30", 9, 7), ("America/New_York", 8, "16:10", 9, 7),
    ):  # fmt: skip
        now = at(zone, d, t)
        assert D.next_session(now) == day(2026, 1, fills), f"{now}: fills {D.next_session(now)}, not Jan {fills}"
        assert D.last_session(now) == day(2026, 1, closed), f"{now}: last close {D.last_session(now)}, not Jan {closed}"


@check
def sizing():
    eq, cash, px, stop = 10_000.0, 10_000.0, 50.0, 40.0
    n = R.position_size(eq, cash, px, stop)
    assert n > 0 and n * (px - stop) <= C.RISK_PER_TRADE * eq + 1e-6, n
    assert n * px <= C.MAX_POSITION_PCT * eq + 1e-6, n
    assert R.position_size(eq, C.MIN_CASH_PCT * eq, px, stop) == 0, "cash floor must block the buy"
    assert R.position_size(eq, cash, px, px) == 0 and R.position_size(eq, cash, px, math.nan) == 0


@check
def fills():
    assert R.buy_fill(100.0) > 100.0 > R.sell_fill(100.0), "slippage must cost on both sides"


@check
def trend():
    up = pd.Series(range(1, 301), dtype=float)
    assert bool(R.uptrend(up).iloc[-1]) and not bool(R.uptrend(up[::-1].reset_index(drop=True)).iloc[-1])


@check
def fifo_and_stats():
    old = C.DATA
    with tempfile.TemporaryDirectory() as d:
        Path(d, "trades.csv").write_text(
            "date,ticker,side,shares,price,slippage_bps,value,cash_after,reason\n"
            "2026-01-02,AAA,BUY,2,10,10,20,0,x\n2026-01-03,AAA,BUY,2,20,10,40,0,y\n"
            f"2026-01-05,{C.SLEEVE},BUY,1,500,10,500,0,sleeve\n2026-01-06,AAA,SELL,3,15,10,45,0,z\n"
        )
        C.DATA = Path(d)
        try:
            ts = V.closed_trades()
        finally:
            C.DATA = old
    assert [(t["entry"], t["shares"]) for t in ts] == [(10.0, 2.0), (20.0, 1.0)], ts  # FIFO, sleeve excluded
    st = V.trade_stats(ts)
    assert st["closed"] == 2 and st["win_rate"] == 0.5 and st["total_pnl"] == 5.0, st


@check
def improvement_loop():
    def rows(head, vs):
        return [
            {
                "ticker": f"T{i}{head}",
                "closed": "2026-01-0" + str(i + 1),
                "ret": v,
                "vs_spy": v,
                "thesis_ok": "YES",
                "improvement": head,
                "stop_ok": "YES",
                "size_ok": "YES",
                "exit_ok": "YES",
            }
            for i, v in enumerate(vs)
        ]

    df = pd.DataFrame(rows("change A", [-0.05, -0.03]) + rows("change B", [0.04, 0.02]) + rows("", [-0.06, -0.01]))
    out = "\n".join(M.scoreboard(df))
    assert "BETTER: change A" in out and "WORSE: change B" in out and "LAST CHANGE WORSE" in out, out
    old = C.ROOT
    with tempfile.TemporaryDirectory() as d:
        Path(d, "Ops").mkdir()
        Path(d, "Ops", "Changelog.md").write_text(
            "# x\n\n## 2026-01-01: due\n- **Judge by:** 2026-01-02 m\n\n## 2026-01-01: done\n- **Judge by:** 2026-01-02 m\n"
            "- **Verdict:** 2026-01-03 KEEP\n\n## 2026-01-01: later\n- **Judge by:** 2999-01-01 m\n",
            encoding="utf-8",
        )
        C.ROOT = Path(d)
        try:
            due = M.change_checks()
        finally:
            C.ROOT = old
    assert len(due) == 1 and "due" in due[0], due


@check
def ledger_check():
    from . import patrol as PT

    tr = pd.DataFrame({"ticker": ["AAA", "AAA"], "side": ["BUY", "SELL"], "shares": [3.0, 1.0], "value": [30.0, 12.0]})
    pos = pd.DataFrame({"ticker": ["AAA"], "shares": [2.0]})
    none = pd.DataFrame(columns=["date", "ticker", "kind", "value"])
    tr["date"] = ["2026-01-02", "2026-01-05"]
    assert PT.ledger_gaps(tr, pos, 982.0, 1000.0, none) == [], "clean books must pass"
    dup = pd.concat([tr, tr.iloc[[0]]], ignore_index=True)  # the same fill booked twice
    g = PT.ledger_gaps(dup, pos, 982.0, 1000.0, none)
    assert len(g) == 2 and g[0].startswith("AAA") and g[1].startswith("cash"), g


@check
def splits_and_dividends():
    """They change the books without a trade: the ledger must still replay, and a split is neither a profit nor a loss."""
    from . import patrol as PT
    from . import portfolio as P

    days = pd.to_datetime(["2026-01-02", "2026-01-05", "2026-01-06"])
    px = pd.DataFrame({"Stock Splits": [0, 4.0, 0], "Dividends": [0.5, 0, 0.1]}, index=days)
    row = {"ticker": "AAA", "shares": 10.0, "entry_price": 100.0, "stop": 80.0, "highest_close": 100.0}
    pos, st, acts = pd.DataFrame([{**row, "last_close": 100.0, "last_date": "2026-01-02"}]), {"cash": 0.0}, []
    assert P._actions(pos, st, 0, px, acts) == 4.0
    assert (pos.shares[0], pos.stop[0], pos.last_close[0], st["cash"]) == (40.0, 20.0, 25.0, 4.0), (pos, st)
    P._actions(pos, st, 0, px, acts)
    assert len(acts) == 2 and st["cash"] == 4.0, "a second run must not pay twice"
    a = pd.DataFrame(acts)
    buy = {"date": "2026-01-02", "ticker": "AAA", "side": "BUY", "shares": 10.0, "price": 100.0, "value": 1000.0}
    assert PT.ledger_gaps(pd.DataFrame([buy]), pos, 4.0, 1000.0, a) == [], "a dividend or split isn't a gap"
    old = C.DATA
    with tempfile.TemporaryDirectory() as d:
        sell = {**buy, "date": "2026-01-07", "side": "SELL", "shares": 40.0, "price": 26.0, "value": 1040.0}
        pd.DataFrame([buy, sell]).assign(reason="x").to_csv(Path(d, "trades.csv"), index=False)
        a.to_csv(Path(d, "corporate_actions.csv"), index=False)
        C.DATA = Path(d)
        try:
            ts = V.closed_trades()
        finally:
            C.DATA = old
    assert [(t["shares"], t["entry"], t["pnl"], t["ret"]) for t in ts] == [(40.0, 25.0, 40.0, 0.04)], ts


@check
def settings():
    """A mistake in town.toml gives one plain sentence, and a running town keeps the money it started with."""
    good = 'name = "Zoé\'s"\nstarting_capital = 25000\ndegen_capital = 500\ntimezone = "{}"\n'
    bad = (
        good.format("Europe/Londn"),
        good.format("../x"),
        good.format("").replace("25000", "25,000"),
        good.format("").replace("25000", '"lots"'),
        good.format("").replace("25000", "0"),
        good.format("").replace("degen_capital", "x"),
        "",
    )
    old = C.DATA
    with tempfile.TemporaryDirectory() as d:
        f = Path(d, "town.toml")
        for text in (*bad, None):
            f.unlink(missing_ok=True) if text is None else f.write_text(text, encoding="utf-8")
            try:
                C._settings(f)
            except SystemExit as e:
                assert "town.toml" in str(e), e
            else:
                raise AssertionError(f"accepted: {text}")
        f.write_text(good.format("Europe/London"), encoding="utf-8-sig")
        assert C._settings(f)[1].key == "Europe/London"
        C.DATA = Path(d)
        try:
            Path(d, "cash.json").write_text('{"starting_capital": 25000}')
            assert C._booked("cash.json", "starting_capital", 9) == 25000 and C._booked("none.json", "x", 9) == 9
        finally:
            C.DATA = old


@check
def links():
    from . import scanner as S

    rss = "<rss><channel><item><title>T</title><link>{}</link></item></channel></rss>"
    got = [S._rss_items(rss.format(u), "x")[0]["link"] for u in ("https://a.b/c", "javascript:alert(1)")]
    assert got == ["https://a.b/c", ""], got


@check
def pass_cooloff():
    from . import reports as RP

    wl = pd.DataFrame(
        {
            "ticker": ["A", "B", "C", "D"],
            "verdict": ["VETO: x", "PASS: x", "PASS: y", "HELD"],
            "updated": ["2026-01-01", "2026-03-14", "2026-03-01", "2026-03-14"],
        }
    )
    assert RP._standing_no(wl, "2026-03-15") == {"A", "B"}, "fresh PASS and any VETO skip; old PASS and HELD don't"


@check
def pitch_request_needs_a_close():
    from . import reports as RP

    ask = {"date": "2099-01-01", "pitch_requested": True}
    assert RP._pitch_open(ask, "2099-01-01"), "a close on the request day opens the meeting"
    assert not RP._pitch_open(ask, "2098-12-31"), "market holiday: no new close, no meeting"
    assert not RP._pitch_open(ask, None) and not RP._pitch_open({**ask, "pitch_requested": False}, "2099-01-01")


@check
def second_run_keeps_the_meeting_number():
    from . import reports as RP

    old = C.DATA
    with tempfile.TemporaryDirectory() as tmp:
        C.DATA = Path(tmp)
        try:
            assert RP._meeting_number("2026-01-08") == 1, "no log yet"
            (C.DATA / "decisions.md").write_text(
                "\n## 2026-01-08: Meeting #1 (quiet)\nx\n\n## 2026-01-09: Meeting #2\nx\n"
            )
            assert RP._meeting_number("2026-01-08") == 1 and RP._meeting_number("2026-01-09") == 2
            assert RP._meeting_number("2026-01-12") == 3, "a new session gets the next number"
        finally:
            C.DATA = old


@check
def eps_jump_flag():
    from . import signals as S

    h = pd.DataFrame({"date": ["2026-03-09"], "ticker": ["AAA"], "eps_fwd": [3.2]})
    assert S.eps_jump(h, "AAA", 1.6, 40, "2026-03-10"), "a halving with no earnings report must flag"
    assert S.eps_jump(h, "AAA", 1.6, 0, "2026-03-10") is None, "a print since the last reading explains the jump"
    assert S.eps_jump(h, "AAA", 3.4, 40, "2026-03-10") is None, "a 6% drift is not a glitch"
    assert S.eps_jump(h, "BBB", 1.0, 40, "2026-03-10") is None, "no history, no flag"
    h = pd.DataFrame(
        {
            "date": ["2026-03-07", "2026-03-08", "2026-03-09", "2026-03-10"],
            "ticker": "AAA",
            "eps_fwd": [3.2, 3.2, 3.2, 1.6],
        }
    )
    assert S.eps_jump(h, "AAA", 1.6, 40, "2026-03-11"), "a glitch stored last night must still flag tonight"
    assert S.eps_jump(h, "AAA", 3.2, 40, "2026-03-11") is None, "back to normal is not a jump"
    assert S.eps_jump(h, "AAA", 1.6, 1, "2026-03-11") is None, "readings from before a print are no baseline"


@check
def sizing_risk_arg():
    eq, cash, px, stop = 100_000.0, 100_000.0, 50.0, 40.0
    assert R.position_size(eq, cash, px, stop, None) == R.position_size(eq, cash, px, stop), (
        "risk=None must mean config"
    )
    assert R.position_size(eq, cash, px, stop, 0.01) == 100 and R.position_size(eq, cash, px, stop, 0.02) == 200


@check
def health_check_receipt():
    from .brief import check_alert

    with tempfile.TemporaryDirectory() as d:
        logs, f = Path(d), Path(d, "2026-01-19-check.log")
        assert "MISSING" in check_alert(logs)
        f.write_text("== health check ==\nCHECK OK\n")
        t = f.stat().st_mtime
        assert check_alert(logs, t + 25 * 3600) == "", "a day-old OK receipt is normal"
        assert "STALE" in check_alert(logs, t + 48 * 3600), "a skipped day must be flagged"
        f.write_text("CHECK OK\n== health check ==\nCHECK FAILED (see above)\n")
        assert "FAILED" in check_alert(logs)
        f.write_text("CHECK OK\n== health check ==\nPython 3\n")
        assert "cut short" in check_alert(logs)


@check
def token_split_by_resident():
    """Each resident's tokens land under its own agentType, and the split adds up to the run's total."""
    import json
    import os
    import tempfile
    from pathlib import Path

    from . import tokens as T

    old = T.LOGS, T.F_TOKENS
    with tempfile.TemporaryDirectory() as d:
        home = Path(d) / T.folder_name(C.ROOT)
        subs = home / "s1" / "subagents"
        subs.mkdir(parents=True)

        def log(path, mid, out, cwd=str(C.ROOT)):
            path.write_text(
                json.dumps({"type": "user", "cwd": cwd, "message": {"content": "evening-routine"}})
                + "\n"
                + json.dumps({"type": "assistant", "message": {"id": mid, "usage": {"output_tokens": out}}})
                + "\n"
            )
            os.utime(path, (0, 0))  # finished long ago, so it is counted

        log(home / "s1.jsonl", "a", 100)
        other = Path(d) / (home.name + "-other")  # another project whose folder name starts the same
        other.mkdir()
        log(other / "s2.jsonl", "z", 999, cwd=str(C.ROOT) + "-other")
        log(subs / "agent-1.jsonl", "b", 10)
        log(subs / "agent-2.jsonl", "c", 20)
        (subs / "agent-1.meta.json").write_text('{"agentType": "devils-advocate"}')  # agent-2 has no meta file
        try:
            T.LOGS, T.F_TOKENS = Path(d), Path(d) / "tokens.csv"
            t = T.measure()
            r = t.iloc[0]
        finally:
            T.LOGS, T.F_TOKENS = old
    assert list(t.session) == ["s1"], "another project's runs were counted"
    assert r.residents == "main=500;devils-advocate=50;unknown=100", r.residents
    assert r.weighted == 650, r.weighted


@check
def lab_live_parity():
    """The lab, fed live's own stock fills since the first NAV day, must match live every day: NAV and stock value
    within 0.5% of NAV, SPY sleeve within 1 share. Skipped until there are 2 days and the stock list's prices."""
    import pandas as pd

    from . import lab

    nav = C.DATA / "nav.csv"
    if not nav.exists() or len(pd.read_csv(nav)) < 2 or not lab.ready():
        return
    r = lab.parity()
    t = r["table"]
    assert len(t) >= 2, f"parity table has {len(t)} row(s): nothing replayed, the check would pass by construction"
    b = r["first_bad"]
    if b is not None:
        x = t.loc[b]
        raise AssertionError(
            f"lab/live diverged {b:%Y-%m-%d}: NAV lab {x.lab:,.2f} vs live {x.live:,.2f} ({x.gap:+.3%}), stock value "
            f"gap {x.stock_gap:+.3%} of NAV, SPY shares lab {x.lab_spy:.2f} vs live {x.live_spy:g} "
            f"(limits {lab.PARITY_TOL:.1%}, {lab.PARITY_SPY_SH:g} share)"
        )


@check
def calls_and_missing_data():
    from . import degen_live as L
    from . import research as X
    from . import scorecard as SC

    assert SC._bullish("cio", "PASS") is False and SC._bullish("quant-analyst", "PASS") is True
    ok, why = X.data_check({c: pd.DataFrame() for c in L.COINS}, {})
    assert not ok and "data missing" in why, why


@check
def missing_cash_is_not_reset():
    """A new town gets its cash file; a town with trades whose cash file vanished stops instead of starting over."""
    from . import start

    old = C.DATA
    with tempfile.TemporaryDirectory() as d:
        C.DATA = Path(d)
        try:
            start.books()
            (C.DATA / "cash.json").unlink()
            assert start.books() == ["cash.json"], "an empty town must get its cash file back"
            (C.DATA / "cash.json").unlink()
            with open(C.DATA / "trades.csv", "a") as fh:
                fh.write("2026-01-08,AAA,BUY,1,10,10,10,90,x\n")
            try:
                start.books()
            except SystemExit:
                pass
            assert not (C.DATA / "cash.json").exists(), "cash was reset although trades exist"
        finally:
            C.DATA = old


@check
def web_refuses_other_sites():
    """The Degen page answers only its own address: a foreign Host or Origin gets a 403, for reads and for picks."""
    import http.client
    import threading
    from http.server import ThreadingHTTPServer

    from . import degen_web as W

    srv = ThreadingHTTPServer(("127.0.0.1", 0), W.H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ours = f"127.0.0.1:{srv.server_port}"

    def status(method, host, origin=None):
        c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
        c.request(method, "/nothing-here", headers={"Host": host} | ({"Origin": origin} if origin else {}))
        code = c.getresponse().status
        c.close()
        return code

    try:
        for m in ("GET", "POST"):
            assert status(m, ours) == status(m, ours, f"http://{ours}") == 404, "its own page must get through"
            assert status(m, "evil.example") == 403, f"{m}: a foreign Host got through"
            assert status(m, ours, "http://evil.example") == 403, f"{m}: a foreign Origin got through"
    finally:
        srv.shutdown()
        srv.server_close()


@check
def town_lines():
    """Everything the town says can be drawn (letters, 3 rows of 22), is said by the right people, and fits its number."""
    import json
    import random

    from . import chatter as T
    from . import degen_persona as DP
    from . import portfolio as P

    def fits(t):
        rows = T._rows(t)
        assert T.SAYABLE.fullmatch(t) and rows and len(rows) <= 3 and max(map(len, rows)) <= 22, f"can't show: {t!r}"

    def town(builds=30):
        said = set()
        for i in range(builds):  # each build picks its phrasings at random
            random.seed(i)
            cs = T.generate()
            for c in cs:
                pair, who = {c["a"], c["b"]}, {w for w, _ in c["lines"]}
                assert len(pair) == 2 and (pair <= T.TRACK_A or pair <= T.TRACK_B) and who == pair, c
                assert c["place"] in {"square", "alley"} | {f"home:{x}" for x in pair}, c
                for _, t in c["lines"]:
                    fits(t)
                    said.add(t)
            a = [c for c in cs if c["a"] in T.TRACK_A]
            assert len(a) >= 22 and len(cs) - len(a) >= 15, f"{len(a)} + {len(cs) - len(a)} conversations"
            assert len({str(c["lines"]) for c in cs}) == len(cs), "a conversation is in there twice"
            alley = [c for c in cs if c["place"] == "alley"]
            assert len(alley) <= 3 and all(c["a"] in T.TRACK_B for c in alley), alley
        return " | ".join(said)

    for c in T.EVERGREEN:
        assert 2 <= len(c["lines"]) <= 4 and not any(ch.isdigit() for _, t in c["lines"] for ch in t), c
    for pool in (*DP.LINES.values(), *DP.AGE_LINES.values()):
        assert len(set(pool)) == len(pool), pool
        for t in pool:
            fits(t)

    names = ("F_POS", "F_PENDING", "F_WATCH", "F_CASH")
    old = C.DATA, C.SLEEVE_TREND_GATE, T._trend, {k: getattr(P, k) for k in names}
    seed = random.getstate()
    try:
        town()  # the real books
        with tempfile.TemporaryDirectory() as d:
            C.DATA = Path(d)

            def books(k, *rows):
                pd.DataFrame(rows, columns=P.COLS[old[3][k]]).to_csv(getattr(P, k), index=False)

            for k in names:
                setattr(P, k, C.DATA / old[3][k].name)
            for k in names[:3]:
                books(k)
            P.F_CASH.write_text('{"cash": 10000.0}')
            T._trend = lambda t: None  # a new fund: no prices, no scanner, no patrol, no Degen
            said = town()
            assert "NEXT OPEN" not in said and "NO ORDERS QUEUED" in said, "talks about filling orders that don't exist"

            # A bad day: everything below its 200-day, a patrol warning, past earnings, headlines that don't fit
            T._trend = lambda t: {"gap": -3.0, "vs200": -4.0, "vol": 81.0}
            books("F_POS", {"ticker": "AAA"})
            books("F_PENDING", {"ticker": "BBB", "side": "BUY"})
            books("F_WATCH", {"ticker": "CCC", "verdict": "VETO: x"}, {"ticker": "DDD", "verdict": "WATCH"})
            (C.DATA / "patrol.json").write_text('{"summary": {"ok": 9, "warn": 1, "alert": 0}}')
            for x in ("degen", "scanner"):
                (C.DATA / x).mkdir()
            coins = {f"COIN{i}-USD": {} for i in range(6)}
            (C.DATA / "degen" / "state.json").write_text(json.dumps({"status": "ALIVE", "positions": coins}))
            wire = {
                "headlines": [
                    {"ticker": "AAA", "title": x} for x in ("Fits\u2019 fine", "Too long " * 12, "Odd \u20ac sign")
                ],
                "earnings_soon": {"AAA": "2000-01-01"},
                "recent_filings": [{"ticker": "AAA", "form": "4", "date": "2026-01-02"}],
                "macro": {"^VIX": {"last": 31.0}, "^TNX": {"last": 4.0}},
            }
            (C.DATA / "scanner" / "latest.json").write_text(json.dumps(wire))
            for C.SLEEVE_TREND_GATE in (True, False):
                said = town()
                for lie in (
                    "RALLIES",
                    "SAYS YES",
                    "TRENDING UP",
                    "GOOD. KEEP",
                    "2000-01",
                    "TOO LONG",
                    "ODD",
                    "LOW FEAR",
                ):
                    assert lie not in said, f"false line: {lie}"
                assert ("SLEEVE STAYS OFF" in said) == C.SLEEVE_TREND_GATE, "sleeve line contradicts the config"
                for fact in ("3.0% BELOW", "LONG 6 COINS", "FITS' FINE", "1 ORDER QUEUED", "WARNING", "HIGH FEAR"):
                    assert fact in said, f"missing: {fact}"
    finally:
        C.DATA, C.SLEEVE_TREND_GATE, T._trend, paths = old
        for k, v in paths.items():
            setattr(P, k, v)
        random.setstate(seed)


def main() -> int:
    for fn in CHECKS:
        try:
            fn()
        except Exception as e:
            print(f"SELFTEST FAILED in {fn.__name__}: {type(e).__name__}: {e}")
            return 1
    print(f"SELFTEST OK ({len(CHECKS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
