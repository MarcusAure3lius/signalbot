"""Signal bot settings. Change these to fit your account and style."""

# ---- Watchlist, grouped by sector (the dashboard shows one section per group) ----
GROUPS = {
    "Index ETFs":       ["SPY", "QQQ", "TQQQ", "SQQQ"],          # TQQQ/SQQQ are 3x daily ETFs
    "Big Tech":         ["AAPL", "MSFT", "GOOGL", "AMZN", "META"],
    "Semiconductors":   ["NVDA", "AVGO", "AMD", "TSM", "MU", "QCOM", "AMAT"],
    "Software & Cloud": ["ORCL", "CRM", "ADBE", "PLTR", "NOW", "CRWD"],
    "Consumer Tech":    ["TSLA", "NFLX"],
}
WATCHLIST = [t for g in GROUPS.values() for t in g]
GROUP_OF = {t: g for g, ts in GROUPS.items() for t in ts}
INVERSE = {"SQQQ"}          # rises when the Nasdaq falls: bought when the market filter is risk-OFF
LEVERAGED = {"TQQQ", "SQQQ"}  # 3x daily-reset ETFs: short holds only (they lose value over time)
NO_SHORT = LEVERAGED        # never shorted (decay + borrow costs). Buy SQQQ instead of shorting TQQQ.

MARKET_INDEX = "QQQ"        # regime + relative strength benchmark
SEMIS_INDEX = "SMH"
VOL_INDEX = "^VIX"

ACCOUNT_SIZE = 10_000       # dollars
LIVE_POLL_SECONDS = 20      # live.py check interval (Yahoo blocks much faster polling)
MIN_AVG_DOLLAR_VOL = 50e6   # liquidity floor (all profiles)
SLIPPAGE = 0.0005           # 0.05% per side, charged in the backtest

# ---- Which style drives the main signal / dashboard default ----
ACTIVE_PROFILE = "balanced"
# ---- Direction: "long" (buy only), "short" (short only) or "both" ----
DIRECTION = "long"
DIRECTIONS = ("long", "short", "both")

# ---- Setups (see strategy.py for the exact rules) ----
#   Long:
#   Holy Grail  - Linda Raschke: ADX > 30 trend, pullback to 20 EMA, buy the reclaim
#   Pullback    - dip to 20 EMA / RSI < 45 in an uptrend, close above prior high
#   Squeeze     - TTM squeeze (John Carter): Bollinger inside Keltner, then fires up
#   52w High    - O'Neil / Darvas: new 52-week high on 1.4x volume
#   Breakout    - 20-day high on 1.5x volume
#   NR7         - Toby Crabel: narrowest range of 7 days, then breaks the high
#   RSI2        - Larry Connors: 2-day RSI deeply oversold above the 200-day; exit on close > 5-day MA
#   Short (mirror images, in a downtrend):
#   Bear Grail   - ADX > 30 downtrend, rally to the 20 EMA, close back below the prior low
#   Bear Pullback- rally to 20 EMA / RSI > 55 in a downtrend, close below prior low
#   Squeeze Down - TTM squeeze fires down with falling MACD histogram
#   52w Low      - new 52-week low on 1.4x volume
#   Breakdown    - close below the 20-day low on 1.5x volume
#   RSI2 Short   - 2-day RSI above 90 below the 200-day; cover on a close below the 5-day MA
MEAN_REVERSION = {"RSI2", "RSI2 Short"}
SHORT_EQUIV = {"Holy Grail": "Bear Grail", "Pullback": "Bear Pullback", "Squeeze": "Squeeze Down",
               "52w High": "52w Low", "Breakout": "Breakdown", "NR7": "NR7 Down", "RSI2": "RSI2 Short"}

# ---- Holding period ----
# Every trade is a swing trade: in for about 1 to 3 weeks, then out. Each signal comes with a
# sell-by date (time stop). Tested max holds of 10, 15 and 20 trading days: 15 (3 weeks) did best
# for Conservative and Balanced in both halves of the 5-year test; Aggressive keeps 10 (2 weeks).
# Ultra scalps stay at 5 days.
# Conservative and Balanced skip any trade whose earnings date falls inside the 3-week hold.

