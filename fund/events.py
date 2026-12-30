"""Message log between the town's residents, replayed by the Fund Town dashboard.

data/events.json holds the LATEST run; every run is also archived to
data/events/YYYY-MM-DD.json. Text must be the residents' real output: `text` is a
short bubble summary (<= ~90 chars) and `full` is the report itself.

Residents: cio, research, quant, devil, risk, ops
Types:     assign (the CIO's morning orders), report (evening reports), brief (CIO asks), pitch, data, bear, veto, approve, decision, booking, note  -> delivered by the courier
           group, debate -> everyone rallies at the Town Square (use only when a real discussion is needed)

CLI:
  python -m fund.events start --meeting N [--dry-run] [--date YYYY-MM-DD]
  python -m fund.events add FROM TO TYPE "short text" [--full "..." | --full-file PATH]
  python -m fund.events show
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config as C

F_EVENTS = C.DATA / "events.json"
ARCHIVE = C.DATA / "events"
RESIDENTS = {"cio", "research", "quant", "devil", "risk", "ops"}
TYPES = {
    "brief",
    "pitch",
    "data",
    "bear",
    "veto",
    "approve",
    "decision",
    "booking",
    "note",
    "group",
    "debate",
    "assign",
    "report",
}


def load() -> dict:
    if F_EVENTS.exists():
        return json.loads(F_EVENTS.read_text())
    return {"run": None, "events": []}


def save(doc: dict) -> None:
    F_EVENTS.write_text(json.dumps(doc, indent=2))
    if doc.get("run"):
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        kind = doc["run"].get("kind", "meeting")
        (ARCHIVE / f"{doc['run']['date']}-{kind}.json").write_text(json.dumps(doc, indent=2))


def start(meeting: int, dry_run: bool, day: str | None = None, kind: str = "meeting") -> None:
    doc = {
        "run": {
            "date": day or C.today().isoformat(),
            "meeting": meeting,
            "dry_run": dry_run,
            "kind": kind,
            "started": C.now().replace(tzinfo=None).isoformat(timespec="seconds"),
        },
        "events": [],
    }
    save(doc)
    print(f"Started event log for meeting #{meeting} ({doc['run']['date']}).")


def add(
    frm: str, to: str, typ: str, text: str, full: str | None = None, time: str | None = "now", backfilled: bool = False
) -> None:
    if frm not in RESIDENTS or to not in RESIDENTS:
        raise SystemExit(f"from/to must be one of {sorted(RESIDENTS)}")
    if typ not in TYPES:
        raise SystemExit(f"type must be one of {sorted(TYPES)}")
    doc = load()
    if not doc.get("run"):
        raise SystemExit("No run started: run `python -m fund.events start --meeting N` first.")
    ev = {
        "seq": len(doc["events"]) + 1,
        "time": C.now().replace(tzinfo=None).isoformat(timespec="seconds") if time == "now" else time,
        "from": frm,
        "to": to,
        "type": typ,
        "text": text.strip(),
        "full": (full or text).strip(),
    }
    if backfilled:
        ev["backfilled"] = True
    doc["events"].append(ev)
    save(doc)
    print(f"#{ev['seq']} {frm} -> {to} [{typ}] {text[:70]}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="fund.events")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("--meeting", type=int, required=True)
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--date")
    s.add_argument("--kind", default="meeting", choices=["morning", "evening", "meeting", "weekly"])
    a = sub.add_parser("add")
    a.add_argument("frm")
    a.add_argument("to")
    a.add_argument("type")
    a.add_argument("text")
    a.add_argument("--full")
    a.add_argument("--full-file")
    sub.add_parser("show")
    x = ap.parse_args(argv)
    if x.cmd == "start":
        start(x.meeting, x.dry_run, x.date, x.kind)
    elif x.cmd == "add":
        full = x.full
        if x.full_file:
            p, base = Path(x.full_file).resolve(), (C.DATA / "events").resolve()
            if base not in p.parents:  # this text ends up on the town page
                raise SystemExit("--full-file must be inside data/events/")
            full = p.read_text(encoding="utf-8")
        add(x.frm, x.to, x.type, x.text, full)
    else:
        doc = load()
        print(json.dumps(doc["run"]))
        for e in doc["events"]:
            print(f"#{e['seq']} {e['from']:>8} -> {e['to']:<8} [{e['type']}] {e['text']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
