# signalbot: tech swing signals (local app)

Watches 24 tech names plus SPY, QQQ, TQQQ and SQQQ, **grouped by sector**: Index ETFs, Big Tech,
Semiconductors, Software & Cloud, Consumer Tech. Each stock is a colored card:
blue = strong buy, green = buy, purple = short, yellow = watching, red = don't trade.
A 🔥 flame flickers on any ticker that's hot on social media right now.

Every card shows: price and day change, RSI, next earnings date (yellow inside 14 days, red inside 5),
quality score, a 3-month mini chart, and **every reason it isn't a trade**, in plain English with the
actual numbers. Card prices update live during the day. Click the ticker or CHART for a live chart pulled from Yahoo Finance
(1D and 5D intraday candles with VWAP, 3M and 1Y daily candles incl. today's), refreshing every 20 s, plus an
"Open on TradingView" button. candles, 20/50/200-day averages, volume,
RSI, past earnings (with EPS surprise), and the entry / stop / target lines, plus a technical read,
analyst view, fundamentals, social buzz and headlines.

## Long, short or both (v6)
The LONG / SHORT / BOTH switch at the top picks which signals you see (no re-scan needed).
Shorts are the mirror image of the long setups, in a downtrend, and only while QQQ is below BOTH its
50 and 200-day averages. 5-year test: shorting these tech stocks roughly broke even at best, while
looser short rules lost a lot (worst drop 70-97%), so the short side is deliberately strict.
TQQQ and SQQQ are never shorted. Shorting needs a margin account, has borrow fees, and losses are
unlimited if the price keeps rising.

## Holding period
Every signal is a swing trade: about 1 to 3 weeks, then out (Aggressive: up to 2 weeks, Ultra: up to 1 week). Each comes with a
sell-by date. A 15-trading-day max hold tested better than 10 or 20 days for Conservative and Balanced.
Conservative and Balanced skip trades with earnings inside the hold; the others sell before earnings.
Analyst 12-month targets are shown as background only.

## Day trades (DAY TRADE tab, v10)
One intraday method, the one that held up in testing: the **gap-down rebound**. A watchlist stock in an
uptrend (yesterday's close above its 50-day average) opens 3.5%+ below yesterday's close, trades under VWAP,
then a 5-minute candle closes back above VWAP between 9:45 and 11:30: buy. Stop just under the day's low,
target = yesterday's close (gap fill), otherwise sell at 3:55pm. Typical hold about 4 hours, about 1-2 a week.
Tested: last 60 days on 5-minute bars (19 trades, 63% won, +0.38R avg) and 2 years on hourly bars
(104 trades, 52% won, +0.07R avg, positive in both years). Dropped after testing: gap-and-go, the 5-minute
opening range breakout, and the same rebound on more volatile names. Alerts: DAY WATCH when a stock gaps
down, DAY TRADE when it reclaims VWAP. Accounts under $25k: the tab counts day trades (3 per 5 business days).

## Modes
| Style        | Risk/trade | Market filter (long)                            | Setups used                                   | Target |
|--------------|-----------:|-------------------------------------------------|-----------------------------------------------|-------:|
| Conservative | 0.5%       | QQQ > 50 & 200-day, VIX < 20, < 5 distribution days, Minervini trend template | Holy Grail, Pullback, RSI2 (< 5) | 2R, max 3 weeks |
| Balanced     | 1%         | QQQ > 200-day, VIX <= 25                        | + Squeeze, 52w High, Breakout                 | 2R + 3 ATR trail |
| Aggressive   | 1.5%       | QQQ > 50 OR 200-day, VIX <= 30                  | + NR7                                         | 3R + 3 ATR trail |
| Ultra        | 1%         | ignores it (+5% scalps, 3% stop, out in 5 days) | all                                           | +5% |

Long setups (Linda Raschke, John Carter, William O'Neil, Nicolas Darvas, Toby Crabel, Larry Connors,
Mark Minervini, Chuck LeBeau): Holy Grail, Pullback, TTM Squeeze, 52w High, Breakout, NR7, RSI2.
Short setups: Bear Grail, Bear Pullback, Squeeze Down, 52w Low, Breakdown.

## Analysis layer (live data only, not in the backtest)
- Analyst consensus, average price target, revenue/earnings growth, forward P/E, short interest (Yahoo).
  Buys are blocked when analysts rate a stock Underperform/Sell; shorts are blocked when they rate it
  Strong Buy with a 25%+ upside target.
- Headline sentiment (Yahoo news, VADER + finance words). Earnings inside the hold window block a trade.
- Social buzz: Reddit mentions (ApeWisdom) and StockTwits trending. Hot = 25+ mentions that jumped
  1.5x in a day, a top-10 most-mentioned ticker, or trending on StockTwits. Information only.

## Run it (Windows)
1. Install Python from python.org and tick "Add python.exe to PATH".
2. Double-click start.bat (Mac: start.command). The first run sets up and takes a minute.
3. The dashboard opens at http://localhost:8766. Leave the black window open; closing it stops the bot.

What the app does on its own (nothing runs on Claude):
- First start (or first start after an update to v6): 5-year backtest of both sides + scan (about 3 minutes).
  Weekdays at 4:40pm ET: the daily scan. The backtest re-runs once a week.
- Sunday 8pm -> Friday 8pm ET: live checks every 20 s. Alerts for stops, targets, +1R (move stop),
  RSI(2) exits and setups forming, for the side(s) you picked.
- Positions: press "I bought this" / "I shorted this" on a signal, "Set" to move a stop, "I sold" /
  "I covered" to remove it. Saved in positions.json on your computer.
- Updates: checks GitHub (UPDATE_SOURCE, MarcusAure3lius/signalbot) at start-up, every 2 minutes,
  and whenever you come back to the dashboard tab. A yellow UPDATE button appears; one click installs it. A new version is published by uploading the files with a higher number in VERSION.
  Your settings.json, positions.json and output/ are never touched by an update; the previous
  version is kept in backup/.

Command line (optional): python scan.py, python backtest.py, python export.py, python live.py --once --direction both

The bot never places trades.
