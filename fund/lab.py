"""Strategy lab: run several strategy families under the fund's rules, record
entry features for every trade, and post-mortem every losing trade.

All strategies share: long only, <=8 holdings, <=20% per name, >=10% cash,
risk sizing from config, a stop on every position (checked on closes, sell next open),
next-open fills +/- slippage, a weekly cap on new names, optional SPY
sleeve for idle cash. They differ in WHAT they buy (entry rule + ranking) and
stop width.

Discipline: analysis and tuning use IN-SAMPLE data (2016-2021) only.
Out-of-sample (2022+) is touched once per research round.

CLI:
  python -m fund.lab run [--start --end]       baseline of all 5 + post-mortem tables
"""

from __future__ import annotations

import copy
import sys

import numpy as np
import pandas as pd

from . import config as C
from . import data as D
from . import rules as R
from .backtest import load_panels

IS = ("2016-01-01", "2021-12-31")
OOS = ("2022-01-01", None)

# ---------------------------------------------------------------- extra panels
_X = None


def panels():
    """Base panels + extra features used by strategies and the post-mortem."""
    global _X
    if _X is not None:
        return _X
    P = load_panels()
    c = P.close
    r = c.pct_change(fill_method=None)
    delta = c.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    dn = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    logc = np.log(c)
    # trend quality: R^2 of log price vs time over 126 days (rolling corr^2 with a time index)
    t = pd.Series(np.arange(len(c)), index=c.index, dtype=float)
    r2 = logc.rolling(126, min_periods=120).corr(t) ** 2
    u = D.sp500_universe().set_index("symbol")
    _X = dict(
        P=P,
        ret=r,
        vol=r.rolling(252, min_periods=200).std() * np.sqrt(252),
        mom6=c / c.shift(126) - 1,
        ret5=c / c.shift(5) - 1,
        rsi=100 - 100 / (1 + up / dn),
        hi252=c.rolling(252, min_periods=200).max(),
        r2=r2,
        ext50=c / P.sma50 - 1,
        atrp=P.atr / c,
        sector=u["sector"].reindex(c.columns),
        spy_c=P.spy["Close"],
        spy_ok=P.spy["Close"] > P.spy["Close"].rolling(200).mean(),
        spy_ok50=P.spy["Close"].rolling(50).mean() > P.spy["Close"].rolling(200).mean(),
    )
    return _X


# ---------------------------------------------------------------- strategies
def _uptrend(X, d):
    P = X["P"]
    return (P.close.loc[d] > P.sma200.loc[d]) & (P.sma50.loc[d] > P.sma200.loc[d]) & P.eligible.loc[d]


def ent_momentum(X, d):
    ok = _uptrend(X, d)
    return X["P"].mom.loc[d][ok].dropna().sort_values(ascending=False)


def ent_breakout(X, d):
    P = X["P"]
    near = P.close.loc[d] >= 0.98 * X["hi252"].loc[d]
    ok = _uptrend(X, d) & near
    return X["mom6"].loc[d][ok].dropna().sort_values(ascending=False)


def ent_pullback(X, d):
    P = X["P"]
    mom = P.mom.loc[d]
    strong = mom >= mom[P.eligible.loc[d]].quantile(0.8)
    dip = (X["ret5"].loc[d] <= -0.04) | (X["ext50"].loc[d].abs() <= 0.02)
    ok = _uptrend(X, d) & strong & dip
    return mom[ok].dropna().sort_values(ascending=False)


def ent_lowvol(X, d):
    P = X["P"]
    mom = P.mom.loc[d]
    ok = _uptrend(X, d) & (mom > mom[P.eligible.loc[d]].median())
    return (-X["vol"].loc[d][ok]).dropna().sort_values(ascending=False)  # lowest vol first


def ent_trendquality(X, d):
    ok = _uptrend(X, d) & (X["P"].mom.loc[d] > 0)
    score = X["P"].mom.loc[d] * X["r2"].loc[d]
    return score[ok].dropna().sort_values(ascending=False)


