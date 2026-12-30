"""Off-duty chatter for Fund Town: short conversations between residents. Two kinds:
data talk (prices cache, books, watchlist, patrol, degen sandbox, The Wire's scanner), where every fact comes from data/,
and EVERGREEN banter, which states no numbers and nothing about the fund or the market right now, so it is never false.

Pairs are split so two conversations can run at once without anyone being in
two places: track A = research / quant / devil, track B = cio / ops.
The Risk Manager is on patrol and never chats.

Extra, agent-written lines can be added after a meeting in data/chatter_extra.json:
  [{"a": "research", "b": "quant", "place": "square", "lines": [["research", "..."], ["quant", "..."]]}]
Rules for extra lines: in character, at most 3 rows of 22 characters (the town's bubble), and any number must come
from that day's reports or data/. Places: square, alley, home:<resident>.

CLI: python -m fund.chatter     (prints what the town will say)
"""

from __future__ import annotations

import json
import random
import re
import sys
import textwrap

import numpy as np

from . import config as C
from . import data as D
from . import portfolio as P

TRACK_A, TRACK_B = {"research", "quant", "devil"}, {"cio", "ops"}


def _conv(a: str, b: str, place: str, *lines: str) -> dict:
    """One conversation: a speaks first, then they take turns."""
    return {"a": a, "b": b, "place": place, "lines": [[(a, b)[i % 2], t] for i, t in enumerate(lines)]}


def _rows(t: str) -> list[str]:
    """The rows of a speech bubble (same wrapping as wrapLine in the town: 22 characters, whole words)."""
    return textwrap.wrap(t, 22, break_long_words=False, break_on_hyphens=False)


SAYABLE = re.compile(r"[A-Z0-9 .,!?':$%+=()/&#-]+")  # what the town's pixel font can draw

