"""Degen Alley live page: a tiny web server (Python standard library only, no AI).

  GET  /            the live page, phone and desktop layouts (Reload pulls fresh numbers; desktop also auto-refreshes every 60 s)
  GET  /api/state   live state: equity at the latest 1-minute prices, position, strategy, his character,
                    the Bastion's jail, recent trades + analysis, the handbook, town events, A/B/C/D options
  GET  /jail         the Bastion's jail: every jailed Degen, his money, trades and probation countdown (/api/jail)
  GET  /town         Fund Town (dashboard/index.html); its Reload button POSTs /api/town/rebuild
  POST /api/town/rebuild   rebuild the town from data/ (plain Python, at most once per 15 s)
  POST /api/pick    {"label": "A"|"B"|"C"|"D", "pin": "......"}  your pick (PIN-protected)

The PIN is made on the first run and kept in data/degen/pin.txt (git ignores it). Reading is open; picking needs the PIN.
Only this computer can connect (127.0.0.1), and other websites open in your browser are refused (Host and Origin checks).

CLI: python -m fund.degen_web [port]     (default 8787, bound to 127.0.0.1)
"""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pandas as pd

from . import degen as DG
from . import degen_lab as LAB
from . import degen_live as L

PIN_FILE = DG.DIR / "pin.txt"
PAGE = Path(__file__).with_name("degen_page.html")
JAIL_PAGE = Path(__file__).with_name("jail_page.html")
ROOT = Path(__file__).resolve().parent.parent
TOWN = ROOT / "dashboard" / "index.html"
_town = {"t": 0.0}
_lock = threading.Lock()
_px_cache = {"t": 0.0, "px": {}}
_bad = []  # timestamps of wrong PINs (rate limit)


def pin() -> str:
    if not PIN_FILE.exists():
        PIN_FILE.parent.mkdir(parents=True, exist_ok=True)
        PIN_FILE.touch(mode=0o600)
        PIN_FILE.write_text(f"{secrets.randbelow(10**6):06d}")
    return PIN_FILE.read_text().strip()


def live_px() -> dict:
    if time.time() - _px_cache["t"] > 15:  # at most one price pull per 15 s
        try:
            _px_cache["px"] = L.live_prices()
            _px_cache["t"] = time.time()
        except Exception:
            pass
    return _px_cache["px"]


def _csv(p: Path) -> list:
    return json.loads(pd.read_csv(p).to_json(orient="records")) if p.exists() and p.stat().st_size > 40 else []


def state() -> dict:
    st, strat, px = L.load(), DG.strategy(), live_px()
    eq = L.equity(st, px) if (px and all(c in px for c in st["positions"])) else None
    positions = []
    for c, p in st["positions"].items():
        if px.get(c):
            val = L.pos_value(p, px[c])
            positions.append(
                {
                    "coin": c[:-4],
                    "lev": p["lev"],
                    "entry": p["entry"],
                    "price": px[c],
                    "move": px[c] / p["entry"] - 1,
                    "pnl": val - p["collateral"],
                    "value": val,
                    "opened": p["opened"],
                    "liq_price": p["entry"] * (1 - (1 - L.MAINT) / p["lev"]),
                }
            )
    from . import degen_jail as JAIL

    nav = [r for r in _csv(L.F_NAV) if r.get("life") == st["life"]]  # his own equity rows only
    btc_hold = (L.START * px["BTC-USD"] / st["btc_base"]) if px.get("BTC-USD") and st.get("btc_base") else None
    opts = json.loads(LAB.F_OPTIONS.read_text()) if LAB.F_OPTIONS.exists() else None
    if opts and opts.get("picked"):
        opts = None
    return {
        "now": L.now_utc().isoformat(timespec="seconds") + "Z",
        "status": st["status"] if L.F_STATE.exists() else "NOT STARTED",
        "life": st["life"],
        "persona": st.get("persona"),
        "vacant_reason": st.get("vacant_reason"),
        "jail": JAIL.summary(px),
        "jail_cells": JAIL.CELLS,
        "events": JAIL.events()[-8:][::-1],
        "equity": eq,
        "start": L.START,
        "btc_hold": btc_hold,
        "cash": st["cash"],
        "positions": positions,
        "slots": L.SLOTS,
        "strategy": strat,
        "fees": st["fees_paid"],
        "funding": st["funding_paid"],
        "reloads": len(st.get("reloads", [])),
        "last_tick": nav[-1]["time"] if nav else None,
        "prices": {k[:-4]: v for k, v in px.items()},
        "trades": _csv(L.F_TRADES)[-8:][::-1],
        "notes": (
            [n for n in json.loads(LAB.F_NOTES.read_text()) if n.get("life") == st["life"]][-5:][::-1]
            if LAB.F_NOTES.exists()
            else []
        ),  # his own trades; earlier Degens are in the handbook
        "lives": (json.loads(L.F_LIVES.read_text())[-8:][::-1] if L.F_LIVES.exists() else []),
        "equity_curve": [[r["time"], r["equity"]] for r in nav[-168:]],
        "options": opts,
        "health": json.loads(L.F_HEALTH.read_text()) if L.F_HEALTH.exists() else None,
    }


