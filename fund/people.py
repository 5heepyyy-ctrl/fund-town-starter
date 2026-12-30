"""Personnel files: every resident gets a personal record in Obsidian, and every meeting gets a full transcript.
Plain code, no AI, no tokens. The residents themselves add to their notebooks (see "NOTEBOOK:" below).

  python -m fund.people build                 People/<Name>.md for everyone + Meetings/<date> #N <kind>.md
  python -m fund.people show <who>            one resident's record, compact (for the CIO's briefings)
  python -m fund.people ticker <TICKER>       everything the company has said or done about one stock
  python -m fund.people note <who> <KIND> "text"   add a notebook line by hand (KIND: LESSON IDEA BELIEF QUESTION MISTAKE)

Notebook entries are harvested automatically from the residents' real reports: any report that ends with
    NOTEBOOK:
    - LESSON: ...
    - IDEA: ...
gets those lines copied into data/notebooks/<who>.json (deduplicated) and shown in People/<Name>.md.
`who` = cio, research, quant, devil, risk, ops (or a name like "Research Analyst").
"""

from __future__ import annotations

import json
import re
import sys

import pandas as pd

from . import config as C

ROOT = C.ROOT
NOTES = C.DATA / "notebooks"
KINDS = ("LESSON", "IDEA", "BELIEF", "QUESTION", "MISTAKE")
STAFF = {  # id: (name, building, scorecard role, agent file)
    "cio": ("CIO", "Headquarters", "cio", None),
    "research": ("Research Analyst", "Data Center", "research-analyst", "research-analyst"),
    "quant": ("Quant Analyst", "Lab", "quant-analyst", "quant-analyst"),
    "devil": ("Devil's Advocate", "The Tribunal", "devils-advocate", "devils-advocate"),
    "risk": ("Risk Manager", "The Bastion", "risk-manager", "risk-manager"),
    "ops": ("Operations", "Operations Center", "operations", "operations"),
}
AUTO = "> The sections marked (auto) are rebuilt by code from `data/`. The notebook is written by the resident."


def who(x: str) -> str:
    x = x.strip().lower()
    for k, (name, bld, *_r) in STAFF.items():
        if x in (k, name.lower(), bld.lower()) or x.replace("'", "") == name.lower().replace("'", ""):
            return k
    raise SystemExit(f"unknown resident '{x}'. Use one of: {', '.join(STAFF)}")


def page(k: str) -> str:
    return f"People/{STAFF[k][0]}"


# ------------------------------------------------------------------ meetings (full transcripts)
def meetings() -> list[dict]:
    out = []
    for f in sorted((C.DATA / "events").glob("*.json")):
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        run = d.get("run") or {}
        kind = run.get("kind", "meeting")
        title = f"{run.get('date', f.stem[:10])} #{run.get('meeting', '?')} {kind}"
        out.append({"title": title, "run": run, "events": d.get("events", []), "file": f.name})
    return out


def _meeting_note(m: dict) -> None:
    run, names = m["run"], {k: v[0] for k, v in STAFF.items()}
    lines = [
        "---",
        "type: meeting",
        "cssclasses: [fund-meeting]",
        f"date: {run.get('date')}",
        f"meeting: {run.get('meeting')}",
        f"kind: {run.get('kind', 'meeting')}",
        "tags: [meeting, auto]",
        "---",
        f"# Meeting record: {m['title']}\n",
        "> Full transcript of every message, written by code from `data/events/`. Don't edit.\n",
        "Back to [[Home]]" + (" · *(dry run)*" if run.get("dry_run") else "") + "\n",
    ]
    for e in m["events"]:
        fr, to = names.get(e["from"], e["from"]), names.get(e["to"], e["to"])
        lines += [
            f"## {e.get('seq', '')}. [[{page(e['from'])}|{fr}]] → [[{page(e['to'])}|{to}]] · {e['type']}"
            if e["from"] in STAFF and e["to"] in STAFF
            else f"## {e.get('seq', '')}. {fr} → {to} · {e['type']}",
            f"**{e.get('text', '')}**",
            "",
            (e.get("full") or "").strip(),
            "",
        ]
    p = ROOT / "Meetings" / f"{m['title']}.md"
    p.parent.mkdir(exist_ok=True)
    p.write_text("\n".join(lines) + "\n")


# ------------------------------------------------------------------ notebooks
def _load_nb(k: str) -> list[dict]:
    p = NOTES / f"{k}.json"
    return json.loads(p.read_text()) if p.exists() else []


def _save_nb(k: str, rows: list[dict]) -> None:
    NOTES.mkdir(parents=True, exist_ok=True)
    (NOTES / f"{k}.json").write_text(json.dumps(rows, indent=1))


