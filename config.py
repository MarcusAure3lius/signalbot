"""Signal bot settings. Change these to fit your account and style."""

# ---- Watchlist (large/mid-cap tech, liquid names) ----
WATCHLIST = [
    "AAPL", "MSFT", "NVDA", "AMD", "GOOGL", "META", "AMZN", "AVGO", "TSLA",
    "CRM", "ORCL", "ADBE", "NFLX", "QCOM", "MU", "INTC", "PLTR", "NOW",
    "PANW", "CRWD", "SHOP", "UBER", "ANET", "SNOW", "AMAT", "LRCX", "TSM",
    "ARM", "SMCI", "DDOG", "NET", "ZS", "MRVL", "KLAC", "TXN", "IBM",
]

MARKET_INDEX = "QQQ"        # regime + relative strength benchmark
SEMIS_INDEX = "SMH"
VOL_INDEX = "^VIX"

ACCOUNT_SIZE = 10_000       # dollars
LIVE_POLL_SECONDS = 20      # live.py check interval (Yahoo blocks much faster polling)
MIN_AVG_DOLLAR_VOL = 50e6   # liquidity floor (all profiles)
SLIPPAGE = 0.0005           # 0.05% per side, charged in the backtest

# ---- Which style drives the main signal / dashboard default ----
ACTIVE_PROFILE = "balanced"

# ---- Setups (see strategy.py for the exact rules) ----
#   Holy Grail  - Linda Raschke: ADX > 30 trend, pullback to 20 EMA, buy the reclaim
#   Pullback    - dip to 20 EMA / RSI < 45 in an uptrend, close above prior high
#   Squeeze     - TTM squeeze (John Carter): Bollinger inside Keltner, then fires up
#   52w High    - O'Neil / Darvas: new 52-week high on 1.4x volume
#   Breakout    - 20-day high on 1.5x volume
#   NR7         - Toby Crabel: narrowest range of 7 days, then breaks the high
#   RSI2        - Larry Connors: 2-day RSI deeply oversold above the 200-day; exit on close > 5-day MA
MEAN_REVERSION = {"RSI2"}

# ---- Trading styles: conservative -> aggressive ----
PROFILES = {
    "conservative": {
        "label": "Conservative",
        "risk_per_trade": 0.005,      # 0.5% of account per trade
        "max_position_pct": 0.20,
        "max_open": 3, "max_per_week": 2,
        # market: QQQ above 50 AND 200-day, VIX < 20, < 5 distribution days (O'Neil)
        "regime": "strict", "vix_max": 20, "max_dist_days": 4,
        "need_stage2": True,          # Minervini trend template must pass
        "setups": ["Holy Grail", "Pullback", "RSI2"],
        "rsi2_max": 5,
        "buy_score": 75,
        "stop_atr": 2.0, "target_r": 2.0,
        "trail": False,               # breakeven at +1R only
        "earnings_blackout": 14, "news_veto": -0.2,
        "time_stop": 10,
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
        "setups": ["Holy Grail", "Pullback", "Squeeze", "52w High", "Breakout", "RSI2"],
        "rsi2_max": 10,
        "buy_score": 65,
        "stop_atr": 2.0, "target_r": 2.0,
        "trail": True,                # chandelier trail (3 ATR) once +1R
        "earnings_blackout": 14, "news_veto": -0.35,
        "time_stop": 10,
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
        "time_stop": 10,
        "mr_in_risk_off": True,       # RSI2 bounces allowed in risk-off at half size (VIX <= 35)
    },
}

# ---- Shared trade management ----
ATR_PERIOD = 14
BREAKEVEN_AT_R = 1.0        # move stop to entry once +1R
CHANDELIER_ATR = 3.0        # trailing stop = highest high since entry - 3 x ATR
MR_STOP_ATR = 2.5           # mean-reversion stop
MR_TIME_STOP = 7            # mean-reversion trades get 7 days max

# ---- Scoring ----
WATCH_SCORE = 50

# ---- Local app settings (saved from the dashboard's Settings into settings.json) ----
NTFY_TOPIC = ""             # phone alerts via the free ntfy app; empty = off
AUTO_UPDATE = True          # pull new versions from GitHub when the app starts
PORT = 8766                 # dashboard at http://localhost:8766 (kalbot uses 8765)
SETTINGS_KEYS = ("ACTIVE_PROFILE", "ACCOUNT_SIZE", "LIVE_POLL_SECONDS", "NTFY_TOPIC", "AUTO_UPDATE")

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
