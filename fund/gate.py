"""Gate statistics for the Crucible: power check and Deflated Sharpe.

Research only: reads ideas.json and runs fund.lab; never touches the live books.

  python -m fund.gate power --edge 0.108 --years 66        can our data reach t = 2 for this edge?
  python -m fund.gate placebo --n 12 --seed 0              no-edge tweaks of lab S1 through the DSR bar
  python -m fund.gate selftest

Deflated Sharpe (Bailey & Lopez de Prado 2014):
  SR0 = sqrt(V[trial Sharpes]) * E[max of N standard normals]
  DSR = Phi((SR - SR0) * sqrt(T - 1) / sqrt(1 - skew*SR + (kurt - 1)/4 * SR^2))     (per-period SR, T periods, kurt non-excess)
With no trial Sharpes given, V = 1/T (the null spread of a Sharpe estimate).
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from scipy.stats import kurtosis, norm, skew

BAR = 0.95  # DSR needed on the unseen window
EULER = 0.5772156649


def emax(n: int) -> float:
    """Expected maximum of n independent standard normals (extreme-value approximation); 0 for n < 2."""
    if n < 2:
        return 0.0
    return float((1 - EULER) * norm.ppf(1 - 1 / n) + EULER * norm.ppf(1 - 1 / (n * np.e)))


def sharpe_se(sr: float, years: float, ppy: int = 252) -> float:
    """Standard error of an annual Sharpe estimated from `years` of data at `ppy` periods a year (Lo 2002, iid)."""
    return float(np.sqrt((1 + sr**2 / (2 * ppy)) / years))


# ---------------------------------------------------------------- power check
def power(edge_sharpe_claimed: float, years_available: float, periods_per_year: int = 252) -> dict:
    """Edge = annual Sharpe of the idea's excess return over its incumbent (information ratio)."""
    e, y, p = abs(edge_sharpe_claimed), years_available, periods_per_year
    t = e / sharpe_se(e, y, p) if y > 0 else 0.0
    need = 4 * (1 + e**2 / (2 * p)) / e**2 if e > 0 else float("inf")
    ok = t >= 2
    line = (
        f"Power: edge {edge_sharpe_claimed:+.2f} Sharpe/yr over {y:.1f} yrs gives t = {t:.2f}; t = 2 needs {need:,.0f} yrs. "
        + ("Provable with our data." if ok else "NOT provable with our data.")
    )
    return {"edge": edge_sharpe_claimed, "years": y, "t": t, "years_for_t2": need, "provable": ok, "line": line}


def _rets(x: pd.Series) -> pd.Series:
    """A NAV series (positive everywhere) becomes returns; a series with any value <= 0 is already returns."""
    x = x.dropna()
    return x.pct_change().dropna() if (x > 0).all() else x


def edge_from_series(idea: pd.Series, incumbent: pd.Series, periods_per_year: int = 252) -> dict:
    """Claimed edge and its noise from two NAV (or return) series on the same dates, plus the power line."""
    a, b = _rets(idea).align(_rets(incumbent), join="inner")
    ex = a - b
    years = (
        (ex.index[-1] - ex.index[0]).days / 365.25
        if isinstance(ex.index, pd.DatetimeIndex)
        else len(ex) / periods_per_year
    )
    ir = float(ex.mean() / ex.std() * np.sqrt(periods_per_year)) if ex.std() > 0 else 0.0
    return {
        "edge": ir,
        "se": sharpe_se(ir, years, periods_per_year),
        "years": years,
        "excess_per_year": float(ex.mean() * periods_per_year),
        "tracking_error": float(ex.std() * np.sqrt(periods_per_year)),
        "power": power(ir, years, periods_per_year),
    }


# ---------------------------------------------------------------- deflated Sharpe
def dsr_core(
    sr_p: float, T: int, n_trials: int, sk: float = 0.0, ku: float = 3.0, v_trials: float | None = None
) -> tuple[float, float]:
    """Per-period inputs. Returns (DSR, SR0 per period)."""
    sr0 = np.sqrt(v_trials if v_trials is not None else 1 / T) * emax(n_trials)
    den = 1 - sk * sr_p + (ku - 1) / 4 * sr_p**2
    return float(norm.cdf((sr_p - sr0) * np.sqrt(T - 1) / np.sqrt(max(den, 1e-12)))), float(sr0)