def add_note(k: str, kind: str, text: str, where: str = "by hand", day: str | None = None) -> bool:
    kind = kind.upper()
    if kind not in KINDS:
        raise SystemExit(f"KIND must be one of {', '.join(KINDS)}")
    text = " ".join(text.split())[:200]
    rows = _load_nb(k)
    if any(r["text"].lower() == text.lower() for r in rows):
        return False
    rows.append({"date": day or C.today().isoformat(), "kind": kind, "text": text, "from": where})
    _save_nb(k, rows)
    return True


def harvest() -> int:
    """Copy NOTEBOOK: lines from every resident's real reports into their notebook (idempotent)."""
    n = 0
    for m in meetings():
        for e in m["events"]:
            full, k = e.get("full") or "", e.get("from")
            if k not in STAFF or "NOTEBOOK" not in full.upper():
                continue
            tail = re.split(r"(?im)^\s*\**\s*NOTEBOOK\s*\**\s*:?\s*$", full)[-1]
            for line in tail.splitlines():
                mt = re.match(rf"^\s*[-*]?\s*\**({'|'.join(KINDS)})\**\s*[:\-]\s*(.+)$", line.strip(), re.I)
                if mt:
                    n += add_note(
                        k, mt.group(1), mt.group(2), f"[[Meetings/{m['title']}|{m['title']}]]", m["run"].get("date")
                    )
    return n


# ------------------------------------------------------------------ track record
def _score(role: str) -> pd.DataFrame:
    p = C.DATA / "scorecard.csv"
    if not p.exists() or p.stat().st_size < 60:
        return pd.DataFrame()
    sc = pd.read_csv(p)
    return sc[sc.role == role]


def _model(agent: str | None) -> str:
    if not agent:
        return "the model you run Claude Code with"
    p = ROOT / ".claude" / "agents" / f"{agent}.md"
    m = re.search(r"(?m)^model:\s*(\S+)", p.read_text()) if p.exists() else None
    return m.group(1) if m else "default"


def person_note(k: str, ms: list[dict]) -> None:
    name, bld, role, agent = STAFF[k]
    sc, nb = _score(role), _load_nb(k)
    scored = sc[sc.outcome.isin(["right", "wrong"])] if len(sc) else sc
    right = int((scored.outcome == "right").sum()) if len(scored) else 0
    sent = [(m, e) for m in ms for e in m["events"] if e.get("from") == k]
    dept = {
        "cio": "fund-cio",
        "research": "fund-research",
        "quant": "fund-quant",
        "devil": "fund-devil",
        "risk": "fund-risk",
        "ops": "fund-opsdept",
    }[k]
    lines = [
        "---",
        "type: person",
        f"cssclasses: [{dept}]",
        f"role: {name}",
        f"building: {bld}",
        "tags: [person]",
        f"updated: {C.today().isoformat()}",
        "---",
        f"# {name}\n",
        AUTO,
        "",
        f"**Works at:** {bld} · **Model:** {_model(agent)} · **Instructions:** "
        + (f"`.claude/agents/{agent}.md`" if agent else "`CLAUDE.md` + `.claude/commands/`")
        + " · Back to [[Home]]\n",
        "## Track record (auto)",
        f"- Calls on record: **{len(sc)}** · scored: {len(scored)} · right: {right}"
        + (
            f" · hit rate **{right / len(scored):.0%}**"
            if len(scored)
            else " · hit rate: pending (scored after 20 trading days)"
        ),
    ]
    if len(sc):
        lines += ["", "| Date | Ticker | Call | Detail | Outcome |", "|---|---|---|---|---|"]
        lines += [
            f"| {r.date} | {r.ticker} | {r.call} | {str(r.detail).replace('|', '/')[:80]} | {r.outcome} |"
            for r in sc.tail(12)[::-1].itertuples()
        ]
    lines += [
        "",
        "## Notebook (written by the resident)",
        "*Ideas, lessons, mistakes and open questions this resident wants to remember. Newest first.*",
        "",
    ]
    lines += [
        f"- #{r['kind'].lower()} **{r['kind']}** ({r['date']}, {r['from']}): {r['text']}" for r in nb[::-1][:20]
    ] or ["- (empty so far)"]
    lines += ["", "## Work log (auto)", "*Last messages sent, with links to the full meeting record.*", ""]
    lines += [
        f"- {m['run'].get('date')} · [[Meetings/{m['title']}|{m['title']}]] · {e['type']} → {STAFF.get(e['to'], (e['to'],))[0]}: "
        f"{e.get('text', '')}"
        for m, e in sent[::-1][:10]
    ] or ["- (nothing yet)"]
    p = ROOT / f"{page(k)}.md"
    p.parent.mkdir(exist_ok=True)
    p.write_text("\n".join(lines) + "\n")


