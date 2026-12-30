"""Backtest of the core (mechanical) strategy vs SPY, after costs.

Strategy (a mechanical stand-in for the meeting; the agents' judgment can't be backtested):
  * Universe: current S&P 500 members, each eligible only after its 'date added'.
  * Weekly (last trading day of the week, after the close):
      - exit holdings whose trend broke (optional: --no-trend-exit)
      - rank uptrending names by 12-1 month momentum / 1y volatility
      - buy up to MAX_NEW_PER_WEEK new names, sized by the risk rule, position cap
        and cash floor in fund/config.py; whole shares only
      - optional regime filter: no new buys when SPY < its 200-day SMA
  * Daily: stop check on closes, trailing stop (wider of the ATR and percent stops in config), never lowered.
  * Every order fills at the NEXT open +/- 10 bps. $0 commission. Dividends via
    total-return-adjusted prices. Cash earns 0%.

Known biases (stated in every report):
  * Survivorship: names that left the S&P 500 (bankrupt, acquired, demoted) are absent.
  * No point-in-time fundamentals, so 'quality' is not tested, only price rules.

CLI:
  python -m fund.backtest [--start 2016-01-01] [--end YYYY-MM-DD] [--regime] [--no-trend-exit]
                          [--slippage-bps 10] [--name NAME]
  python -m fund.backtest --suite        the standard set of runs + report
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config as C
from . import data as D
from . import rules as R


# ---------------------------------------------------------------- panels
@dataclass
class Panels:
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    sma50: pd.DataFrame
    sma200: pd.DataFrame
    atr: pd.DataFrame
    score: pd.DataFrame
    eligible: pd.DataFrame
    spy: pd.DataFrame
    mom: pd.DataFrame = None


_PANELS: Panels | None = None


def load_panels() -> Panels:
    global _PANELS
    if _PANELS is not None:
        return _PANELS
    u = D.sp500_universe()
    frames = {}
    for s in u.symbol:
        df = D.load(s)
        if df is not None and len(df) > 300:
            frames[s] = D.adjusted(df)
    spy = D.adjusted(D.load(C.BENCHMARK))
    idx = spy.index
    get = lambda f: pd.DataFrame({s: d[f] for s, d in frames.items()}).reindex(idx)
    o, h, l, c = get("Open"), get("High"), get("Low"), get("Close")
    prev = c.shift(1)
    tr = np.maximum(h - l, np.maximum((h - prev).abs(), (l - prev).abs()))
    atr = tr.ewm(alpha=1 / C.ATR_LEN, adjust=False, min_periods=C.ATR_LEN).mean()
    ret = c.pct_change(fill_method=None)
    vol = ret.rolling(252, min_periods=200).std() * np.sqrt(252)
    mom = c.shift(21) / c.shift(252) - 1
    added = u.set_index("symbol")["date_added"].reindex(c.columns)
    elig = pd.DataFrame({s: idx >= (added[s] if pd.notna(added[s]) else idx[0]) for s in c.columns}, index=idx)
    _PANELS = Panels(
        o,
        h,
        l,
        c,
        c.rolling(50, min_periods=50).mean(),
        c.rolling(200, min_periods=200).mean(),
        atr,
        mom / vol,
        elig,
        spy,
        mom,
    )
    return _PANELS


# ---------------------------------------------------------------- engine
def run(
    start="2016-01-01",
    end=None,
    regime=False,
    trend_exit=True,
    slippage_bps=C.SLIPPAGE_BPS,
    capital=C.STARTING_CAPITAL,
    atr_mult=C.ATR_MULT,
    min_stop_pct=C.MIN_STOP_PCT,
    rebalance="W",
    score="riskadj",
    spy_sleeve=None,
    max_holdings=C.MAX_HOLDINGS,
    max_new=C.MAX_NEW_PER_WEEK,
) -> dict:
    """Defaults = the fund's rules (fund/config.py). Other values are research variants.
    rebalance: "W" weekly or "M" monthly meeting.  score: "riskadj" (12-1 mom / vol) or "mom" (12-1 mom).
    spy_sleeve: None | "always" | "trend": idle cash above the 10% floor sits in SPY
                ("trend": only while SPY > its 200-day SMA; that switch acts as the sleeve's stop)."""
    init_stop = lambda e, a: min(e - atr_mult * a, e * (1 - min_stop_pct))
    trail = lambda old, hc, a: max(old, min(hc - atr_mult * a, hc * (1 - min_stop_pct)))
    P = load_panels()
    idx = P.close.index
    idx = idx[(idx >= pd.Timestamp(start)) & ((idx <= pd.Timestamp(end)) if end else True)]
    slip = slippage_bps / 1e4
    spy_c = P.spy["Close"]
    spy_ok = spy_c > spy_c.rolling(200).mean()
    week = pd.Series(idx.isocalendar().week.values * 10000 + idx.isocalendar().year.values, index=idx)
    week_end = week != week.shift(-1)
    if rebalance == "M":
        mo = pd.Series(idx.to_period("M"), index=idx)
        week_end = mo != mo.shift(-1)
    score_panel = P.score if score == "riskadj" else P.mom
    spy_o, spy_close = P.spy["Open"], P.spy["Close"]
    spy_sh = 0.0

    cash = capital
    pos: dict[str, dict] = {}  # ticker -> shares, entry, stop, hc, entry_date
    orders: list[dict] = []  # to fill at next open
    trades, nav_rows = [], []
    cost_paid = 0.0

    for i, d in enumerate(idx):
        # 1) fill yesterday's orders at today's open (sells first)
        eq_prev = nav_rows[-1][1] if nav_rows else capital
        still = []
        for o in sorted(orders, key=lambda x: x["side"] != "SELL"):
            t = o["t"]
            if t == "__SPY__":
                op = spy_o.at[d]
                if o["side"] == "SELL":
                    sh = min(o["sh"], spy_sh)
                    px = op * (1 - slip)
                    cash += sh * px
                    spy_sh -= sh
                else:
                    px = op * (1 + slip)
                    sh = max(0.0, min(o["sh"], (cash - C.MIN_CASH_PCT * eq_prev) / px))
                    cash -= sh * px
                    spy_sh += sh
                cost_paid += sh * op * slip
                continue
            op = P.open.at[d, t]
            if np.isnan(op):
                still.append(o)
                continue
            if o["side"] == "SELL":
                if t not in pos:
                    continue
                p = pos[t]
                sh = min(o["sh"], p["sh"])
                px = op * (1 - slip)
                cash += sh * px
                cost_paid += sh * op * slip
                trades.append(
                    {
                        "date": d,
                        "ticker": t,
                        "side": "SELL",
                        "shares": sh,
                        "price": px,
                        "reason": o["why"],
                        "entry": p["entry"],
                        "entry_date": p["ed"],
                        "ret": px / p["entry"] - 1,
                        "days": (d - p["ed"]).days,
                    }
                )
                p["sh"] -= sh
                if p["sh"] <= 0:
                    del pos[t]
            else:
                px = op * (1 + slip)
                if px <= o["stop"] or t in pos:
                    continue
                sh = int(min(o["sh"], (cash - C.MIN_CASH_PCT * eq_prev) // px, (C.MAX_POSITION_PCT * eq_prev) // px))
                if sh <= 0:
                    continue
                cash -= sh * px
                cost_paid += sh * op * slip
                pos[t] = {"sh": sh, "entry": px, "stop": o["stop"], "hc": P.close.at[d, t], "ed": d}
                trades.append(
                    {
                        "date": d,
                        "ticker": t,
                        "side": "BUY",
                        "shares": sh,
                        "price": px,
                        "reason": "entry",
                        "entry": px,
                        "entry_date": d,
                        "ret": np.nan,
                        "days": 0,
                    }
                )
        orders = still

        # 2) mark at close
        def px_close(t):
            v = P.close.at[d, t]
            return v if not np.isnan(v) else P.close[t].loc[:d].dropna().iloc[-1]

        pv = sum(p["sh"] * px_close(t) for t, p in pos.items())
        spy_val = spy_sh * spy_close.at[d]
        eq = cash + pv + spy_val
        nav_rows.append((d, eq, cash, len(pos)))
        if i == len(idx) - 1:
            break

        # 3) daily stops + trailing
        selling = set()
        for t, p in pos.items():
            c = P.close.at[d, t]
            if np.isnan(c):
                continue
            if c <= p["stop"]:
                orders.append({"side": "SELL", "t": t, "sh": p["sh"], "why": "stop"})
                selling.add(t)
                continue
            p["hc"] = max(p["hc"], c)
            a = P.atr.at[d, t]
            if not np.isnan(a):
                p["stop"] = trail(p["stop"], p["hc"], a)

        # 4) weekly meeting
        if not week_end[d]:
            continue
        for t, p in pos.items():
            if t in selling:
                continue
            c = P.close.at[d, t]
            broke = (
                trend_exit and not np.isnan(c) and not (c > P.sma200.at[d, t] and P.sma50.at[d, t] > P.sma200.at[d, t])
            )
            if broke:
                orders.append({"side": "SELL", "t": t, "sh": p["sh"], "why": "trend broke"})
                selling.add(t)
            elif p["sh"] * c / eq > C.TRIM_POSITION_PCT:
                orders.append(
                    {"side": "SELL", "t": t, "sh": int(np.ceil(p["sh"] - C.MAX_POSITION_PCT * eq / c)), "why": "trim"}
                )
        planned = 0.0
        slots = min(max_new, max_holdings - (len(pos) - len(selling)))
        if slots > 0 and not (regime and not spy_ok.get(d, False)):
            row_c, s50, s200 = P.close.loc[d], P.sma50.loc[d], P.sma200.loc[d]
            ok = (row_c > s200) & (s50 > s200) & P.eligible.loc[d] & score_panel.loc[d].notna()
            cands = score_panel.loc[d][ok].drop(labels=list(pos), errors="ignore").sort_values(ascending=False)
            avail = cash + spy_val  # the SPY sleeve is sold to fund stock buys
            for t in cands.index[:slots]:
                est = row_c[t] * (1 + slip)
                stop = init_stop(est, P.atr.at[d, t])
                sh = R.position_size(eq, avail, est, stop)
                if sh > 0:
                    orders.append({"side": "BUY", "t": t, "sh": sh, "stop": stop})
                    avail -= sh * est
                    planned += sh * est
        if spy_sleeve:
            gate = spy_sleeve == "always" or bool(spy_ok.get(d, False))
            stock_after = pv - sum(pos[t]["sh"] * px_close(t) for t in selling if t in pos) + planned
            target = max(0.0, (1 - C.MIN_CASH_PCT) * eq - stock_after) if gate else 0.0
            delta = target - spy_val
            if abs(delta) > 0.05 * eq or (target == 0 and spy_sh > 0):
                sp = spy_close.at[d]
                orders.append(
                    {
                        "side": "BUY" if delta > 0 else "SELL",
                        "t": "__SPY__",
                        "sh": abs(delta) / sp,
                        "stop": 0,
                        "why": "sleeve",
                    }
                )

    nav = pd.DataFrame(nav_rows, columns=["date", "nav", "cash", "n"]).set_index("date")
    tr = pd.DataFrame(trades)
    return {"nav": nav, "trades": tr, "cost_paid": cost_paid}


def spy_benchmarks(index: pd.DatetimeIndex, capital=C.STARTING_CAPITAL) -> pd.DataFrame:
    P = load_panels()
    c = P.spy["Close"].reindex(index)
    bh = capital * c / c.iloc[0]
    # 90% SPY / 10% cash, rebalanced monthly: isolates the drag of the 10% cash floor
    r = c.pct_change().fillna(0)
    m = index.to_period("M")
    nav = []
    spy_part, cash_part = 0.9 * capital, 0.1 * capital
    for k, d in enumerate(index):
        if k > 0:
            spy_part *= 1 + r.iloc[k]
            if m[k] != m[k - 1]:
                tot = spy_part + cash_part
                spy_part, cash_part = 0.9 * tot, 0.1 * tot
        nav.append(spy_part + cash_part)
    # SPY when above its 200-day SMA (decided on close, switched next open), else cash
    sma = P.spy["Close"].rolling(200).mean().reindex(index)
    on = (c > sma).shift(1).fillna(False).astype(bool)
    o = P.spy["Open"].reindex(index)
    tnav, val, held = [], capital, False
    for k, d in enumerate(index):
        if k > 0:
            if on.iloc[k] and not held:  # buy at open
                val *= (1 - C.SLIPPAGE_BPS / 1e4) * c.iloc[k] / o.iloc[k]
                held = True
            elif held and not on.iloc[k]:  # sell at open
                val *= o.iloc[k] / c.iloc[k - 1] * (1 - C.SLIPPAGE_BPS / 1e4)
                held = False
            elif held:
                val *= c.iloc[k] / c.iloc[k - 1]
        tnav.append(val)
    return pd.DataFrame({"SPY": bh, "SPY 90/10": nav, "SPY 200d timing": tnav}, index=index)


def summarize(res: dict) -> dict:
    nav, tr = res["nav"], res["trades"]
    s = R.perf_stats(nav["nav"])
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    sells = tr[tr.side == "SELL"] if not tr.empty else tr
    buys = tr[tr.side == "BUY"] if not tr.empty else tr
    s.update(
        {
            "trades_per_year": len(buys) / years if years else np.nan,
            "win_rate": (sells.ret > 0).mean() if len(sells) else np.nan,
            "avg_win": sells.ret[sells.ret > 0].mean() if len(sells) else np.nan,
            "avg_loss": sells.ret[sells.ret <= 0].mean() if len(sells) else np.nan,
            "avg_hold_days": sells.days.mean() if len(sells) else np.nan,
            "avg_invested": 1 - (nav.cash / nav.nav).mean(),
            "avg_positions": nav.n.mean(),
            "costs_paid": res["cost_paid"],
            "exits_by_stop": (sells.reason == "stop").mean() if len(sells) else np.nan,
        }
    )
    return s


# ---------------------------------------------------------------- report
def suite(out_name: str | None = None) -> str:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    today = C.today().isoformat()
    out = C.ROOT / "backtests" / (out_name or f"{today}_core")
    out.mkdir(parents=True, exist_ok=True)
    P = load_panels()
    last = P.close.index[-1].date().isoformat()

    runs = {
        "Core (trend exit)": dict(),
        "Core + SPY regime filter": dict(regime=True),
        "Core, stops only (no trend exit)": dict(trend_exit=False),
        "Core, 25 bps slippage (stress)": dict(slippage_bps=25),
        "DIAGNOSTIC: wide stops (3xATR / 15%)": dict(atr_mult=3, min_stop_pct=0.15),
        "DIAGNOSTIC: wide stops + regime": dict(atr_mult=3, min_stop_pct=0.15, regime=True),
    }
    periods = {"10y": "2016-01-01", "5y": "2021-11-01"}
    rows, navs = [], {}
    for pname, start in periods.items():
        for rname, kw in runs.items():
            res = run(start=start, **kw)
            navs[(pname, rname)] = res
            s = summarize(res)
            rows.append({"period": pname, "strategy": rname, **s})
        bm = spy_benchmarks(navs[(pname, "Core (trend exit)")]["nav"].index)
        for col in bm:
            s = R.perf_stats(bm[col])
            rows.append({"period": pname, "strategy": col, **s})
        navs[(pname, "bm")] = bm
    tbl = pd.DataFrame(rows)
    tbl.to_csv(out / "summary.csv", index=False)
    navs[("10y", "Core (trend exit)")]["trades"].to_csv(out / "trades_core_10y.csv", index=False)

    # yearly returns, 10y
    core = navs[("10y", "Core (trend exit)")]["nav"]["nav"]
    regime = navs[("10y", "Core + SPY regime filter")]["nav"]["nav"]
    bm = navs[("10y", "bm")]
    yr = pd.DataFrame(
        {
            "Core": core.resample("YE").last().pct_change(),
            "Core+regime": regime.resample("YE").last().pct_change(),
            "SPY": bm["SPY"].resample("YE").last().pct_change(),
        }
    )
    first = pd.DataFrame(
        {
            "Core": [core.resample("YE").last().iloc[0] / core.iloc[0] - 1],
            "Core+regime": [regime.resample("YE").last().iloc[0] / regime.iloc[0] - 1],
            "SPY": [bm["SPY"].resample("YE").last().iloc[0] / bm["SPY"].iloc[0] - 1],
        },
        index=[yr.index[0]],
    )
    yr.iloc[0] = first.iloc[0]
    yr.index = yr.index.year

    # chart
    fig, axes = plt.subplots(2, 1, figsize=(11, 8), sharex=True, gridspec_kw={"height_ratios": [3, 1]})
    for lab, s in [
        ("Core", core),
        ("Core + regime filter", regime),
        ("SPY buy & hold", bm["SPY"]),
        ("SPY 90/10", bm["SPY 90/10"]),
    ]:
        axes[0].plot(s.index, s.values, label=lab, lw=1.4)
        axes[1].plot(s.index, (s / s.cummax() - 1).values * 100, lw=1)
    axes[0].set_yscale("log")
    axes[0].set_ylabel("Value ($, log)")
    axes[0].legend()
    axes[0].grid(alpha=0.3)
    axes[0].set_title(
        f"Core strategy vs SPY, ${C.STARTING_CAPITAL:,.0f} start, after {C.SLIPPAGE_BPS} bps/side costs ({periods['10y']} to {last})"
    )
    axes[1].set_ylabel("Drawdown %")
    axes[1].grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(out / "equity.png", dpi=120)
    plt.close(fig)

    def pct(v):
        return f"{v:+.1%}" if pd.notna(v) else "n/a"

    lines = [
        f"# Core strategy backtest ({today})",
        "",
        f"Data: yfinance, through {last}. Universe: {P.close.shape[1]} current S&P 500 names "
        f"(each eligible only after its index 'date added'). ${C.STARTING_CAPITAL:,.0f} start, whole shares, "
        f"fills at next open ± {C.SLIPPAGE_BPS} bps, $0 commission, cash at 0%.",
        "",
        "![equity](equity.png)",
        "",
    ]
    for pname in periods:
        t = tbl[tbl.period == pname]
        lines += [
            f"## {pname} (from {periods[pname]})",
            "",
            "| Strategy | CAGR | Vol | Sharpe | Sortino | Max DD | Calmar | Trades/yr | Win rate | Avg hold (d) | Invested |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for _, r in t.iterrows():
            lines.append(
                f"| {r.strategy} | {pct(r.cagr)} | {r.vol:.1%} | {r.sharpe:.2f} | {r.sortino:.2f} | {pct(r.max_drawdown)} | "
                f"{r.calmar:.2f} | {r.get('trades_per_year', np.nan):.0f} | {pct(r.get('win_rate'))} | "
                f"{r.get('avg_hold_days', np.nan):.0f} | {pct(r.get('avg_invested'))} |".replace("nan", "–").replace(
                    "+n/a", "–"
                )
            )
        lines.append("")
    lines += ["## Calendar-year returns (10y run)", "", "| Year | Core | Core+regime | SPY |", "|---|---|---|---|"]
    for y, r in yr.iterrows():
        lines.append(
            f"| {y}{' (YTD)' if y == C.today().year else ''} | {pct(r.Core)} | {pct(r['Core+regime'])} | {pct(r.SPY)} |"
        )
    lines += [
        "",
        "## Known biases (read before trusting any number above)",
        "- **Survivorship bias:** only today's S&P 500 members are in the data; stocks that were removed "
        "(bankruptcies, acquisitions, demotions) are missing. This flatters a momentum strategy. The "
        "'date added' rule removes only part of the bias.",
        "- **No quality test:** yfinance has no point-in-time fundamentals, so this tests price rules only. "
        "The live fund's quality filter (the agents) is untested until it trades.",
        f"- **Small account:** whole shares on ${C.STARTING_CAPITAL:,.0f} make sizing lumpy; very high-priced stocks may be skipped.",
        "- **Cash earns 0%** here, which understates the cash-heavy variants vs reality (T-bills paid ~4–5% in 2023–25).",
        "",
    ]
    (out / "report.md").write_text("\n".join(lines))
    return str(out / "report.md")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="fund.backtest")
    ap.add_argument("--suite", action="store_true")
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--end")
    ap.add_argument("--regime", action="store_true")
    ap.add_argument("--no-trend-exit", action="store_true")
    ap.add_argument("--slippage-bps", type=float, default=C.SLIPPAGE_BPS)
    ap.add_argument("--name")
    a = ap.parse_args(argv)
    if a.suite:
        print(suite(a.name))
        return 0
    res = run(a.start, a.end, a.regime, not a.no_trend_exit, a.slippage_bps)
    s = summarize(res)
    bm = spy_benchmarks(res["nav"].index)
    print(pd.DataFrame({"strategy": s, "SPY": R.perf_stats(bm["SPY"])}).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
