"""The Crucible's stress window: every Degen idea must also survive 2021-2022.

Yahoo only keeps ~2 years of hourly crypto, so the normal gate windows (tune Jan 2025 - Feb 2026, unseen Feb 2026 on)
cover one market mood. This adds free Binance hourly history back to Sep 2020 (a bull run in 2021, then the 2022
crash) so an idea can't pass just because it fit one kind of year.

Deep bars live in data/lab/crypto/binance_deep/ (separate files: the Archive's own files and catalog are untouched).
Plain code, zero AI tokens.

    .venv/bin/python -m fund.research_stress fetch      # download Binance 1h, Sep 2020 - Dec 2023 (one-off, ~2 min)
    .venv/bin/python -m fund.research_stress report     # info only: every logged idea + the live strategy on 2021-2022
"""

from __future__ import annotations

import json
import sys
import time

import pandas as pd

from . import archive as A
from . import degen as DG
from . import degen_live as L
from . import research as R

DEEP = A.LAB / "crypto" / "binance_deep"
FETCH_FROM, FETCH_TO = pd.Timestamp("2020-09-01"), pd.Timestamp("2024-01-01")  # 1200h warm-up before Jan 2021
WINDOW = ("2021-01-01", "2023-01-01")


def fetch() -> None:
    from .clean import clean_bars, quarantine

    DEEP.mkdir(parents=True, exist_ok=True)
    for c in A.COINS:
        t, end, rows = int(FETCH_FROM.timestamp() * 1000), int(FETCH_TO.timestamp() * 1000), []
        while t < end:
            b = json.loads(
                A._get(
                    f"https://data-api.binance.vision/api/v3/klines?symbol={c}USDT&interval=1h&startTime={t}&limit=1000"
                )
            )
            if not b:
                break
            rows += [r for r in b if r[0] < end]
            t = b[-1][0] + 1
            time.sleep(0.05)
        df = pd.DataFrame(
            [[r[0], *map(float, r[1:6])] for r in rows], columns=["t", "open", "high", "low", "close", "volume"]
        )
        df.index = pd.to_datetime(df.pop("t"), unit="ms")
        df, bad = clean_bars(df, glitches=True)
        quarantine(f"crypto/binance_deep/{c}_1h", bad)
        df.index.name = "time"
        df.to_csv(DEEP / f"{c}_1h.csv")
        print(f"{c}: {len(df)} hours {df.index.min()} -> {df.index.max()} ({len(bad)} quarantined)")


def hourly() -> dict[str, pd.DataFrame]:
    """Binance deep history + the Archive's Binance bars (2024 on), in the engine's column format."""
    H = {}
    for c in A.COINS:
        p = DEEP / f"{c}_1h.csv"
        if not p.exists():
            raise FileNotFoundError("no deep history: run `python -m fund.research_stress fetch` first")
        df = pd.concat([A._load(p), A._load(A.LAB / "crypto" / "binance" / f"{c}_1h.csv")])
        df = df[~df.index.duplicated(keep="last")].sort_index()[["open", "high", "low", "close", "volume"]]
        df.columns = ["Open", "High", "Low", "Close", "Volume"]
        H[f"{c}-USD"] = df
    return H


def run(H: dict, strat: dict, filters: dict | None = None) -> dict:
    return R.sim(H, strat, WINDOW[0], WINDOW[1], filters)


def _patch_all() -> None:
    from . import research_short as S

    S.patch_short()  # also loads the extra long-only and long/short research strategies


def report() -> None:
    _patch_all()
    H = hourly()
    btc = H["BTC-USD"]["Close"].loc[WINDOW[0] : WINDOW[1]]
    live = {k: v for k, v in DG.strategy().items() if not k.startswith(("set_", "reason"))}
    todo = [("LIVE", f"Live strategy now: {live['name']}", live, None)]
    skipped = []
    for i in R.ideas():
        s = (i.get("rules") or {}).get("strategy")
        if i["arena"] != "degen" or i["status"] == "UNTESTABLE":
            continue
        if not isinstance(s, dict) or s.get("name") == "fundrev":
            skipped.append(i["id"])  # no strategy settings, or funding data that starts in 2024
            continue
        todo.append((i["id"], i["title"], s, (i.get("rules") or {}).get("filters")))
    rows = []
    for rid, title, s, f in todo:
        r = run(H, s, f)
        rows.append(
            {
                "id": rid,
                "title": title,
                "final": r["final"],
                "trades": r["trades"],
                "win": r["win_rate"],
                "rr": r["rr"],
                "dd": r["max_dd"],
                "dead": r["dead"],
            }
        )
        print(f"  {rid:<5} ${r['final']:>8.2f} tr {r['trades']:>4} dd {r['max_dd']:+.0%} {title[:60]}", flush=True)
    R.DIR.mkdir(parents=True, exist_ok=True)
    (R.DIR / "stress_2021_2022.json").write_text(json.dumps(rows, indent=1))
    _note(rows, skipped, float(btc.iloc[-1] / btc.iloc[0] - 1))


def _note(rows: list, skipped: list, btc: float) -> None:
    pct = lambda x: f"{x:+.0%}"
    ok = sum(r["final"] > L.START and not r["dead"] for r in rows)
    lines = [
        "---",
        "type: research",
        "tags: [research, crucible, stress]",
        "cssclasses: [fund-quant]",
        "---",
        "# Stress test: every Degen idea on 2021-2022",
        "",
        "Back to [[Research/The Crucible|The Crucible]] · rules: [[RULES]]",
        "",
        f"**Window:** {WINDOW[0]} to {WINDOW[1]}, Binance hourly bars, live engine and costs, ${L.START:,.0f} start. "
        f"A bull run in 2021, then the 2022 crash. BTC buy-and-hold: **{pct(btc)}**.",
        "",
        "> [!info] ℹ️ Information only",
        "> None of these ideas were tuned on this window, so it's a fair out-of-sample check. A failed idea stays "
        "failed: anything that looks good here comes back as a NEW idea through the full gate.",
        "",
        (f"> [!success] ✅ {ok} of {len(rows)} made money" if ok else f"> [!danger] 🔴 0 of {len(rows)} made money"),
        "",
        "| Idea | Final | Return | Trades | Win | R:R | Worst drop |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in sorted(rows, key=lambda x: -x["final"]):
        lines.append(
            f"| {r['id']} {r['title'][:70]} | ${r['final']:,.0f} | {pct(r['final'] / L.START - 1)}"
            f"{' (dead)' if r['dead'] else ''} | {r['trades']} | "
            f"{'–' if r['win'] is None else f'{r["win"]:.0%}'} | {'–' if r['rr'] is None else f'1:{r["rr"]:.1f}'} | {pct(r['dd'])} |"
        )
    if skipped:
        lines += [
            "",
            f"Not run here: {', '.join(skipped)} (no strategy settings, or funding data that only starts in 2024).",
        ]
    R.NOTES.mkdir(exist_ok=True)
    (R.NOTES / "Stress test 2021-2022.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    {"fetch": fetch, "report": report}[sys.argv[1]]()