def build() -> None:
    harvest()
    ms = meetings()
    for m in ms:
        _meeting_note(m)
    for k in STAFF:
        person_note(k, ms)
    idx = [
        "---",
        "type: index",
        "cssclasses: [fund-person]",
        "tags: [people]",
        "---",
        "# The company\n",
        AUTO,
        "",
        "| Resident | Works at | Model | Calls | Notebook entries |",
        "|---|---|---|---|---|",
    ]
    for k, (name, bld, role, agent) in STAFF.items():
        idx.append(f"| [[{page(k)}|{name}]] | {bld} | {_model(agent)} | {len(_score(role))} | {len(_load_nb(k))} |")
    idx += ["", "## Meeting records"] + [f"- [[Meetings/{m['title']}|{m['title']}]]" for m in ms[::-1][:20]]
    (ROOT / "People" / "Company.md").write_text("\n".join(idx) + "\n")


# ------------------------------------------------------------------ boss lookups (compact, for briefings)
def show(k: str) -> str:
    name, bld, role, agent = STAFF[k]
    sc, nb = _score(role), _load_nb(k)
    scored = sc[sc.outcome.isin(["right", "wrong"])] if len(sc) else sc
    right = int((scored.outcome == "right").sum()) if len(scored) else 0
    ms = meetings()
    sent = [(m, e) for m in ms for e in m["events"] if e.get("from") == k][-3:]
    out = [
        f"{name} ({bld}, {_model(agent)}): {len(sc)} calls, {len(scored)} scored, {right} right"
        + (f" ({right / len(scored):.0%})" if len(scored) else "")
    ]
    out += [f"  call {r.date} {r.ticker} {r.call}: {str(r.detail)[:70]} [{r.outcome}]" for r in sc.tail(5).itertuples()]
    out += [f"  notebook {r['date']} {r['kind']}: {r['text']}" for r in nb[-5:]]
    out += [f"  said {m['title']} ({e['type']}): {e.get('text', '')}" for m, e in sent]
    out.append(f"  full file: {page(k)}.md")
    return "\n".join(out)


def ticker(t: str) -> str:
    t = t.upper()
    out = [f"EVERYTHING ON {t}"]
    p = C.DATA / "scorecard.csv"
    if p.exists() and p.stat().st_size > 60:
        sc = pd.read_csv(p)
        out += [
            f"  {r.date} {r.role}: {r.call} ({str(r.detail)[:60]}) [{r.outcome}]"
            for r in sc[sc.ticker == t].itertuples()
        ]
    for f, col in (
        ("trades.csv", "ticker"),
        ("pending_orders.csv", "ticker"),
        ("portfolio.csv", "ticker"),
        ("watchlist.csv", "ticker"),
    ):
        q = C.DATA / f
        if q.exists() and q.stat().st_size > 40:
            d = pd.read_csv(q)
            for r in d[d[col].astype(str) == t].to_dict("records"):
                out.append(f"  {f}: " + ", ".join(f"{k}={v}" for k, v in r.items() if str(v) not in ("nan", ""))[:200])
    for m in meetings():
        for e in m["events"]:
            if re.search(rf"\b{re.escape(t)}\b", (e.get("text") or "") + " " + (e.get("full") or "")):
                out.append(f"  {m['title']} {e['from']}→{e['to']} ({e['type']}): {e.get('text', '')}")
    for k in STAFF:
        out += [
            f"  notebook {STAFF[k][0]}: {r['kind']} {r['text']}"
            for r in _load_nb(k)
            if re.search(rf"\b{re.escape(t)}\b", r["text"])
        ]
    w = C.DATA / "scanner" / "latest.json"
    if w.exists():
        js = json.loads(w.read_text())
        out += [f"  wire {h['time'][:10]}: {h['title'][:90]}" for h in js.get("headlines", []) if h["ticker"] == t][:3]
        if t in (js.get("earnings_soon") or {}):
            out.append(f"  wire: earnings {js['earnings_soon'][t]}")
    sn = ROOT / "stocks" / f"{t}.md"
    out.append(f"  stock note: {'stocks/' + t + '.md' if sn.exists() else 'none'}")
    return "\n".join(out)


if __name__ == "__main__":
    a = sys.argv[1:] or ["build"]
    if a[0] == "build":
        build()
        print(f"People and meeting records rebuilt ({len(meetings())} meetings).")
    elif a[0] == "show" and len(a) > 1:
        print(show(who(" ".join(a[1:]))))
    elif a[0] == "ticker" and len(a) > 1:
        print(ticker(a[1]))
    elif a[0] == "note" and len(a) > 3:
        print("saved" if add_note(who(a[1]), a[2], " ".join(a[3:])) else "already in the notebook")
        if a[2].upper() in ("LESSON", "MISTAKE"):  # lessons are for everyone
            print(
                "Now add it as one line under 'Lessons learned' in CLAUDE.md (merge with a similar line if there is one)."
            )
    else:
        print(__doc__)
    sys.exit(0)
