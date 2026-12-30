"""The fund's rules in one place. Mirror of RULES.md: change both together.
Names, starting money and the time zone come from town.toml."""

import json
import math
import sys
import tomllib
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PRICES = DATA / "prices"


def _settings(path: Path) -> tuple[dict, ZoneInfo | None]:
    """town.toml, checked. A mistake in it stops the town with one plain sentence."""
    try:
        t = tomllib.loads(path.read_text(encoding="utf-8-sig"))  # -sig: Windows editors may add a byte-order mark
    except FileNotFoundError:
        sys.exit("town.toml is missing. Copy it back from the starter kit.")
    except ValueError as e:
        sys.exit(f'town.toml has a typing mistake: {e}. Text needs "quotes"; write money like 25000, without a comma.')
    if not isinstance(t.get("name"), str) or not t["name"].strip():
        sys.exit('town.toml: name must be text in quotes, like name = "My Town Capital"')
    for k in ("starting_capital", "degen_capital"):
        if type(t.get(k)) not in (int, float) or not 0 < t[k] < math.inf:
            sys.exit(f"town.toml: {k} must be a number above 0, like {k} = 1000")
    zone = t.get("timezone", "")
    try:
        return t, ZoneInfo(zone) if zone else None  # None = this computer's time zone
    except Exception:
        sys.exit(
            f'town.toml: timezone {zone!r} is unknown. Use a name like "Europe/London", or "" for this computer\'s.'
        )


def _booked(name: str, key: str, setting: float) -> float:
    """The starting money the books were opened with. town.toml only sets it for a new town."""
    try:
        return float(json.loads((DATA / name).read_text(encoding="utf-8"))[key])
    except (OSError, ValueError, KeyError, TypeError):
        return float(setting)


TOWN, TZ = _settings(ROOT / "town.toml")
NAME = TOWN["name"]
STARTING_CAPITAL = _booked("cash.json", "starting_capital", TOWN["starting_capital"])
DEGEN_CAPITAL = _booked("degen/state.json", "start", TOWN["degen_capital"])


def now() -> datetime:
    """The time in the town's time zone."""
    return datetime.now(TZ) if TZ else datetime.now().astimezone()


def today() -> date:
    return now().date()


USER_AGENT = "FundTownStarter/1.0 (open-source paper-trading kit)"  # sent to the free data sites

BENCHMARK = "SPY"

MAX_HOLDINGS = 8
MAX_POSITION_PCT = 0.20  # at cost
TRIM_POSITION_PCT = 0.25  # trim back to 20% if it drifts above this
MIN_CASH_PCT = 0.10
MAX_NEW_PER_WEEK = 3

RISK_PER_TRADE = 0.02  # 2% of equity between entry and stop
ATR_MULT = 4.0
ATR_LEN = 14
MIN_STOP_PCT = 0.20  # stop is the wider of 4xATR or 20%

SMA_FAST = 50
SMA_SLOW = 200

SLIPPAGE_BPS = 10  # per side
COMMISSION = 0.0

HISTORY_START = "2014-01-01"

SLEEVE = "SPY"  # idle cash goes here (only while SPY > its 200-day average if SLEEVE_TREND_GATE)
SLEEVE_TREND_GATE = False
SLEEVE_BAND = 0.05  # rebalance sleeve only if off target by > 5% of equity