# ---- Trading styles: conservative -> aggressive ----
PROFILES = {
    "conservative": {
        "label": "Conservative",
        "risk_per_trade": 0.005,      # 0.5% of account per trade
        "max_position_pct": 0.20,
        "max_open": 3, "max_per_week": 2,
        # market: QQQ above 50 AND 200-day, VIX < 20, < 5 distribution days (O'Neil)
        "regime": "strict", "vix_max": 20, "max_dist_days": 4,
        "need_stage2": True,          # Minervini trend template must pass (stage 4 for shorts)
        "setups": ["Holy Grail", "Pullback", "RSI2"],
        "rsi2_max": 5,
        "buy_score": 75,
        "stop_atr": 2.0, "target_r": 2.0,
        "trail": False,               # breakeven at +1R only
        "earnings_blackout": 21, "news_veto": -0.2,
        "time_stop": 15,
        "mr_in_risk_off": False,
    },
    "balanced": {
        "label": "Balanced",
        "risk_per_trade": 0.01,
        "max_position_pct": 0.25,
        "max_open": 5, "max_per_week": 3,
        # market: QQQ above 200-day, VIX <= 25
        "regime": "normal", "vix_max": 25, "max_dist_days": None,
        "need_stage2": False,
        # refinements kept because they improved results in BOTH halves of the 5-year test:
        "min_rs": 0,                  # trend setups: only stocks beating QQQ over 3 months
        "max_ext_atr": 3,             # trend setups: skip if more than 3 ATR above the 20 EMA
        "setups": ["Holy Grail", "Pullback", "Squeeze", "52w High", "Breakout", "RSI2"],
        "rsi2_max": 10,
        "buy_score": 65,
        "stop_atr": 2.0, "target_r": 2.0,
        "trail": True,                # chandelier trail (3 ATR) once +1R
        "earnings_blackout": 21, "news_veto": -0.35,
        "time_stop": 15,
        "mr_in_risk_off": False,
    },
    "aggressive": {
        "label": "Aggressive",
        "risk_per_trade": 0.015,
        "max_position_pct": 0.33,
        "max_open": 6, "max_per_week": 4,
        # market: QQQ above 50 OR 200-day, VIX <= 30
        "regime": "loose", "vix_max": 30, "max_dist_days": None,
        "need_stage2": False,
        "setups": ["Holy Grail", "Pullback", "Squeeze", "52w High", "Breakout", "NR7", "RSI2"],
        "rsi2_max": 10,
        "buy_score": 55,
        "stop_atr": 1.5, "target_r": 3.0,
        "trail": True,
        "earnings_blackout": 5, "news_veto": -0.5,
        "time_stop": 10,              # 15 days raised R per trade but cut the yearly return (15% -> 11%)
        "mr_in_risk_off": True,       # RSI2 bounces allowed in risk-off at half size (VIX <= 35)
    },
    "ultra": {
        "label": "Ultra",
        # Scalps for +5%: fixed 5% target, 3% stop, out within 5 days. Only names that move
        # enough (14-day ATR >= 2.5% of price). Ignores the market filter (SQQQ covers down
        # markets). 1% risk with a third of the account per position; 2% risk tested at a
        # 42% worst drawdown, so it was cut.
        "risk_per_trade": 0.01,
        "max_position_pct": 0.33,
        "max_open": 3, "max_per_week": 6,
        "max_ext_atr": 3,
        "regime": "any", "vix_max": 40, "max_dist_days": None,
        "need_stage2": False,
        "setups": ["Holy Grail", "Pullback", "Squeeze", "52w High", "Breakout", "NR7", "RSI2"],
        "rsi2_max": 10,
        "buy_score": 50,
        "scalp": True, "target_pct": 0.05, "stop_pct": 0.03, "min_atr_pct": 2.5,
        "stop_atr": 1.0, "target_r": 2.0,
        "trail": False,
        "earnings_blackout": 3, "news_veto": -0.5,
        "time_stop": 5,
        "mr_in_risk_off": True,
    },
}
# Short side: same style settings, mirrored trend setups. Tested over 5 years: shorting tech
# lost money with loose rules (worst drop 70-97% in Aggressive/Ultra). Kept: shorts only when QQQ
# is below BOTH its 50 and 200-day averages, and only the trend setups. RSI2 Short and NR7 Down
# lost money in every mode and both halves of the test, so no mode uses them.
SHORT_OK = {"Bear Grail", "Bear Pullback", "Squeeze Down", "52w Low", "Breakdown"}
for _p in PROFILES.values():
    _p.setdefault("short_setups", [SHORT_EQUIV[s] for s in _p["setups"] if SHORT_EQUIV[s] in SHORT_OK])
    _p.setdefault("news_veto_short", -_p["news_veto"])   # shorts are blocked by clearly GOOD news