EVERGREEN = [
    _conv(
        "research",
        "quant",
        "square",
        "I HAVE A SOURCE FOR THAT.",
        "YOU HAVE A SOURCE FOR LUNCH.",
        "SEVERAL. THEY AGREE ON SOUP.",
        "FINALLY, A CONSENSUS.",
    ),
    _conv(
        "research",
        "quant",
        "home:quant",
        "DO YOU EVER TRUST YOUR GUT?",
        "MY GUT HAS A SMALL SAMPLE SIZE.",
        "MINE HAS FOOTNOTES.",
        "OF COURSE IT DOES.",
    ),
    _conv(
        "quant",
        "research",
        "home:research",
        "YOUR DESK IS ALL PAPER.",
        "IT'S A FILING SYSTEM.",
        "IT'S A PILE.",
        "A PILE WITH CITATIONS.",
    ),
    _conv(
        "research",
        "quant",
        "square",
        "WHAT'S A GOOD STORY WORTH?",
        "NOTHING, UNTIL IT'S TESTED.",
        "AND AFTER IT'S TESTED?",
        "USUALLY LESS.",
    ),
    _conv(
        "research",
        "quant",
        "home:quant",
        "CAN YOU EXPLAIN YOUR CHART?",
        "THIS LINE IS THE DATA.",
        "AND THE OTHER LINE?",
        "THE DATA, BUT CALMER.",
    ),
    _conv(
        "quant",
        "research",
        "square",
        "WHAT DO YOU READ FOR FUN?",
        "ANNUAL REPORTS.",
        "AND TO FALL ASLEEP?",
        "THE SAME ONES. SLOWER.",
    ),
    _conv(
        "quant",
        "research",
        "home:research",
        "CAN I GET THAT IN A TABLE?",
        "IT'S A LOVELY PARAGRAPH.",
        "TABLES DON'T HAVE ADJECTIVES.",
        "FINE. A TABLE.",
    ),
    _conv(
        "research",
        "quant",
        "square",
        "CORRELATION IS A CLUE, RIGHT?",
        "SO ARE MUDDY SHOES.",
        "MEANING?",
        "CHECK WHO ELSE WAS OUT IN THE RAIN.",
    ),
    _conv(
        "research",
        "quant",
        "home:quant",
        "WHAT'S YOUR FAVORITE NUMBER?",
        "ANY NUMBER WITH ERROR BARS.",
        "THAT'S NOT A NUMBER.",
        "NOW YOU'RE GETTING IT.",
    ),
    _conv(
        "research",
        "devil",
        "home:devil",
        "I BROUGHT YOU A BULL CASE.",
        "LEAVE IT BY THE SHREDDER.",
        "YOU HAVEN'T READ IT.",
        "NEITHER HAS THE BEAR.",
    ),
    _conv(
        "research",
        "devil",
        "square",
        "WHY DO YOU ALWAYS DISAGREE?",
        "I DON'T.",
        "YOU JUST DID.",
        "SEE HOW USEFUL IT IS?",
    ),
    _conv(
        "devil",
        "research",
        "home:research",
        "WHO WROTE THIS SOURCE?",
        "THE COMPANY.",
        "ABOUT THE COMPANY?",
        "I'LL FIND ANOTHER ONE.",
    ),
    _conv(
        "devil",
        "research",
        "square",
        "WHAT WOULD PROVE YOU WRONG?",
        "I ALWAYS WRITE THAT AT THE TOP.",
        "ABOVE THE GOOD PART?",
        "YOU TRAINED ME WELL.",
    ),
    _conv(
        "research",
        "devil",
        "home:devil",
        "DO YOU LIKE ANYTHING?",
        "EXITS.",
        "AS IN DOORS?",
        "AS IN PLANNED IN ADVANCE.",
    ),
    _conv(
        "research",
        "devil",
        "square",
        "EVERYONE LOVES A COMEBACK STORY.",
        "ESPECIALLY WHOEVER IS SELLING IT.",
        "THAT'S CYNICAL.",
        "THAT'S A FREE SAMPLE.",
    ),
    _conv(
        "devil",
        "research",
        "home:research",
        "DID YOU DRAW HEARTS IN THE MARGIN?",
        "THOSE ARE ANNOTATIONS.",
        "NEVER FALL FOR A TICKER.",
        "FINE. I'LL SWITCH TO STARS.",
    ),
    _conv(
        "research", "devil", "square", "I MADE A PROS AND CONS LIST.", "I MADE IT LONGER.", "THE PROS?", "GUESS AGAIN."
    ),
    _conv(
        "devil",
        "quant",
        "home:quant",
        "YOUR MODEL ASSUMES A LOT.",
        "IT LISTS EVERY ASSUMPTION.",
        "SO IT CONFESSES.",
        "IN ORDER OF SIZE.",
    ),
    _conv(
        "devil",
        "quant",
        "square",
        "WHAT IF A TEST JUST GOT LUCKY?",
        "THEN IT FAILS ON NEW DATA.",
        "AND IF IT PASSES?",
        "THEN YOU BUY THE COFFEE.",
    ),
    _conv(
        "quant",
        "devil",
        "home:devil",
        "DO YOU EVER RUN OUT OF DOUBTS?",
        "I DOUBT IT.",
        "I WALKED INTO THAT.",
        "WITH CONFIDENCE, TOO.",
    ),
    _conv(
        "quant",
        "devil",
        "square",
        "I COULD SCORE YOUR PREDICTIONS.",
        "I PREDICT YOU WILL.",
        "THAT ONE COUNTS.",
        "THEN I'M OFF TO A GOOD START.",
    ),
    _conv(
        "devil",
        "quant",
        "home:quant",
        "A BACKTEST IS JUST A DIARY.",
        "A DIARY WITH FEES INCLUDED.",
        "HOW ROMANTIC.",
        "I LEFT OUT THE POETRY.",
    ),
    _conv(
        "devil",
        "quant",
        "square",
        "BE HONEST. IS IT ALL NOISE?",
        "MOST OF IT.",
        "AND THE REST?",
        "NOISE WITH BETTER MANNERS.",
    ),
    _conv(
        "quant",
        "devil",
        "home:devil",
        "TELL ME THE WORST CASE.",
        "HOW LONG DO YOU HAVE?",
        "JUST THE TYPICAL WORST CASE.",
        "SPOKEN LIKE A FRIEND.",
    ),
    _conv("cio", "ops", "home:ops", "WHERE DO RECEIPTS GO?", "UNDER R.", "FOR RECEIPT?", "FOR RELAX, BOSS."),
    _conv("ops", "cio", "home:cio", "DO YOU WANT THE LONG VERSION?", "NO.", "THE SHORT VERSION?", "SHORTER."),
    _conv(
        "cio",
        "ops",
        "square",
        "DO WE NEED A MEETING FOR THAT?",
        "WE COULD SEND A NOTE.",
        "DO WE NEED THE NOTE?",
        "I'LL FILE THE SILENCE.",
    ),
    _conv(
        "cio",
        "ops",
        "home:ops",
        "WHY DO YOU KEEP SPARE COPIES?",
        "IN CASE WE LOSE THE ORIGINAL.",
        "AND THE COPY OF THE COPY?",
        "THE COPY GETS LONELY.",
    ),
    _conv(
        "ops",
        "cio",
        "square",
        "IT ISN'T A TRADE UNTIL IT'S WRITTEN DOWN.",
        "AND IF YOU LOSE THE PEN?",
        "I KEEP A PEN LEDGER.",
        "OF COURSE YOU DO.",
    ),
    _conv(
        "cio",
        "ops",
        "home:cio",
        "KNOW THE HARDEST ORDER TO GIVE?",
        "A BIG ONE IN A THIN MARKET?",
        "DO NOTHING.",
        "I'LL ADD IT TO THE FORM.",
    ),
    _conv(
        "ops",
        "cio",
        "alley",
        "DO WE HAVE TO WALK THIS WAY?",
        "IT'S GOOD TO SEE WHAT RISK LOOKS LIKE.",
        "IT LOOKS LIKE IT NEEDS A NAP.",
        "THEN WALK QUIETLY.",
    ),
    _conv(
        "cio",
        "ops",
        "alley",
        "WHAT DO GAMBLERS KEEP BACK HERE?",
        "HOPES, MOSTLY.",
        "ANY PAPERWORK?",
        "NOT A SINGLE FORM. I CHECKED.",
    ),
    _conv(
        "cio",
        "ops",
        "home:cio",
        "WHY ARE MY FOLDERS ALL RED?",
        "RED MEANS URGENT.",
        "NOT EVERYTHING IS URGENT.",
        "I'LL NEED THAT IN WRITING.",
    ),
    _conv(
        "cio",
        "ops",
        "square",
        "WHAT DO YOU DO TO RELAX?",
        "I RECONCILE THINGS.",
        "SUCH AS?",
        "SOCKS. LEDGERS. OLD FRIENDS.",
    ),
    _conv(
        "cio",
        "ops",
        "home:ops",
        "IS THERE A FORM FOR THAT?",
        "THERE'S A FORM TO ASK FOR THE FORM.",
        "CUT ONE OF THEM.",
        "I'LL FETCH THE CUTTING FORM.",
    ),
    _conv(
        "ops",
        "cio",
        "square",
        "HOW DO YOU DECIDE SO FAST?",
        "I READ THE RULES FIRST.",
        "AND THEN?",
        "THEN THERE'S NOT MUCH LEFT.",
    ),
    _conv(
        "cio",
        "ops",
        "home:ops",
        "DO THE PENNIES REALLY MATTER?",
        "EVERY DOLLAR USED TO BE PENNIES.",
        "YOU REHEARSED THAT.",
        "NIGHTLY.",
    ),
    _conv(
        "cio",
        "ops",
        "square",
        "GOOD BOOKKEEPING IS BORING.",
        "THEN I'M THRILLINGLY BORING.",
        "THAT WAS A COMPLIMENT.",
        "FILED UNDER C.",
    ),
    _conv(
        "ops",
        "cio",
        "home:cio",
        "SHOULD I EVER ROUND A NUMBER?",
        "ONLY IF YOU WANT AN ARGUMENT.",
        "TO THE CENT, THEN.",
        "GOOD ANSWER.",
    ),
    _conv(
        "cio",
        "ops",
        "home:cio",
        "ALWAYS GIVE ME BAD NEWS FIRST.",
        "AND THE GOOD NEWS?",
        "IT CAN WAIT. IT'S GOOD.",
        "I'LL SORT THE TRAY THAT WAY.",
    ),
]


