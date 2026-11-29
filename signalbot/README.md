# signalbot: tech swing signals (local app)

Daily after-close scanner for 1-2 week swing trades in tech stocks.
Every stock is judged under three trading styles (config.PROFILES):

| Style        | Risk/trade | Market filter                                   | Setups used                                   | Target |
|--------------|-----------:|-------------------------------------------------|-----------------------------------------------|-------:|
| Conservative | 0.5%       | QQQ > 50 & 200-day, VIX < 20, < 5 distribution days, Minervini trend template | Holy Grail, Pullback, RSI2 (< 5) | 2R |
| Balanced     | 1%         | QQQ > 200-day, VIX <= 25                        | + Squeeze, 52w High, Breakout                 | 2R + 3 ATR trail |
| Aggressive   | 1.5%       | QQQ > 50 OR 200-day, VIX <= 30 (RSI2 bounces in risk-off at half size) | + NR7 | 3R + 3 ATR trail |

Setups (sources: Linda Raschke, John Carter, William O'Neil, Nicolas Darvas, Toby Crabel, Larry Connors, Mark Minervini, Chuck LeBeau):
- Holy Grail: ADX > 30, pullback touches 20 EMA, close above prior high.
- Pullback: dip to 20 EMA / RSI < 45 in an uptrend, close above prior high.
- Squeeze (TTM): Bollinger inside Keltner 4 of 6 days, then fires up with rising MACD histogram.
- 52w High: close above prior 52-week high on 1.4x volume.
- Breakout: close above 20-day high on 1.5x volume.
- NR7: narrowest range of 7 days (or inside day), then close above its high.
- RSI2: 2-day RSI < 10 above the 200-day; exit on a close above the 5-day MA.

Filters: earnings blackout, headline sentiment veto, liquidity, already held, score threshold.
Exits: ATR/swing-low stop, R-multiple target, breakeven at +1R, chandelier trail (highest high - 3 ATR),
10-day time stop (7 for RSI2), close below 50 EMA.

## Run it (Windows)

1. Install Python from python.org and tick "Add python.exe to PATH".
2. Double-click start.bat (Mac: start.command). The first run sets up and takes a minute.
3. The dashboard opens at http://localhost:8766. Leave the black window open; closing it stops the bot.

What the app does on its own (nothing runs on Claude):
- First start: 5-year backtest + scan (about 2 minutes). Weekdays at 4:40pm ET: the daily scan.
  The backtest re-runs once a week.
- Sunday 8pm -> Friday 8pm ET: live checks every 20 s. Alerts for stops, targets, +1R (raise stop),
  RSI(2) exits and buy setups forming. Alerts show on the page, as browser notifications, and on
  your phone if you put your ntfy topic in Settings.
- Positions: press "I bought this" on a BUY, "Set" to move a stop, "I sold" to remove it.
  Saved in positions.json on your computer.
- Updates: checks GitHub (UPDATE_SOURCE, MarcusAure3lius/signalbot) at start-up and every 30
  minutes. A new version is published by uploading the files with a higher number in VERSION.
  Your settings.json, positions.json and output/ are never touched by an update; the previous
  version is kept in backup/.

Command line (optional): python scan.py, python backtest.py, python export.py, python live.py --once

Change ACTIVE_PROFILE in config.py to pick which style drives the main "signal" column.

Positions: edit positions.json when you take a trade (profile + setup tell the bot which exit rules to use):
  {"ticker":"AAPL","entry":358.54,"shares":6,"stop":342.08,"initial_stop":342.08,"entry_date":"2026-11-30","profile":"balanced","setup":"Pullback"}
