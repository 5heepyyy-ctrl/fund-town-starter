"""Degen strategies that watch the market's "weather": is BTC above or below its 50-day average? Plus 30-day momentum.

  rg_dip   buy a sharp 1-hour drop, but only while BTC is above its 50-day average
  rg_brk   `look`-hour breakout: long highs while BTC and the coin are above their `trend`-hour averages, short lows
           while both are below (`longs` / `shorts` switch each side on)
  tsmom    momentum both ways: once a day (00:00 UTC), long a coin up over `look` hours, short one down; flip when it turns

The Crucible can test all three (`fund.research add degen ...`, then `test`). Only names in fund.degen.LIVE_RESEARCH can
reach the live Degen, and then through exactly this code: the hourly tick calls patch_regime() too.
"""

from __future__ import annotations

import pandas as pd

from . import degen_live as L
from . import research_short as S
from . import research_strats as X

NAMES = ("rg_dip", "rg_brk", "tsmom")


def _btc_up(closes: dict, T: int = 1200) -> bool | None:
    b = closes.get("BTC-USD")
    if not b or len(b) < T:
        return None
    return b[-1] > sum(b[-T:]) / T


def regime_signals(strat: dict, positions: dict, closes: dict, now) -> list:
    name, out_x, out_e = strat["name"], [], []
    up = _btc_up(closes)
    for c, v in closes.items():
        held, coin = positions.get(c), c[:-4]
        side = held.get("side", 1) if held else 0
        if name == "rg_dip":
            d, hold = float(strat.get("dip", 0.02)), float(strat.get("hold", 48))
            if held:
                if X._age(held, now) >= hold:
                    out_x.append(("exit", c, f"{coin} hit neither stop nor target in {hold:.0f}h"))
            elif up and len(v) >= 2 and v[-1] / v[-2] - 1 <= -d:
                out_e.append(("enter", c, f"{coin} dropped {v[-1] / v[-2] - 1:+.2%} in 1h with BTC in an uptrend"))
        elif name == "rg_brk":
            N, T, Xm = int(strat["look"]), int(strat.get("trend", 1200)), int(strat.get("exit_ma", 24))
            if len(v) < max(N + 1, T, Xm) or up is None:
                continue
            xma, tma = sum(v[-Xm:]) / Xm, sum(v[-T:]) / T
            if held:
                if (side > 0 and v[-1] < xma) or (side < 0 and v[-1] > xma):
                    out_x.append(("exit", c, f"{coin} crossed its {Xm}h average: trend reversing"))
                elif X._age(held, now) >= float(strat.get("hold", 240)):
                    out_x.append(("exit", c, f"{coin} breakout time exit"))
            elif strat.get("longs", True) and up and v[-1] > tma and v[-1] > max(v[-N - 1 : -1]):
                out_e.append(("enter", c, f"{coin} broke its {N}h high, coin and BTC in uptrends"))
            elif strat.get("shorts", True) and not up and v[-1] < tma and v[-1] < min(v[-N - 1 : -1]):
                out_e.append(("enter", c, f"SHORT|{coin} broke its {N}h low, coin and BTC in downtrends"))
        elif name == "tsmom":
            N = int(strat.get("look", 720))
            if pd.Timestamp(now).hour != 0 or len(v) <= N:
                continue
            r = v[-1] / v[-1 - N] - 1
            want = 1 if r > 0 else -1
            if held and side != want:
                out_x.append(("exit", c, f"{coin} 30-day trend flipped ({r:+.1%})"))
            if not held or side != want:
                out_e.append(
                    (
                        "enter",
                        c,
                        (
                            f"{coin} up {r:+.1%} over {N // 24} days"
                            if want > 0
                            else f"SHORT|{coin} down {r:+.1%} over {N // 24} days"
                        ),
                    )
                )
    return out_x + out_e


def patch_regime() -> None:
    S.patch_short()
    if getattr(L.signals, "_regime", False):
        return
    base = L.signals

    def signals(strat, positions, closes, now):
        if strat.get("name") in NAMES:
            return regime_signals(strat, positions, closes, now)
        return base(strat, positions, closes, now)

    signals._regime = signals._patched = signals._short = True
    L.signals = signals