def _trend(t: str):
    df = D.load(t)
    if df is None or len(df) < C.SMA_SLOW:
        return None
    a = D.adjusted(df)["Close"]
    s50, s200 = a.rolling(C.SMA_FAST).mean().iloc[-1], a.rolling(C.SMA_SLOW).mean().iloc[-1]
    vol = a.pct_change().iloc[-252:].std() * np.sqrt(252)
    return {"gap": (s50 / s200 - 1) * 100, "vs200": (a.iloc[-1] / s200 - 1) * 100, "vol": vol * 100}


def _degen_line() -> str | None:
    p = C.DATA / "degen" / "state.json"
    if not p.exists():
        return None
    st = json.loads(p.read_text())
    if st["status"] == "REKT":
        return "REKT. LIQUIDATED."
    if st.get("status") == "BROKE":
        return "BROKE. OUT OF CASH."
    if st.get("status") == "AWAITING_PICK" and st.get("vacant_reason") == "jailed":
        return "IN JAIL. THE ALLEY IS EMPTY."
    if st.get("status") == "AWAITING_PICK":
        return "DEAD, WAITING FOR A NEW PLAN"
    ps = list(st.get("positions", {}))
    if ps:
        return "LONG " + "+".join(c.split("-")[0] for c in ps)
    if st.get("order") and st["order"].get("target"):
        return f"APING {st['order']['target'].split('-')[0]} {st['lev']:.0f}X"
    return "ALL CASH. FOR NOW."


