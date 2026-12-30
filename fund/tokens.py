"""Token meter: how many tokens each AI run of the fund used, read from Claude Code's run logs on this computer.
Plain code, no AI, no tokens. It opens only this project's logs and saves only counts, never any text.

  python -m fund.tokens        -> data/tokens.csv (+ Ops/Token Usage.md via fund.vault)

Sources: ~/.claude/projects/<this folder>/<session>.jsonl (main run) and <session>/subagents/*.jsonl (its residents).
Each assistant message's `usage` is counted once (deduplicated by message id).
Routine = what the run's FIRST user message asked for (morning / evening / weekly / quarterly routine);
any other session in this folder counts as "manual" (building, chatting) and has no budget.
Weighted = cost-equivalent tokens: input 1, cache write 1.25, cache read 0.1, output 5.
`residents` = the weighted total split by who spent it ("main=428278;devils-advocate=114159"; agentType from .meta.json).
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import pandas as pd

from . import config as C

LOGS = Path.home() / ".claude" / "projects"
F_TOKENS = C.DATA / "tokens.csv"
W = {"input": 1.0, "cache_write": 1.25, "cache_read": 0.1, "output": 5.0}
MARKERS = [
    ("weekly", "weekly-review"),
    ("quarterly", "quarterly-review"),
    ("evening", "evening-routine"),
    ("morning", "morning-routine"),
    ("daily", "daily-run"),
]


def folder_name(path) -> str:
    """The name Claude Code gives a project's log folder: the path with every other character than A-Z, 0-9 as a dash."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def _ours(cwd: str | None) -> bool:
    try:
        return bool(cwd) and Path(cwd).resolve().is_relative_to(C.ROOT)
    except OSError:
        return False


def _text(msg) -> str:
    c = (msg or {}).get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return " ".join(x.get("text", "") for x in c if isinstance(x, dict))
    return ""


def _weigh(tot: dict) -> float:
    return sum(tot[k] * W[k] for k in W)


def _agent(sf: Path) -> str:
    try:
        return json.loads(sf.with_suffix(".meta.json").read_text(encoding="utf-8")).get("agentType") or "unknown"
    except (OSError, ValueError):
        return "unknown"


def _scan(path: Path, seen: set, tot: dict) -> dict:
    """Add one transcript's usage into tot; return info about its first user message."""
    info = {"first": None, "cwd": None, "start": None}
    if not path.exists():  # a session's log can vanish between glob and open (temp workspaces)
        return info
    with open(path, errors="ignore") as fh:
        for line in fh:
            if '"usage"' not in line and info["first"] is not None:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            if info["start"] is None and r.get("timestamp"):
                info["start"] = r["timestamp"][:16]
            if r.get("type") == "user" and info["first"] is None and r.get("message"):
                t = _text(r["message"])
                if t.strip():
                    info["first"], info["cwd"] = t, r.get("cwd")
            m = r.get("message") or {}
            u, mid = m.get("usage"), m.get("id")
            if r.get("type") == "assistant" and u and mid and mid not in seen:
                seen.add(mid)
                tot["input"] += u.get("input_tokens", 0) or 0
                tot["cache_write"] += u.get("cache_creation_input_tokens", 0) or 0
                tot["cache_read"] += u.get("cache_read_input_tokens", 0) or 0
                tot["output"] += u.get("output_tokens", 0) or 0
    return info


def measure() -> pd.DataFrame:
    rows = []
    mine = folder_name(
        C.ROOT
    ).lower()  # subfolders of this project add "-<name>", so check the start, then the real path
    dirs = [d for d in LOGS.glob("*") if (d.name.lower() + "-").startswith(mine + "-")]
    for f in sorted(f for d in dirs for f in d.glob("*.jsonl")):
        try:
            if (
                time.time() - f.stat().st_mtime < 600
            ):  # still running (e.g. a routine measuring itself): count it once done
                continue
        except OSError:
            continue
        seen, tot = set(), {k: 0 for k in W}
        info = _scan(f, seen, tot)
        if not _ours(info["cwd"]):
            continue
        first = (info["first"] or "")[:4000]
        routine = next((name for name, mk in MARKERS if mk in first), "manual")
        sub = f.with_suffix("") / "subagents"
        n_sub, by = 0, {"main": _weigh(tot)}
        for sf in sorted(sub.glob("*.jsonl")) if sub.exists() else []:
            before = _weigh(tot)
            _scan(sf, seen, tot)
            n_sub += 1
            who = _agent(sf)
            by[who] = by.get(who, 0) + _weigh(tot) - before
        rows.append(
            {
                "session": f.stem,
                "start": info["start"],
                "routine": routine,
                **tot,
                "weighted": round(_weigh(tot)),
                "subagents": n_sub,
                "residents": ";".join(f"{k}={v:.0f}" for k, v in by.items()),
            }
        )
    df = pd.DataFrame(rows, columns=["session", "start", "routine", *W, "weighted", "subagents", "residents"])
    if F_TOKENS.exists():  # keep runs whose logs aren't on this computer (e.g. after moving to a new one)
        old = pd.read_csv(F_TOKENS)
        old = old[~old["session"].isin(df["session"])].reindex(columns=df.columns)
        if not old.empty:
            df = old if df.empty else pd.concat([old, df], ignore_index=True)
    df = df[df["weighted"] > 0]  # empty sessions (opened, no turns) made "leanest" 0 and the vault table divide by zero
    df = df.sort_values("start").reset_index(drop=True)
    df.to_csv(F_TOKENS, index=False)
    return df


if __name__ == "__main__":
    df = measure()
    from . import vault

    vault.tokens()
    if df.empty:
        print("No AI runs of this town found on this computer yet.")
    for k, g in df.groupby("routine"):
        print(
            f"{k:10} runs {len(g):3} | last {g.weighted.iloc[-1]:>12,.0f} | leanest {g.weighted.min():>12,.0f} | avg {g.weighted.mean():>12,.0f} (weighted tokens)"
        )
    sys.exit(0)