BASE = dict(
    atr_mult=4,
    stop_pct=0.20,
    spy_sleeve=True,
    trend_exit=False,
    max_hold=None,
    regime=False,
    max_ext50=None,
    min_ext50=None,
    max_atrp=None,
    sector_cap=None,
    min_rsi=None,
    max_rsi=None,
    reentry_cooldown=0,
    max_mom12=None,
    max_vol=None,
    vol_power=None,  # k: rank candidates by 12-1 momentum / 1-year volatility ** k instead of raw momentum
    reentry_first=0,  # reentry_first=N: a name stopped out within N days goes to the front once its entry signal re-fires
    mom_exit=None,  # mom_exit=N: sell when a holding's own N-day return turns negative
    sleeve_gate="close200"
    if C.SLEEVE_TREND_GATE
    else "always",  # follows live config, so lab and live can't drift apart; "sma50" = 50-day average above the 200-day
    sleeve_band=None,  # e.g. 0.02: close200 gate turns OFF only when SPY closes >2% under its 200d
    sleeve_file=None,  # CSV (date,on) from an outside model
    sleeve_vol_target=None,  # e.g. 0.15: scale the sleeve by min(1, target / 20d realized SPY vol)
    earn_blackout=None,  # N: skip a NEW buy if the company reports within trading days [d, d+N] (EARN_FILE)
    risk=None,  # risk per trade; None = config.RISK_PER_TRADE
    max_new=None,  # new names per week; None = config.MAX_NEW_PER_WEEK
    daily_sleeve=False,  # True = live's sleeve(): rebalanced every day, and a planned buy is always funded
    dated=None,  # {"YYYY-MM-DD": {risk/max_new/sleeve_gate overrides}} for decisions on/after that US close
    blend=None,
)  # list of strategy names: slot-split blend of their entry signals

STRATEGIES = {
    "S1 Momentum": dict(BASE, entry=ent_momentum, reentry_first=14),  # the live core
    "S2 Breakout": dict(BASE, entry=ent_breakout, atr_mult=3, stop_pct=0.15),
    "S3 Pullback": dict(BASE, entry=ent_pullback, atr_mult=3, stop_pct=0.15),
    "S4 Low-vol": dict(BASE, entry=ent_lowvol, atr_mult=3, stop_pct=0.12),
    "S5 Trend quality": dict(BASE, entry=ent_trendquality, sector_cap=2),
}


def _band_gate(close: pd.Series, band: float) -> pd.Series:
    """Hysteresis: ON when SPY closes above its 200d, OFF only when it closes more than `band` under it."""
    sma, on, out = close.rolling(200).mean(), False, []
    for c, s in zip(close.values, sma.values):
        if c > s:
            on = True
        elif c < s * (1 - band):
            on = False
        out.append(on)
    return pd.Series(out, index=close.index)


def _blend(X, d, pos: dict, names: list) -> pd.Series:
    """Slot split: merge the signals' ranked lists so each fills about an equal share of the stock slots.
    Soft quota: the signal with the most free share goes next; one with no candidates leaves its share to the others.
    Returns ticker -> signal name, best first."""
    free = {n: C.MAX_HOLDINGS / len(names) - sum(p["feat"].get("src") == n for p in pos.values()) for n in names}
    lists = {n: [t for t in STRATEGIES[n]["entry"](X, d).index if t not in pos] for n in names}
    ptr, order = dict.fromkeys(names, 0), {}
    while live := [n for n in names if ptr[n] < len(lists[n])]:
        n = max(live, key=free.get)  # ties go to the signal listed first
        t = lists[n][ptr[n]]
        ptr[n] += 1
        if t not in order:
            order[t] = n
            free[n] -= 1
    return pd.Series(order, dtype=object)


# ---------------------------------------------------------------- engine
EARN_FILE = C.DATA / "sec_history" / "earnings_dates.csv"  # ticker,date,source from SEC 8-K item 2.02 filings


def _earn_block(days: pd.DatetimeIndex, cols, n: int) -> pd.DataFrame:
    """True where a company reports within trading days [d, d+n]: d's close decides, the fill is d+1's open.
    Uses actual dates (firms pre-announce them ~2-4 weeks ahead, so a small look-ahead for n << 15)."""
    e = pd.read_csv(EARN_FILE, parse_dates=["date"])
    e = e[e.ticker.isin(cols)]
    ann = np.zeros((len(days) + 1, len(cols)))
    ann[days.searchsorted(e.date), pd.Index(cols).get_indexer(e.ticker)] = 1  # weekend/holiday -> next session
    ann = pd.DataFrame(ann[:-1], index=days, columns=cols)
    return ann.iloc[::-1].rolling(n + 1, min_periods=1).max().iloc[::-1] > 0


