"""Random characters for the Degens of Degen Alley: a look and a personality, rolled once when each Degen arrives.

Purely cosmetic (no effect on trading). Seeded by the Degen's number, so a Degen always looks the same.
The town (fund/town_template.html) draws the look and has him say the lines when he wanders around town.
"""

from __future__ import annotations

import random

FIRST = [
    "Vinnie",
    "Moon",
    "Lucky",
    "Rocco",
    "Sal",
    "Dex",
    "Ziggy",
    "Bones",
    "Rex",
    "Gus",
    "Tito",
    "Benny",
    "Ray",
    "Mickey",
    "Ozzy",
    "Frankie",
    "Lenny",
    "Skip",
    "Dusty",
    "Kip",
    "Nico",
    "Jojo",
    "Arturo",
    "Fitz",
]
NICK = [
    "the Whale",
    "Two-Candles",
    "Liquidation",
    "Diamond Hands",
    "the Dip",
    "Moonboy",
    "Margin Call",
    "No-Stop",
    "the Prophet",
    "Paper Hands",
    "the Wick",
    "Green Candle",
    "All-In",
    "the Bagholder",
    "Pump",
    "Funding Rate",
]
SKIN = ["#f1c9a5", "#e0ac83", "#c68a5e", "#a06a43", "#7a4b2c", "#5b3720"]
HAIR = {
    "young": ["#2b2018", "#e8c26a", "#c0392b", "#7a4bd6", "#1fb5a8", "#ff6fae"],
    "middle": ["#2b2018", "#5a3a22", "#8a6a4a", "#3b3b4a"],
    "old": ["#d9d9de", "#b8b8c0", "#f2f2f5"],
}
OUTFIT = ["#3b3b4a", "#2f6fdb", "#c0392b", "#2e8b57", "#8e44ad", "#d35400", "#16a085", "#f1c40f", "#555a70"]
STYLE = {
    "young": ["hood", "cap", "beanie", "mohawk", "headphones"],
    "middle": ["cap", "bald", "shades", "hood"],
    "old": ["bald", "hat", "glasses", "beard"],
}

LINES = {
    "crazy": [
        "THE CHARTS TALK TO ME",
        "BTC TO A MILLION",
        "SLEEP IS FOR STOP LOSSES",
        "I SAW A GREEN CANDLE IN MY DREAM",
        "SIR THIS IS A CASINO",
        "MY HORSE PICKS MY COINS",
        "LEVERAGE IS A LIFESTYLE",
        "WAGMI. MAYBE.",
        "THE MOON IS JUST A NUMBER",
        "I TRADE ON VIBES",
        "MY LUCKY SOCKS ARE A SIGNAL",
        "I ASKED A PIGEON. IT SAID BUY",
    ],
    "normal": [
        "JUST BUYING DIPS",
        "SET THE STOP, THEN BREATHE",
        "ONE TRADE AT A TIME",
        "RISK 1 TO MAKE 3",
        "NO SIGNAL, NO TRADE",
        "FEES ADD UP, MAN",
        "PATIENCE PAYS",
        "CASH IS A POSITION TOO",
        "BORING TRADES PAY RENT",
        "PLAN FIRST, THEN CLICK",
        "SMALL SIZE, GOOD SLEEP",
        "I WRITE DOWN EVERY TRADE",
    ],
    "nervous": [
        "IS IT DOWN AGAIN?",
        "I CHECKED 40 TIMES TODAY",
        "PLEASE HOLD THE STOP",
        "MY HANDS ARE SWEATY",
        "WHAT IF IT GOES TO ZERO",
        "DON'T TELL THE GUARD",
        "WAS THAT A WICK OR A GHOST?",
        "I ONLY LOOK WITH ONE EYE",
        "IS THAT CANDLE LOOKING AT ME?",
        "MAYBE I SHOULD HAVE BEEN A BAKER",
        "DO CHARTS SMELL FEAR?",
        "I NEED A SMALLER POSITION",
    ],
    "smug": [
        "I CALLED THAT",
        "AMATEURS, ALL OF YOU",
        "ASK ME FOR TIPS",
        "I DON'T LOSE, I LEARN",
        "YOUR FUND IS TOO SLOW",
        "WATCH AND LEARN",
        "AUTOGRAPHS LATER, PLEASE",
        "I WAS EARLY. NOT WRONG.",
        "MY MISTAKES ARE ADVANCED",
        "THE CHART COPIES ME",
        "GENIUS IS A LONELY TRADE",
        "YOU'RE WELCOME, MARKET",
    ],
    "zen": [
        "THE MARKET GIVES. THE MARKET TAKES.",
        "BREATHE IN, BUY THE DIP",
        "NO FEAR, NO GREED",
        "EVERY CANDLE CLOSES",
        "LET THE TRADE BREATHE",
        "A STOP IS A KIND OF PEACE",
        "I AM ONE WITH THE SPREAD",
        "THE WICK BENDS. SO DO I.",
        "RED AND GREEN ARE BOTH COLORS",
        "HOLD COINS LIGHTLY",
        "THE BEST CHART IS A SUNSET",
        "WAITING IS ALSO TRADING",
    ],
}
AGE_LINES = {
    "old": [
        "BACK IN MY DAY BTC WAS $5",
        "I SURVIVED 2018",
        "KIDS THESE DAYS AND THEIR 100X",
        "I USED TO DRAW CANDLES BY HAND",
        "MY KNEES CAN FEEL A CRASH",
        "I'VE SEEN THIS MOVIE BEFORE",
    ],
    "young": [
        "NO CAP, THIS DIP IS FREE MONEY",
        "MY GROUP CHAT SAYS SOL",
        "FIRST TIME? SAME",
        "I LEARNED THIS FROM A VIDEO",
        "WHAT'S A BEAR MARKET?",
        "MY MOM CALLS THIS A PHASE",
    ],
    "middle": [
        "ONE MORE TRADE THEN BED",
        "MY BACK HURTS. MY BAGS TOO.",
        "THIS BEATS MOWING THE LAWN",
        "I HAVE A SPREADSHEET FOR THIS",
        "MY KIDS THINK I'M A WIZARD",
        "RETIREMENT PLAN? YOU'RE IN IT",
    ],
}


def make(seed: int) -> dict:
    """A random Degen, the same every time for the same number."""
    r = random.Random(f"degen-{seed}")
    age = r.choice(["young", "young", "middle", "middle", "old"])
    vibe = r.choice(["crazy", "crazy", "normal", "normal", "nervous", "smug", "zen"])
    name = f'{r.choice(FIRST)} "{r.choice(NICK)}"'
    look = {
        "skin": r.choice(SKIN),
        "hair": r.choice(HAIR[age]),
        "top": r.choice(OUTFIT),
        "pants": r.choice(OUTFIT),
        "style": r.choice(STYLE[age]),
    }
    lines = r.sample(LINES[vibe], k=9) + r.sample(AGE_LINES[age], k=3)  # last draw: more lines never change the look
    return {"name": name, "age": age, "vibe": vibe, "look": look, "lines": lines}
