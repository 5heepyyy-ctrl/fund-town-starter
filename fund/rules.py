"""The fund's rules (RULES.md) as pure functions, shared by the backtest and the live fund
so both obey exactly the same logic."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import config as C


def atr(df: pd.DataFrame, n: int = C.ATR_LEN) -> pd.Series:
    """Wilder-style ATR from High/Low/Close columns."""
    prev = df["Close"].shift(1)
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(), (df["Low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def uptrend(close: pd.Series) -> pd.Series:
    """Uptrend rule: close > SMA200 and SMA50 > SMA200."""
    s50 = close.rolling(C.SMA_FAST).mean()
    s200 = close.rolling(C.SMA_SLOW).mean()
    return (close > s200) & (s50 > s200)


def initial_stop(entry: float, atr_val: float) -> float:
    """The lower (wider) of entry - ATR_MULT * ATR and entry * (1 - MIN_STOP_PCT)."""
    return min(entry - C.ATR_MULT * atr_val, entry * (1 - C.MIN_STOP_PCT))


def trail_stop(old_stop: float, highest_close: float, atr_val: float) -> float:
    """Trailing stop from the highest close; never moves down."""
    cand = min(highest_close - C.ATR_MULT * atr_val, highest_close * (1 - C.MIN_STOP_PCT))
    return max(old_stop, cand)


def position_size(equity: float, cash: float, price: float, stop: float, risk: float | None = None) -> int:
    """Whole shares: risk rule (config.RISK_PER_TRADE unless `risk` is given), capped at 20% of equity and by the
    10% cash floor. `price` should already include slippage."""
    if not (price > 0 and stop < price) or any(map(math.isnan, (price, stop, equity, cash))):
        return 0
    by_risk = ((C.RISK_PER_TRADE if risk is None else risk) * equity) / (price - stop)
    by_cap = (C.MAX_POSITION_PCT * equity) / price
    spendable = cash - C.MIN_CASH_PCT * equity
    by_cash = spendable / price if spendable > 0 else 0
    return max(0, int(math.floor(min(by_risk, by_cap, by_cash))))


def buy_fill(open_px: float) -> float:
    return open_px * (1 + C.SLIPPAGE_BPS / 1e4)


def sell_fill(open_px: float) -> float:
    return open_px * (1 - C.SLIPPAGE_BPS / 1e4)


def perf_stats(nav: pd.Series, periods: int = 252) -> dict:
    """CAGR, vol, Sharpe (rf = 0, since cash earns 0% in this sim), max drawdown."""
    nav = nav.dropna()
    r = nav.pct_change().dropna()
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    cagr = (nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1 if years > 0 else np.nan
    vol = r.std() * np.sqrt(periods)
    sharpe = (r.mean() * periods) / vol if vol > 0 else np.nan
    dd = nav / nav.cummax() - 1
    downside = r[r < 0].std() * np.sqrt(periods)
    return {
        "total_return": nav.iloc[-1] / nav.iloc[0] - 1,
        "cagr": cagr,
        "vol": vol,
        "sharpe": sharpe,
        "sortino": (r.mean() * periods) / downside if downside > 0 else np.nan,
        "max_drawdown": dd.min(),
        "calmar": cagr / abs(dd.min()) if dd.min() < 0 else np.nan,
    }