def deflated_sharpe(returns: pd.Series, n_trials: int, trial_sharpes=None, periods_per_year: int = 252) -> dict:
    """returns: per-period returns (or a NAV) on the unseen window. n_trials: trials in the arena INCLUDING this one
    (n_trials_for(arena) + 1). trial_sharpes: optional annual Sharpes of those trials, for V; default V = 1/T."""
    r = _rets(pd.Series(returns))
    T, p = len(r), periods_per_year
    sr_p = float(r.mean() / r.std())
    sk, ku = float(skew(r)), float(kurtosis(r, fisher=False))
    v = (
        float(np.var(np.asarray(trial_sharpes, float), ddof=1)) / p
        if trial_sharpes is not None and len(trial_sharpes) > 1
        else None
    )
    d, sr0 = dsr_core(sr_p, T, n_trials, sk, ku, v)
    return {
        "dsr": d,
        "passes": d >= BAR,
        "sharpe": sr_p * np.sqrt(p),
        "sr0": sr0 * np.sqrt(p),
        "n_trials": n_trials,
        "T": T,
        "skew": sk,
        "kurt": ku,
    }


def n_trials_for(arena: str) -> int:
    """Test runs this arena has had (every retest counts), from the Crucible's ideas.json.
    Add 1 for the idea being judged."""
    from .research import ideas

    # a PASSED/FAILED idea used the unseen window at least once even if its attempts field was never set
    return sum(
        max(int(x.get("attempts") or 0), x["status"] in ("PASSED", "FAILED")) for x in ideas() if x["arena"] == arena
    )


# ---------------------------------------------------------------- placebo: no-edge tweaks of the incumbent
def _tweak(kind: str, rng: np.random.Generator, sd: int) -> dict:
    from . import lab

    base = lab.STRATEGIES["S1 Momentum"]
    if kind == "jitter":  # stop settings moved ±10%: no reason to think this has edge
        return {
            "atr_mult": base["atr_mult"] * rng.uniform(0.9, 1.1),
            "stop_pct": base["stop_pct"] * rng.uniform(0.9, 1.1),
        }
    frac = 0.10

    def ent(X, d):
        s = base["entry"](X, d)
        g = np.random.default_rng([sd, d.toordinal()])  # same draw for a date in every run of this seed
        if kind == "drop":  # 10% of candidates randomly unavailable that day
            return s[g.random(len(s)) >= frac]
        return (s * (1 + 1e-3 * g.standard_normal(len(s)))).sort_values(
            ascending=False
        )  # "tiebreak": near-ties reshuffled

    return {"entry": ent}