def _vs(pct: float, what: str) -> str:
    """'5.0% ABOVE ITS 200-DAY', 'RIGHT AT ITS 200-DAY' or '3.0% BELOW ITS 200-DAY'."""
    return f"RIGHT AT {what}" if abs(pct) < 0.05 else f"{abs(pct):.1f}% {'ABOVE' if pct > 0 else 'BELOW'} {what}"


def _headline(title: str) -> str | None:
    """A headline as the town can show it, or None: a cut headline can say the opposite of the real one."""
    t = " ".join(title.upper().translate(str.maketrans("\u2018\u2019\u2013\u2014", "''--")).split())
    rows = _rows(t)
    return t if SAYABLE.fullmatch(t) and len(rows) <= 3 and max(map(len, rows)) <= 22 else None


def _wire_talk() -> list[dict]:
    """Conversations about what The Wire (the scanner) brought in. Every fact comes from data/scanner/latest.json."""
    p = C.DATA / "scanner" / "latest.json"
    if not p.exists():
        return []
    w = json.loads(p.read_text())
    out = []
    heads = [(h["ticker"], t) for h in w.get("headlines") or [] if (t := _headline(h["title"]))]
    if heads:
        tk, title = random.choice(heads)
        out.append(
            random.choice(
                [
                    _conv(
                        "quant",
                        "research",
                        "home:research",
                        f"WHAT'S THE WIRE GOT ON {tk}?",
                        title,
                        "A HEADLINE ISN'T DATA.",
                        "FAIR. THE LINK IS IN THE NOTES.",
                    ),
                    _conv(
                        "research",
                        "quant",
                        "square",
                        f"I SAVED A HEADLINE ABOUT {tk}.",
                        "READ IT TO ME.",
                        title,
                        "NOW FIND ME THE NUMBERS.",
                    ),
                ]
            )
        )
    today = D.us_today().isoformat()
    soon = sorted((d, t) for t, d in (w.get("earnings_soon") or {}).items() if d >= today)
    if soon:
        d, t = soon[0]
        out.append(
            random.choice(
                [
                    _conv(
                        "devil",
                        "research",
                        "square",
                        f"{t} EARNINGS: {d}.",
                        "I HAVE IT CIRCLED.",
                        "CIRCLE THE EXIT TOO.",
                        "ALREADY DID.",
                    ),
                    _conv(
                        "research",
                        "devil",
                        "home:devil",
                        f"{t} HAS EARNINGS ON {d}.",
                        "A COIN FLIP WITH A PRESS RELEASE.",
                        "SO WE DON'T GUESS.",
                        "NOW YOU SOUND LIKE ME.",
                    ),
                ]
            )
        )
    mk = w.get("macro") or {}
    if "^VIX" in mk and "^TNX" in mk:
        vix, tnx = mk["^VIX"]["last"], mk["^TNX"]["last"]
        fear = "HIGH FEAR" if vix > 25 else "LOW FEAR" if vix < 18 else "MIDDLING FEAR"
        out.append(
            random.choice(
                [
                    _conv(
                        "cio",
                        "ops",
                        "home:cio",
                        "WHAT DID THE LAST MACRO SWEEP SAY?",
                        f"VIX {vix:.1f}. 10-YEAR AT {tnx:.2f}%.",
                        f"{fear}. SAME RULES.",
                    ),
                    _conv(
                        "ops",
                        "cio",
                        "square",
                        f"LAST VIX ON FILE: {vix:.1f}.",
                        f"{fear}. AND THE 10-YEAR?",
                        f"{tnx:.2f}%.",
                        "NOTED. WE FOLLOW THE RULES.",
                    ),
                ]
            )
        )
    f4 = [f for f in w.get("recent_filings") or [] if f.get("form") == "4"]
    if f4:
        f = random.choice(f4)
        out.append(
            random.choice(
                [
                    _conv(
                        "devil",
                        "quant",
                        "home:devil",
                        f"{f['ticker']} INSIDER FILED A FORM 4 ON {f['date'][5:]}.",
                        "BUYING OR SELLING?",
                        "READ THE FILING, NOT THE RUMOR.",
                        "FOR ONCE, WE AGREE.",
                    ),
                    _conv(
                        "quant",
                        "devil",
                        "square",
                        f"THERE'S A FORM 4 ON {f['ticker']}, DATED {f['date'][5:]}.",
                        "INSIDERS HAVE BILLS TOO.",
                        "SO IT PROVES NOTHING?",
                        "NOT BY ITSELF.",
                    ),
                ]
            )
        )
    return out