PROFILE_ORDER = ["conservative", "balanced", "aggressive", "ultra"]
PREFIX = {"conservative": "c", "balanced": "b", "aggressive": "a", "ultra": "u"}

# ---- Shared trade management ----
ATR_PERIOD = 14
BREAKEVEN_AT_R = 1.0        # move stop to entry once +1R
CHANDELIER_ATR = 3.0        # trailing stop = highest high since entry - 3 x ATR (lowest low + 3 ATR for shorts)
MR_STOP_ATR = 2.5           # mean-reversion stop
MR_TIME_STOP = 7            # mean-reversion trades get 7 days max

# ---- Scoring ----
WATCH_SCORE = 50
STRONG_ADX = 25             # STRONG BUY = a BUY in a strong trend (ADX > 25). Tested: beat
                            # ordinary buys in both halves of the 5-year test (balanced, ultra).
                            # A higher score alone did NOT, so score isn't used for this.

# ---- Analyst / fundamentals filter (live data only, can't be backtested) ----
ANALYST_SELL_MEAN = 3.5     # longs blocked when the analyst consensus is Underperform/Sell or worse
ANALYST_STRONGBUY_MEAN = 1.8  # shorts blocked when analysts rate it Strong Buy...
ANALYST_SHORT_UPSIDE = 25   # ...and their average target is 25%+ above the price

# ---- "Hot on social media" (fire icon) ----
HOT_MIN_MENTIONS = 25       # Reddit mentions in 24h (ApeWisdom) needed to count as hot...
HOT_MENTION_JUMP = 1.5      # ...with mentions up 1.5x vs the day before, or
HOT_TOP_RANK = 10           # in the top 10 most-mentioned tickers, or trending on StockTwits

# ---- Day trades (intraday.py): gap-down rebound, held a few hours, out by 3:55pm ----
DAY_GAP = 0.035             # gap down of 3.5%+ (2.5% and 3% tested weaker over 2 years)
DAY_RISK = 0.01             # 1% of the account per day trade
DAY_MAX_POSITION = 0.5      # at most half the account in one day trade
INTRADAY_ALERTS = True      # alerts for day-trade setups 9:30-11:30 (Settings on the dashboard)

# ---- Local app settings (saved from the dashboard's Settings into settings.json) ----
NTFY_TOPIC = ""             # phone alerts via the free ntfy app; empty = off
AUTO_UPDATE = True          # pull new versions from GitHub when the app starts
PORT = 8766                 # dashboard at http://localhost:8766 (kalbot uses 8765)
SETTINGS_KEYS = ("ACTIVE_PROFILE", "DIRECTION", "ACCOUNT_SIZE", "LIVE_POLL_SECONDS", "NTFY_TOPIC", "AUTO_UPDATE",
                 "INTRADAY_ALERTS")

import json as _json, os as _os
SETTINGS_FILE = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "settings.json")
try:
    with open(SETTINGS_FILE) as _f:
        for _k, _v in _json.load(_f).items():
            if _k in SETTINGS_KEYS:
                globals()[_k] = _v
except (OSError, ValueError):
    pass
if ACTIVE_PROFILE not in PROFILES:
    ACTIVE_PROFILE = "balanced"
if DIRECTION not in DIRECTIONS:
    DIRECTION = "long"

# ---- Legacy names (v1 code paths) -> active profile ----
_P = PROFILES[ACTIVE_PROFILE]
RISK_PER_TRADE = _P["risk_per_trade"]
MAX_POSITION_PCT = _P["max_position_pct"]
MAX_OPEN_POSITIONS = _P["max_open"]
MAX_NEW_TRADES_PER_WEEK = _P["max_per_week"]
VIX_MAX = _P["vix_max"]
STOP_ATR_MULT = _P["stop_atr"]
TARGET_R = _P["target_r"]
TIME_STOP_DAYS = _P["time_stop"]
EARNINGS_BLACKOUT_DAYS = _P["earnings_blackout"]
NEWS_VETO = _P["news_veto"]
BUY_SCORE = _P["buy_score"]
