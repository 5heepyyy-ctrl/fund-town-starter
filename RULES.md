# The fund's rules

These are the starting rules. They are yours to change. The code reads the numbers from `fund/config.py`, so
**change this file and `fund/config.py` together**, then run `scripts/run.sh check`.

## 1. Paper money only
No broker, no real orders, no real account details. This rule never changes.

## 2. What the fund may buy
- Stocks in the S&P 500, bought to hold (long only). No short selling, options or borrowing.
- **Uptrend rule:** buy only when the price is above its 200-day average **and** its 50-day average is above its 200-day average.
- The daily screen ranks uptrending stocks by their 12-month price gain, leaving out the latest month. A stock
  that was stopped out in the last 14 days goes to the front if it is back in an uptrend.
- Missing or stale data means no trade.

## 3. Size
| Rule | Limit | In `config.py` |
|---|---|---|
| Stocks held at once (SPY sleeve not counted) | 8 | `MAX_HOLDINGS` |
| One stock, at cost | 20% of the fund | `MAX_POSITION_PCT` |
| Trim a stock back to 20% when it grows above | 25% of the fund | `TRIM_POSITION_PCT` |
| Cash always kept | 10% of the fund | `MIN_CASH_PCT` |
| New stocks per week | 3 | `MAX_NEW_PER_WEEK` |
| Money at risk per trade (entry price down to the stop) | 2% of the fund | `RISK_PER_TRADE` |

`fund.portfolio size TICKER` works out the number of shares. Nobody does it by hand. `fund.portfolio queue` refuses a stock buy that
breaks section 2 or the limits on stocks held, new stocks per week and risk. The 20% cap and the cash floor cut the order when it fills.

## 4. Selling
- Every stock has a stop from day one. It sits below the entry price by **4 × ATR (14 days) or 20%, whichever is further away**
  (`ATR_MULT`, `ATR_LEN`, `MIN_STOP_PCT`). ATR is the stock's average daily price range.
- The stop follows the highest close up. It never moves down.
- Stops are checked on closing prices. A close at or below the stop is sold at the next open. Nobody can block that sale.
- Any other sale needs a written reason.

## 5. The SPY sleeve
Money not in stocks and above the 10% cash floor sits in SPY, an S&P 500 fund. It is always on (`SLEEVE_TREND_GATE = False`) and
is rebalanced when it is more than 5% of the fund off target (`SLEEVE_BAND`), or when a stock purchase needs the money.

## 6. Fills and costs
Orders are decided after the close and fill at the next open. Each side pays 10 basis points (0.10%) of slippage and $0 commission
(`SLIPPAGE_BPS`, `COMMISSION`).

## 7. Who decides
- Quant, Devil's Advocate and Risk Manager review each idea independently.
- The Risk Manager's veto is final for that meeting. Otherwise the CIO decides. "No trade" is a good answer.
- Every decision is written down with its reason.

## 8. Changing the rules
A new trading rule is backtested first, after costs, on data it was not tuned on (the Crucible, `fund.research`). A pass means
"ready to decide". **You**, the owner of the town, approve it. The AI never changes a trading rule by itself.

## 9. How the fund is judged
Against SPY: return, Sharpe ratio (return for the bumpiness taken) and biggest fall from a peak. The strategy itself is judged once a
quarter, and only with at least 20 closed stock trades and a full quarter of history.

## The Degen (separate money, separate rules)
He is a program and is not part of the fund. His limits live in the code (`fund/degen.py`, `fund/degen_live.py`, `fund/degen_jail.py`).
- Paper crypto only: BTC, ETH, SOL, XRP and BNB, one fifth of his money each, with 1x to 5x leverage.
- He pays trading fees, slippage and funding, and a coin's slot can be wiped out.
- He must keep a win rate of at least 28% and average wins at least twice his average losses over his last 30 trades.
  He is reviewed every 25 closed trades.
- Off target: jail. There are 2 cells and probation lasts 5 days. Below 5% of his starting money ($50 by default) he is finished.
- When the alley is empty you pick the next plan (A, B, C or D) on his page, using the PIN in `data/degen/pin.txt`. If you don't pick,
  the recommended plan starts at the deadline.