def generate() -> list[dict]:
    pos, pend, cash = P.read(P.F_POS), P.read(P.F_PENDING), P.cash_state()["cash"]
    wl = P.read(P.F_WATCH)
    stocks = [t for t in pos.ticker if t != C.SLEEVE]
    buys = [t for t in pend[pend.side == "BUY"].ticker if t != C.SLEEVE] if not pend.empty else []
    out = list(EVERGREEN)

    if (own := stocks or buys) and (tr := _trend(focus := random.choice(own))):
        gap = _vs(tr["gap"], "THE 200-DAY")
        up = tr["gap"] > 0 and tr["vs200"] > 0
        out.append(
            random.choice(
                [
                    _conv(
                        "research",
                        "quant",
                        "home:quant",
                        f"ANY READ ON {focus}?",
                        f"THE 50-DAY IS {gap}.",
                        "SO IT'S AN UPTREND?",
                        "THE DATA SAYS YES." if up else "NOT A CLEAN ONE.",
                    ),
                    _conv(
                        "quant",
                        "research",
                        "square",
                        f"I CHECKED {focus}. 50-DAY: {gap}.",
                        "IN ENGLISH, PLEASE?",
                        "IT'S TRENDING UP." if up else "THE TREND IS SHAKY.",
                        "I'LL ADD A FOOTNOTE.",
                    ),
                ]
            )
        )
    if spy := _trend(C.BENCHMARK):
        at, up = _vs(spy["vs200"], "ITS 200-DAY"), spy["vs200"] > 0
        if not C.SLEEVE_TREND_GATE:
            rule = "THE SLEEVE STAYS ON EITHER WAY."
        else:
            rule = "IF THAT BREAKS, THE SLEEVE SELLS." if up else "SO THE SLEEVE STAYS OFF."
        out.append(
            random.choice(
                [
                    _conv(
                        "devil",
                        "quant",
                        "square",
                        "RALLIES END. ALWAYS." if up else "I SAID TRENDS END.",
                        f"{C.BENCHMARK} IS {at}.",
                        "AND WHAT DO WE DO ABOUT IT?",
                        rule,
                    ),
                    _conv(
                        "quant",
                        "devil",
                        "home:devil",
                        f"{C.BENCHMARK} IS {at}.",
                        "AND YOU FIND THAT COMFORTING?" if up else "FINALLY, A CHART I LIKE.",
                        rule,
                        "RULES. HOW DULL. HOW WISE.",
                    ),
                ]
            )
        )
    verdicts = [(r.ticker, str(r.verdict).upper()) for r in wl.itertuples()]
    vetoed = [t for t, v in verdicts if v.startswith("VETO")]
    if vetoed and (tv := _trend(v := random.choice(vetoed))):
        vol = f"{tv['vol']:.0f}% VOLATILITY"
        out.append(
            random.choice(
                [
                    _conv(
                        "research",
                        "devil",
                        "home:devil",
                        f"CAN WE TALK ABOUT {v}?",
                        f"{vol}. AND A VETO.",
                        "SO THAT'S A NO.",
                        "THAT'S A NO WITH A NUMBER.",
                    ),
                    _conv(
                        "devil",
                        "research",
                        "square",
                        f"{v} IS STILL ON THE VETO LIST.",
                        "I ONLY LOOKED AT THE CHART.",
                        f"DID YOU SEE THE {vol}?",
                        "FINE. BACK TO MY LIST.",
                    ),
                ]
            )
        )
    watching = [t for t, v in verdicts if v.startswith("WATCH")]
    if watching and (tw := _trend(w := random.choice(watching))):
        gap = _vs(tw["gap"], "THE 200-DAY")
        up = tw["gap"] > 0 and tw["vs200"] > 0
        out.append(
            random.choice(
                [
                    _conv(
                        "research",
                        "quant",
                        "square",
                        f"{w} IS ON MY WATCHLIST.",
                        f"ITS 50-DAY IS {gap}.",
                        "WORTH A PITCH?" if up else "SO NOT YET?",
                        "BRING A SOURCE." if up else "NOT ON THAT TREND.",
                    ),
                    _conv(
                        "quant",
                        "research",
                        "home:research",
                        f"WHY ARE YOU WATCHING {w}?",
                        "I HAVE A THESIS. DO YOU HAVE A NUMBER?",
                        f"50-DAY: {gap}.",
                        "THAT HELPS MY CASE." if up else "THAT DOESN'T HELP MY CASE.",
                    ),
                ]
            )
        )

    n = len(pend)
    queued = f"{n or 'NO'} ORDER{'S' if n != 1 else ''} QUEUED"
    out.append(
        random.choice(
            [
                _conv(
                    "cio",
                    "ops",
                    "home:ops",
                    "HOW ARE THE BOOKS?",
                    f"CASH ${cash:,.0f}. {queued}.",
                    "THEN FILL AT THE NEXT OPEN." if n else "THEN THERE'S NOTHING TO FILL.",
                ),
                _conv(
                    "ops",
                    "cio",
                    "home:cio",
                    f"CASH ON THE BOOKS: ${cash:,.0f}.",
                    "ANY ORDERS WAITING?",
                    f"{queued}.",
                    "CHECK THEM TWICE." if n else "NO ORDER IS A DECISION TOO.",
                ),
            ]
        )
    )
    if dl := _degen_line():
        if len(_rows(dl.split(".")[0])) > 1 and dl.startswith("LONG "):
            dl = f"LONG {dl.count('+') + 1} COINS"  # a long list of coins doesn't fit the bubble
        dl = dl.rstrip(".")
        out.append(
            random.choice(
                [
                    _conv(
                        "ops",
                        "cio",
                        "alley",
                        f"THE DEGEN IS {dl}.",
                        "NOT OUR MONEY. NOT OUR RULES.",
                        "I'LL KEEP IT OFF OUR BOOKS.",
                    ),
                    _conv(
                        "cio",
                        "ops",
                        "alley",
                        "WHAT'S THE WORD ON THE DEGEN?",
                        f"{dl}.",
                        "REMIND ME WHY WE HAVE RULES.",
                        "THAT'S WHY.",
                    ),
                ]
            )
        )
    pr = C.DATA / "patrol.json"
    if pr.exists():
        s = json.loads(pr.read_text())["summary"]
        found = f"{s['ok']} OK, {s['warn']} WARN, {s['alert']} ALERT."
        todo = (
            "FIX THE ALERTS FIRST."
            if s["alert"]
            else "LOOK INTO EVERY WARNING."
            if s["warn"]
            else "GOOD. KEEP IT THAT WAY."
        )
        out.append(
            random.choice(
                [
                    _conv("cio", "ops", "home:cio", "WHAT DID THE LAST PATROL FIND?", found, todo),
                    _conv("ops", "cio", "square", "I FILED THE LAST PATROL REPORT.", "AND?", found, todo),
                ]
            )
        )

    out += _wire_talk()

    extra = C.DATA / "chatter_extra.json"
    if extra.exists():
        for cv in json.loads(extra.read_text()):
            pair = {cv.get("a"), cv.get("b")}
            if (pair <= TRACK_A or pair <= TRACK_B) and len(pair) == 2:
                # pixel font is uppercase; a bubble has 3 rows, so anything longer ends at a whole word
                lines = [[w, " ".join(_rows(str(t).upper())[:3])] for w, t in cv["lines"]]
                out.append({**cv, "lines": lines})
    return out


if __name__ == "__main__":
    for cv in generate():
        print(f"\n[{cv['place']}] {cv['a']} + {cv['b']}")
        for w, t in cv["lines"]:
            print(f"  {w:>8}: {t}")
    sys.exit(0)