def run(
    strat: dict, start=IS[0], end=IS[1], slippage_bps=C.SLIPPAGE_BPS, capital=C.STARTING_CAPITAL, init=None, forced=None
):
    """init: {"cash", "spy" (sleeve shares), "pos" {ticker: shares}} = the book at the close of `start`.
    forced: DataFrame date,ticker,side,shares,price of stock fills to book at those prices (live's own trades);
    when given, the lab's own entries and stops are off and only the sleeve is the lab's (parity replay)."""
    X = panels()
    P = X["P"]
    idx = P.close.index
    idx = idx[(idx >= pd.Timestamp(start)) & ((idx <= pd.Timestamp(end)) if end else True)]
    slip = slippage_bps / 1e4
    am, sp = strat["atr_mult"], strat["stop_pct"]
    init_stop = lambda e, a: min(e - am * a, e * (1 - sp))
    trail = lambda old, hc, a: max(old, min(hc - am * a, hc * (1 - sp)))
    wk = pd.Series(idx.isocalendar().week.values * 10000 + idx.isocalendar().year.values, index=idx)
    week_end = wk != wk.shift(-1)
    spy_o, spy_c, spy_ok = P.spy["Open"], P.spy["Close"], X["spy_ok"]
    sleeve_on = (
        X["spy_ok50"]
        if strat["sleeve_gate"] == "sma50"
        else _band_gate(spy_c, strat["sleeve_band"])
        if strat.get("sleeve_band")
        else spy_ok
    )
    if strat["sleeve_gate"] == "always":
        sleeve_on = pd.Series(True, index=spy_c.index)
    if strat.get("sleeve_file"):
        sleeve_on = pd.read_csv(strat["sleeve_file"], index_col=0, parse_dates=True)["on"].astype(bool)
    dated = sorted((pd.Timestamp(k), o) for k, o in (strat.get("dated") or {}).items())
    for k, o in dated:
        if "sleeve_gate" in o:
            assert o["sleeve_gate"] in ("always", "close200"), o
            sleeve_on = sleeve_on.copy()
            sleeve_on.loc[k:] = True if o["sleeve_gate"] == "always" else spy_ok.loc[k:]
    daily = strat.get("daily_sleeve")
    blend = strat.get("blend")
    svt = strat.get("sleeve_vol_target")
    spy_vol20 = spy_c.pct_change().rolling(20).std() * np.sqrt(252) if svt else None  # closes up to day d only

    mx = strat.get("mom_exit")
    momx = (P.close / P.close.shift(int(mx)) - 1) if mx else None
    eb = strat.get("earn_blackout")
    eblock, eblocked = (_earn_block(P.close.index, P.close.columns, int(eb)), []) if eb else (None, None)
    cash, spy_sh, cost = capital, 0.0, 0.0
    pos, orders, trades, nav, spys = {}, [], [], [], []
    last_exit: dict[str, pd.Timestamp] = {}
    last_stop: dict[str, pd.Timestamp] = {}
    if init:
        cash, spy_sh = float(init["cash"]), float(init["spy"])
        pos = {
            t: dict(sh=float(sh), entry=np.nan, stop=0.0, hc=np.nan, ed=idx[0], feat={})
            for t, sh in init["pos"].items()
        }
    if forced is not None:
        forced = forced[forced.date.isin(idx[1:])]
    for i, d in enumerate(idx):
        eq_prev = nav[-1][1] if nav else capital
        rk, mn = strat.get("risk"), strat.get("max_new")
        for k, o in dated:
            if d >= k:
                rk, mn = o.get("risk", rk), o.get("max_new", mn)
        if forced is not None:  # live's own fills at live's prices (sells first, as fill-pending does)
            for f in forced[forced.date == d].sort_values("side", ascending=False).itertuples():
                if f.side == "SELL":
                    cash += f.shares * f.price
                    left = pos[f.ticker]["sh"] - f.shares
                    if left > 1e-9:
                        pos[f.ticker]["sh"] = left
                    else:
                        pos.pop(f.ticker)
                else:
                    cash -= f.shares * f.price
                    if f.ticker in pos:
                        pos[f.ticker]["sh"] += f.shares
                    else:
                        pos[f.ticker] = dict(sh=float(f.shares), entry=f.price, stop=0.0, hc=np.nan, ed=d, feat={})
                cost += f.shares * f.price * slip
        still = []
        for o in sorted(orders, key=lambda x: x["side"] != "SELL"):
            t = o["t"]
            if t == "__SPY__":
                op = spy_o.at[d]
                if o["side"] == "SELL":
                    sh = min(o["sh"], spy_sh)
                    cash += sh * op * (1 - slip)
                    spy_sh -= sh
                else:
                    sh = max(0.0, min(o["sh"], (cash - C.MIN_CASH_PCT * eq_prev) / (op * (1 + slip))))
                    cash -= sh * op * (1 + slip)
                    spy_sh += sh
                cost += sh * op * slip
                continue
            op = P.open.at[d, t]
            if np.isnan(op):
                still.append(o)
                continue
            if o["side"] == "SELL":
                if t not in pos:
                    continue
                p = pos.pop(t)
                px = op * (1 - slip)
                cash += p["sh"] * px
                cost += p["sh"] * op * slip
                trades.append(
                    dict(
                        p["feat"],
                        ticker=t,
                        entry_date=p["ed"],
                        exit_date=d,
                        entry=p["entry"],
                        exit=px,
                        shares=p["sh"],
                        stop_at_exit=p["stop"],
                        reason=o["why"],
                        ret=px / p["entry"] - 1,
                        pnl=p["sh"] * (px - p["entry"]),
                        days=(d - p["ed"]).days,
                    )
                )
                last_exit[t] = d
                if o["why"] == "stop":
                    last_stop[t] = d
            else:
                px = op * (1 + slip)
                if px <= o["stop"] or t in pos:
                    continue
                sh = int(min(o["sh"], (cash - C.MIN_CASH_PCT * eq_prev) // px, (C.MAX_POSITION_PCT * eq_prev) // px))
                if sh <= 0:
                    continue
                cash -= sh * px
                cost += sh * op * slip
                pos[t] = dict(sh=sh, entry=px, stop=o["stop"], hc=P.close.at[d, t], ed=d, feat=o["feat"])
        orders = still

        def cpx(t):
            v = P.close.at[d, t]
            return v if not np.isnan(v) else P.close[t].loc[:d].dropna().iloc[-1]

        pv = sum(p["sh"] * cpx(t) for t, p in pos.items())
        spy_val = spy_sh * spy_c.at[d]
        eq = cash + pv + spy_val
        nav.append((d, eq, cash, len(pos)))
        spys.append(spy_sh)
        if i == len(idx) - 1:
            break

        selling = set()
        for t, p in pos.items():
            c = P.close.at[d, t]
            if np.isnan(c) or forced is not None:
                continue
            if c <= p["stop"]:
                orders.append(dict(side="SELL", t=t, why="stop"))
                selling.add(t)
                continue
            if strat["max_hold"] and (d - p["ed"]).days >= strat["max_hold"]:
                orders.append(dict(side="SELL", t=t, why="time"))
                selling.add(t)
                continue
            if mx and momx.at[d, t] < 0:
                orders.append(dict(side="SELL", t=t, why="mom_exit"))
                selling.add(t)
                continue
            p["hc"] = max(p["hc"], c)
            a = P.atr.at[d, t]
            if not np.isnan(a):
                p["stop"] = trail(p["stop"], p["hc"], a)

        planned = 0.0
        if forced is not None:  # tomorrow's live fills are known tonight, like pending_orders.csv in live sleeve()
            for f in forced[forced.date == idx[i + 1]].itertuples():
                planned += (1 if f.side == "BUY" else -1) * f.shares * cpx(f.ticker)
        if not week_end[d] and not daily:
            continue
        for t, p in pos.items():
            if t in selling or not week_end[d] or forced is not None:
                continue
            c = P.close.at[d, t]
            if strat["trend_exit"] and not (c > P.sma200.at[d, t] and P.sma50.at[d, t] > P.sma200.at[d, t]):
                orders.append(dict(side="SELL", t=t, why="trend"))
                selling.add(t)
            elif p["sh"] * c / eq > C.TRIM_POSITION_PCT:
                pass  # rare with risk sizing and wide stops; ignored in the lab
        slots = min(C.MAX_NEW_PER_WEEK if mn is None else mn, C.MAX_HOLDINGS - (len(pos) - len(selling)))
        if forced is not None or not week_end[d]:
            slots = 0
        if slots > 0 and not (strat["regime"] and not spy_ok.get(d, False)):
            cands = _blend(X, d, pos, blend) if blend else strat["entry"](X, d).drop(labels=list(pos), errors="ignore")
            f_ext, f_atr, f_rsi_lo, f_rsi_hi = strat["max_ext50"], strat["max_atrp"], strat["min_rsi"], strat["max_rsi"]
            if f_ext is not None:
                cands = cands[X["ext50"].loc[d].reindex(cands.index) <= f_ext]
            if strat.get("min_ext50") is not None:  # skip names too far under their SMA50
                cands = cands[X["ext50"].loc[d].reindex(cands.index) >= strat["min_ext50"]]
            if f_atr is not None:
                cands = cands[X["atrp"].loc[d].reindex(cands.index) <= f_atr]
            if f_rsi_lo is not None:
                cands = cands[X["rsi"].loc[d].reindex(cands.index) >= f_rsi_lo]
            if f_rsi_hi is not None:
                cands = cands[X["rsi"].loc[d].reindex(cands.index) <= f_rsi_hi]
            if strat["max_mom12"] is not None:
                cands = cands[P.mom.loc[d].reindex(cands.index) <= strat["max_mom12"]]
            if strat["max_vol"] is not None:
                cands = cands[X["vol"].loc[d].reindex(cands.index) <= strat["max_vol"]]
            if strat["vol_power"]:
                cands = (
                    (P.mom.loc[d] / X["vol"].loc[d] ** strat["vol_power"])
                    .reindex(cands.index)
                    .dropna()
                    .sort_values(ascending=False)
                )
            if eb:
                eblocked += [(d, t) for t in cands.index[:slots] if eblock.at[d, t]]  # blocked names in the buy slots
                cands = cands[~eblock.loc[d].reindex(cands.index).fillna(False).astype(bool).values]
            if strat["reentry_cooldown"]:
                cd = pd.Timedelta(days=strat["reentry_cooldown"])
                cands = cands[[not (t in last_exit and d - last_exit[t] < cd) for t in cands.index]]
            if strat["reentry_first"]:
                rf = pd.Timedelta(days=strat["reentry_first"])
                back = [t for t in cands.index if t in last_stop and d - last_stop[t] <= rf]
                cands = cands.reindex(back + [t for t in cands.index if t not in back])
            held_sectors = X["sector"].reindex(list(pos)).value_counts().to_dict()
            avail = cash + spy_val
            picked = 0
            for t in cands.index:
                if picked >= slots:
                    break
                sec = X["sector"].get(t)
                if strat["sector_cap"] and held_sectors.get(sec, 0) >= strat["sector_cap"]:
                    continue
                est = P.close.at[d, t] * (1 + slip)
                stop = init_stop(est, P.atr.at[d, t])
                sh = R.position_size(eq, avail, est, stop, rk)
                if sh <= 0:
                    continue
                feat = dict(
                    decided=d,
                    sector=sec,
                    ext50=X["ext50"].at[d, t],
                    atrp=X["atrp"].at[d, t],
                    vol=X["vol"].at[d, t],
                    mom12=P.mom.at[d, t],
                    mom6=X["mom6"].at[d, t],
                    rsi=X["rsi"].at[d, t],
                    dist_hi=P.close.at[d, t] / X["hi252"].at[d, t] - 1,
                    r2=X["r2"].at[d, t],
                    spy_ok=bool(spy_ok.get(d, False)),
                    same_sector=held_sectors.get(sec, 0),
                    stop_dist=1 - stop / est,
                )
                if blend:
                    feat["src"] = cands[t]
                orders.append(dict(side="BUY", t=t, sh=sh, stop=stop, feat=feat))
                held_sectors[sec] = held_sectors.get(sec, 0) + 1
                avail -= sh * est
                planned += sh * est
                picked += 1
        if strat["spy_sleeve"]:
            gate = bool(sleeve_on.get(d, False))
            stock_after = pv - sum(pos[t]["sh"] * cpx(t) for t in selling if t in pos) + planned
            target = max(0.0, (1 - C.MIN_CASH_PCT) * eq - stock_after) if gate else 0.0
            if svt and target > 0 and spy_vol20.at[d] > 0:
                target *= min(1.0, svt / spy_vol20.at[d])
            delta = target - spy_val
            funds_buy = daily and planned > 0 and delta < 0  # live sleeve(): a queued buy is funded, band or not
            if abs(delta) > C.SLEEVE_BAND * eq or (target == 0 and spy_sh > 0) or funds_buy:
                orders.append(dict(side="BUY" if delta > 0 else "SELL", t="__SPY__", sh=abs(delta) / spy_c.at[d]))
    navdf = pd.DataFrame(nav, columns=["date", "nav", "cash", "n"]).set_index("date")
    out = dict(nav=navdf, trades=pd.DataFrame(trades), cost=cost, spy_sh=pd.Series(spys, index=navdf.index))
    if eb:
        out["earn_blocked"] = eblocked
    return out


# ---------------------------------------------------------------- lab/live parity
def ready() -> bool:
    """True once the stock list and its prices are cached: panels() needs them."""
    if not D.UNIVERSE_FILE.exists() or not D._path(C.BENCHMARK).exists():
        return False
    return sum(D._path(s).exists() for s in D.sp500_universe().symbol) >= 100


PARITY_TOL = 0.005  # NAV gap, and stock-value gap as a share of NAV
PARITY_SPY_SH = 1.0  # SPY sleeve shares: live buys whole shares, the lab fractional ones


def parity(baseline: str | None = None, strat: dict | None = None) -> dict:
    """Replay live's own stock fills (data/trades.csv) through the lab from the live book at `baseline`'s close (default: the
    first day in nav.csv; needs a later day to compare), the lab
    running the SPY sleeve daily like live (rules from fund.shadow). NAV alone hides a wrong sleeve or share count
    until prices move, so the SPY shares and the stock value (NAV - cash - SPY) are compared too. Returns the gaps per day
    and the first day any of them broke its limit. shortcut: share counts ignore splits after the baseline; add them if a holding splits."""
    from . import shadow

    tr = pd.read_csv(C.DATA / "trades.csv", parse_dates=["date"])
    live = pd.read_csv(C.DATA / "nav.csv", parse_dates=["date"]).set_index("date")
    b = pd.Timestamp(baseline) if baseline else live.index[0]
    signed = tr.shares.where(tr.side == "BUY", -tr.shares)
    q = signed.groupby(tr.ticker[tr.date <= b]).sum()
    q = q[q.abs() > 1e-9]
    init = dict(cash=live.cash.at[b], spy=float(q.get(C.SLEEVE, 0.0)), pos=q.drop(C.SLEEVE, errors="ignore").to_dict())
    forced = tr[(tr.date > b) & (tr.ticker != C.SLEEVE)][["date", "ticker", "side", "shares", "price"]]
    res = run(strat or shadow.strategy(), b, None, capital=float(live.nav.at[b]), init=init, forced=forced)
    sp = tr.ticker == C.SLEEVE
    live_spy = signed[sp].groupby(tr.date[sp]).sum().cumsum().reindex(live.index, method="ffill").fillna(0.0)
    df = pd.DataFrame(
        {"lab": res["nav"]["nav"], "live": live.nav, "lab_spy": res["spy_sh"], "live_spy": live_spy}
    ).dropna()
    df["gap"] = df.lab / df.live - 1
    px = live.spy_close.reindex(
        df.index
    )  # same SPY price both sides, so the stock gap is shares, not adjusted-vs-raw closes
    df["stock_gap"] = (
        (df.lab - res["nav"]["cash"].reindex(df.index) - df.lab_spy * px)
        - (df.live - live.cash.reindex(df.index) - df.live_spy * px)
    ) / df.live
    df["spy_gap"] = df.lab_spy - df.live_spy
    bad = df.index[
        (df.gap.abs() >= PARITY_TOL) | (df.stock_gap.abs() >= PARITY_TOL) | (df.spy_gap.abs() >= PARITY_SPY_SH)
    ]
    return dict(table=df, last=df.index[-1], gap=float(df.gap.iloc[-1]), first_bad=bad[0] if len(bad) else None)


# ---------------------------------------------------------------- post-mortem
CAUSES = ["gap/event", "market selloff", "whipsaw", "bought extended", "trend failure"]


def postmortem(trades: pd.DataFrame) -> pd.DataFrame:
    """Attach hold-period facts and a primary loss cause to every closed trade.

    Cause priority (first that applies):
      gap/event       a single-day drop of >= max(3x entry ATR%, 7%) during the hold (earnings/news proxy;
                      historical earnings dates are not available from yfinance)
      market selloff  SPY fell >= 5% over the hold
      whipsaw         stopped out, then the stock closed back above our ENTRY price within 30 trading days
      bought extended entry was > 12% above the 50-day average
      trend failure   none of the above: the stock just broke down
    """
    X = panels()
    P = X["P"]
    out = []
    for _, tr in trades.iterrows():
        t, ed, xd = tr.ticker, tr.entry_date, tr.exit_date
        seg = X["ret"][t].loc[ed:xd]
        worst = seg.min() if len(seg) else np.nan
        spy_hold = X["spy_c"].at[xd] / X["spy_c"].at[ed] - 1
        after = P.close[t].loc[xd:].iloc[1:31]
        recovered = bool(len(after) and after.max() > tr.entry)
        row = dict(
            tr,
            worst_day=worst,
            spy_hold=spy_hold,
            recovered_30d=recovered,
            excess=tr.ret - spy_hold,
            after_30d=(after.iloc[-1] / tr.exit - 1) if len(after) else np.nan,
        )
        if tr.ret > 0:
            row["cause"] = "win"
        elif worst <= -max(3 * tr.atrp, 0.07):
            row["cause"] = "gap/event"
        elif spy_hold <= -0.05:
            row["cause"] = "market selloff"
        elif tr.reason == "stop" and recovered:
            row["cause"] = "whipsaw"
        elif tr.ext50 > 0.12:
            row["cause"] = "bought extended"
        else:
            row["cause"] = "trend failure"
        out.append(row)
    return pd.DataFrame(out)


def summarize(res: dict) -> dict:
    nav, tr = res["nav"], res["trades"]
    s = R.perf_stats(nav["nav"])
    yrs = (nav.index[-1] - nav.index[0]).days / 365.25
    return dict(
        end_value=nav.nav.iloc[-1],
        cagr=s["cagr"],
        sharpe=s["sharpe"],
        max_dd=s["max_drawdown"],
        trades_yr=len(tr) / yrs if len(tr) else 0,
        win_rate=(tr.ret > 0).mean() if len(tr) else np.nan,
        avg_win=tr.ret[tr.ret > 0].mean() if len(tr) else np.nan,
        avg_loss=tr.ret[tr.ret <= 0].mean() if len(tr) else np.nan,
        realized_pnl=tr.pnl.sum() if len(tr) else 0,
        costs=res["cost"],
    )


def loss_table(pm: pd.DataFrame) -> pd.DataFrame:
    losers = pm[pm.cause != "win"]
    g = losers.groupby("cause").agg(n=("pnl", "size"), dollars=("pnl", "sum"), avg_ret=("ret", "mean"))
    g["share_of_losses"] = g.dollars / losers.pnl.sum()
    return g.reindex(CAUSES).fillna(0).sort_values("dollars")


FEATS = ["ext50", "atrp", "vol", "mom12", "mom6", "rsi", "dist_hi", "r2", "same_sector", "stop_dist"]


def win_vs_loss(pm: pd.DataFrame) -> pd.DataFrame:
    """Median entry features for winners vs losers (what differs at the moment we bought)."""
    w, l = pm[pm.ret > 0], pm[pm.ret <= 0]
    t = pd.DataFrame({"winners": w[FEATS].median(), "losers": l[FEATS].median()})
    t["spy_ok_share"] = None
    t.loc["spy_ok (share)"] = [w.spy_ok.mean(), l.spy_ok.mean(), None]
    return t.drop(columns="spy_ok_share")


def variant(name: str, **changes) -> dict:
    s = copy.copy(STRATEGIES[name])
    s.update(changes)
    return s


def main(argv):
    pd.set_option("display.width", 220)
    if not ready():
        sys.exit("The lab needs stock prices first: run python -m fund.data update, then universe-update.")
    start, end = IS
    rows = []
    for name, st in STRATEGIES.items():
        res = run(st, start, end)
        pm = postmortem(res["trades"])
        rows.append(dict(strategy=name, **summarize(res)))
        print(f"\n=== {name} ===")
        print(loss_table(pm).round(3).to_string())
        print(win_vs_loss(pm).round(3).to_string())
    print(pd.DataFrame(rows).round(3).to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