def tweak_placebo_fund(n: int = 12, seed: int = 0) -> dict:
    """n no-edge tweaks of lab S1 on the unseen window, scored two ways:
    abs = DSR of the tweak's own returns (Sharpe vs 0);
    edge = DSR of its excess return over the untouched incumbent (the right null for a tweak)."""
    from . import lab

    inc = lab.run(lab.variant("S1 Momentum"), *lab.OOS)["nav"]["nav"]
    k = n_trials_for("fund") + 1
    inc_abs = deflated_sharpe(inc, k)
    rng, rows = np.random.default_rng(seed), []
    for i in range(n):
        kind = ("drop", "jitter", "tiebreak")[i % 3]
        nav = lab.run(lab.variant("S1 Momentum", **_tweak(kind, rng, seed * 1000 + i)), *lab.OOS)["nav"]["nav"]
        a, b = _rets(nav).align(_rets(inc), join="inner")
        ab = deflated_sharpe(nav, k)
        ed = deflated_sharpe(a - b, k) if (a - b).std() > 0 else {"dsr": 0.0, "sharpe": 0.0}
        rows.append(
            {
                "i": i,
                "kind": kind,
                "identical": bool((a - b).std() == 0),
                "sharpe": ab["sharpe"],
                "d_sharpe": ab["sharpe"] - inc_abs["sharpe"],
                "dsr_abs": ab["dsr"],
                "edge_sharpe": ed["sharpe"],
                "dsr_edge": ed["dsr"],
            }
        )
        print(
            f"  tweak {i:2d} {kind:8s} Sharpe {ab['sharpe']:.3f} ({rows[-1]['d_sharpe']:+.3f})  DSR abs {ab['dsr']:.3f}  "
            f"edge IR {ed['sharpe']:+.2f} DSR edge {ed['dsr']:.3f}",
            flush=True,
        )
    out = {
        "n_trials": k,
        "incumbent_sharpe": inc_abs["sharpe"],
        "incumbent_dsr": inc_abs["dsr"],
        "bar": BAR,
        "pass_abs": sum(r["dsr_abs"] >= BAR for r in rows),
        "pass_edge": sum(r["dsr_edge"] >= BAR for r in rows),
        "pass_old_margin": sum(r["d_sharpe"] > min(0.10, 0.01 * (k - 1)) for r in rows),
        "n": n,
        "n_effective": sum(not r["identical"] for r in rows),
        "rows": rows,
    }  # identical-to-incumbent runs test nothing
    from .research import DIR

    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "placebo_tweak_fund.json").write_text(json.dumps(out, indent=1, default=float))
    return out


# ---------------------------------------------------------------- self-test
def selftest() -> None:
    assert abs(emax(2) - 1 / np.sqrt(np.pi)) < 0.05, emax(2)  # E[max of 2 normals] = 1/sqrt(pi)
    assert emax(1) == 0 and emax(100) > emax(10) > emax(2)
    p = power(0.0129 / 0.119, 66)  # 1.29%/yr with an 11.9% tracking error
    assert 300 < p["years_for_t2"] < 380 and not p["provable"], p
    assert power(1.0, 5)["provable"] and not power(0.3, 5)["provable"]
    g = np.random.default_rng(1)
    idx = pd.bdate_range("2020-01-01", periods=1260)
    r = pd.Series(g.normal(0.0008, 0.01, len(idx)), index=idx)  # ~Sharpe 1.27
    d1, d50 = deflated_sharpe(r, 1)["dsr"], deflated_sharpe(r, 50)["dsr"]
    assert d1 > d50 and 0 <= d50 <= 1, (d1, d50)
    nav = (1 + r).cumprod()
    assert (
        abs(deflated_sharpe(nav, 5)["dsr"] - deflated_sharpe(r.iloc[1:], 5)["dsr"]) < 1e-9
    )  # NAV and its returns agree
    sink = pd.Series(np.linspace(1, 0.3, 300))  # a NAV that spends most of its life below 0.5
    assert deflated_sharpe(sink, 5)["sharpe"] < 0, "a falling NAV must be read as a NAV, not as returns"
    e = edge_from_series(nav, nav * 1.0)
    assert e["edge"] == 0 and not e["power"]["provable"]
    print("gate selftest OK")


def main(argv: list[str]) -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="fund.gate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pw = sub.add_parser("power")
    pw.add_argument("--edge", type=float, required=True)
    pw.add_argument("--years", type=float, required=True)
    pw.add_argument("--ppy", type=int, default=252)
    sub.add_parser("selftest")
    pl = sub.add_parser("placebo")
    pl.add_argument("--n", type=int, default=12)
    pl.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)
    if a.cmd == "power":
        print(power(a.edge, a.years, a.ppy)["line"])
    elif a.cmd == "placebo":
        o = tweak_placebo_fund(a.n, a.seed)
        print(
            f"incumbent Sharpe {o['incumbent_sharpe']:.3f} DSR {o['incumbent_dsr']:.3f} (N={o['n_trials']}); "
            f"pass DSR abs {o['pass_abs']}/{o['n']}, DSR edge {o['pass_edge']}/{o['n']}, old margin {o['pass_old_margin']}/{o['n']}"
        )
    else:
        selftest()


if __name__ == "__main__":
    main(sys.argv[1:])