def jail_state() -> dict:
    """The jail page: every cell with live equity, positions, trades, equity curve and how probation is going."""
    from . import degen_jail as JAIL

    px, st = live_px(), L.load()
    trades, nav = _csv(L.F_TRADES), _csv(JAIL.F_JAIL_NAV)
    out = []
    for c in JAIL.summary(px):
        raw = next((x for x in JAIL.cells() if x["life"] == c["life"]), {"positions": {}, "cash": 0})
        pos = [
            {
                "coin": k[:-4],
                "lev": p["lev"],
                "entry": p["entry"],
                "price": px.get(k),
                "move": px[k] / p["entry"] - 1 if px.get(k) else None,
                "pnl": (L.pos_value(p, px[k]) - p["collateral"]) if px.get(k) else None,
            }
            for k, p in raw["positions"].items()
        ]
        out.append(
            {
                **c,
                "cash": raw["cash"],
                "positions": pos,
                "alley_since": JAIL.alley_return_since(st, c["jailed_at"]),
                "trades": [t for t in trades if t.get("life") == c["life"]][-8:][::-1],
                "curve": [[r["time"], r["equity"]] for r in nav if r.get("life") == c["life"]][-168:],
            }
        )
    return {
        "now": L.now_utc().isoformat(timespec="seconds") + "Z",
        "cells": out,
        "capacity": JAIL.CELLS,
        "probation_days": JAIL.PROBATION_DAYS,
        "alley": {
            "life": st["life"],
            "name": (st.get("persona") or {}).get("name"),
            "status": st["status"] if L.F_STATE.exists() else "NOT STARTED",
        },
        "events": [e for e in JAIL.events() if e["kind"] in ("jail", "expel", "release", "swap")][-6:][::-1],
    }


def rebuild_town() -> bool:
    """Run fund.dashboard (no AI). Skipped if it ran in the last 15 s."""
    with _lock:
        if time.time() - _town["t"] < 15 and TOWN.exists():
            return True
        try:
            r = subprocess.run([sys.executable, "-m", "fund.dashboard"], cwd=ROOT, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            return False
        _town["t"] = time.time()
        return r.returncode == 0


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass

    def _ours(self) -> bool:
        """False for a request another website sent: a foreign Host (DNS tricks) or a foreign Origin (its forms and scripts)."""
        host, origin = self.headers.get("Host", ""), self.headers.get("Origin")
        return host.rsplit(":", 1)[0] in ("127.0.0.1", "localhost") and origin in (None, f"http://{host}")

    def do_GET(self):
        if not self._ours():
            return self._send(403, json.dumps({"error": "open this page as http://127.0.0.1"}))
        if self.path.split("?")[0] in ("/", "/index.html"):
            return self._send(200, PAGE.read_text(encoding="utf-8"), "text/html")
        if self.path.split("?")[0] in ("/town", "/town/"):
            if not TOWN.exists() and not rebuild_town():
                return self._send(500, "The town could not be built. Run: python -m fund.dashboard", "text/plain")
            return self._send(200, TOWN.read_bytes(), "text/html")
        if self.path.split("?")[0] in ("/jail", "/jail/"):
            return self._send(200, JAIL_PAGE.read_text(encoding="utf-8"), "text/html")
        if self.path.startswith("/api/jail"):
            try:
                return self._send(200, json.dumps(jail_state(), default=str))
            except Exception as e:
                return self._send(500, json.dumps({"error": str(e)}))
        if self.path.startswith("/api/state"):
            try:
                return self._send(200, json.dumps(state(), default=str))
            except Exception as e:
                return self._send(500, json.dumps({"error": str(e)}))
        self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        if not self._ours():
            return self._send(403, json.dumps({"error": "refused: this request came from another website"}))
        if self.path == "/api/town/rebuild":
            ok = rebuild_town()
            return self._send(200 if ok else 500, json.dumps({"ok": ok}))
        if self.path != "/api/pick":
            return self._send(404, json.dumps({"error": "not found"}))
        now = time.time()
        _bad[:] = [t for t in _bad if now - t < 3600]
        if len(_bad) >= 5:
            return self._send(429, json.dumps({"error": "too many wrong PINs; try again in an hour"}))
        try:
            n = int(self.headers.get("Content-Length", 0) or 0)
            req = dict(json.loads(self.rfile.read(max(0, min(n, 2000))) or b"{}"))
        except Exception:
            return self._send(400, json.dumps({"error": "bad request"}))
        if not secrets.compare_digest(str(req.get("pin", "")).encode(), pin().encode()):
            _bad.append(now)
            return self._send(403, json.dumps({"error": "wrong PIN"}))
        label = str(req.get("label", "")).upper()
        if label not in ("A", "B", "C", "D"):
            return self._send(400, json.dumps({"error": "label must be A, B, C or D"}))
        with _lock:
            try:
                opt = L.apply_pick(label, "you (Degen page)")
            except Exception as e:
                return self._send(409, json.dumps({"error": str(e)}))
        self._send(200, json.dumps({"ok": True, "picked": label, "strategy": opt["strategy"]}))


def main(argv):
    port = int(argv[0]) if argv else 8787
    pin()
    ThreadingHTTPServer.allow_reuse_address = sys.platform != "win32"  # on Windows it lets two servers share one port
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    except OSError:
        print(f"Port {port} is taken. Is your town already running? Look at http://127.0.0.1:{port}/town")
        return 1
    print(
        f"Your town: http://127.0.0.1:{port}/town   the Degen: http://127.0.0.1:{port}   (stop with Ctrl+C)", flush=True
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
