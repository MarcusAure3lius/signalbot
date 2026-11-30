"""Rules engine shared by the live scanner and the backtest (v6: long AND short).

Signal = market regime -> trend filter -> setup trigger -> entry / stop / target -> size,
run once per trading style (conservative / balanced / aggressive / ultra, see config.PROFILES)
and once per side (long = buy, short = sell short). Short rules are mirror images of the long ones.

Setups are drawn from well-known published methods:
  Holy Grail (Linda Raschke), TTM Squeeze (John Carter), 52-week-high breakout
  (William O'Neil / Nicolas Darvas), NR7 (Toby Crabel), RSI(2) pullback (Larry Connors),
  Trend Template / Stage 2 filter (Mark Minervini; Stage 4 for shorts, Stan Weinstein),
  distribution days (O'Neil), chandelier trailing stop (Chuck LeBeau).
"""
import math
import config as C

SETUP_ORDER = ["Holy Grail", "Pullback", "Squeeze", "52w High", "Breakout", "NR7", "RSI2"]
SHORT_ORDER = [C.SHORT_EQUIV[s] for s in SETUP_ORDER]


def _v(r, k, default=float("nan")):
    try:
        return float(r[k])
    except Exception:
        return default


# ---------------------------------------------------------------- market
def market_regime(idx_row, semis_row, vix_close, prof=None):
    """Returns (risk_on: bool, score 0-10, notes) for one trading style (long side)."""
    prof = prof or C.PROFILES[C.ACTIVE_PROFILE]
    notes = []
    pts = 0
    above200 = idx_row["Close"] > idx_row["SMA200"]
    above50 = idx_row["Close"] > idx_row["SMA50"]
    if above200:
        pts += 4
    else:
        notes.append("QQQ below 200-day")
    if above50:
        pts += 3
    else:
        notes.append("QQQ below 50-day")
    if semis_row is not None and semis_row["Close"] > semis_row["SMA50"]:
        pts += 1
    vix_ok = vix_close is None or vix_close <= prof["vix_max"]
    if vix_close is not None:
        if vix_close < 20:
            pts += 2
        if not vix_ok:
            notes.append(f"VIX {vix_close:.1f} > {prof['vix_max']}")
    dist = _v(idx_row, "Dist25", 0)
    dist_ok = prof["max_dist_days"] is None or dist <= prof["max_dist_days"]
    if not dist_ok:
        notes.append(f"{int(dist)} distribution days in 25")
    if prof["regime"] == "any":
        trend_ok = True
    elif prof["regime"] == "strict":
        trend_ok = bool(above200 and above50)
    elif prof["regime"] == "loose":
        trend_ok = bool(above200 or above50)
    else:
        trend_ok = bool(above200)
    risk_on = trend_ok and vix_ok and dist_ok
    return risk_on, pts, notes


def short_market(idx_row, prof):
    """Is the market weak enough to short? Returns (ok, notes). Every style uses the same strict
    rule: QQQ below BOTH its 50 and 200-day averages (looser rules lost money in the backtest)."""
    below50 = bool(idx_row["Close"] < idx_row["SMA50"])
    below200 = bool(idx_row["Close"] < idx_row["SMA200"])
    ok = below50 and below200
    if ok:
        return True, []
    miss = [x for x, b in (("50-day", below50), ("200-day", below200)) if not b]
    return False, [f"Market too strong to short (QQQ is above its {' and '.join(miss)} average)"]


# ---------------------------------------------------------------- filters
def uptrend(r, short=False):
    """Long-term uptrend. short=True (3x ETFs like SQQQ/TQQQ, whose 200-day sinks from decay):
    judge on the 50-day instead."""
    if short:
        return r["Close"] > r["SMA50"] and r["EMA20"] > r["EMA50"]
    return r["Close"] > r["SMA200"] and r["SMA50"] > r["SMA200"] and r["EMA20"] > r["EMA50"]


def downtrend(r):
    return r["Close"] < r["SMA200"] and r["SMA50"] < r["SMA200"] and r["EMA20"] < r["EMA50"]


def ticker_risk_on(ticker, risk_on, idx_row, vix_close, prof):
    """Market filter for one ticker (long side). Inverse ETFs (SQQQ) flip it: they are only
    bought while the Nasdaq is weak (QQQ below its 50-day)."""
    if ticker in C.INVERSE:
        weak = bool(idx_row["Close"] < idx_row["SMA50"])
        return weak and (vix_close is None or vix_close <= max(prof["vix_max"], 35))
    return risk_on


def atr_pct(r):
    try:
        return 100.0 * float(r["ATR"]) / float(r["Close"])
    except Exception:
        return 0.0


def extra_blocks(r, idx_ret63, prof, setup, side="long"):
    """Refinement filters (each one tested out-of-sample before being switched on)."""
    out = []
    if prof.get("scalp") and atr_pct(r) < prof.get("min_atr_pct", 0):
        out.append(f"Moves too little for a {prof['target_pct']*100:g}% scalp")
    if setup and setup not in C.MEAN_REVERSION:
        rs = 100 * (float(r["Ret63"]) - idx_ret63) if idx_ret63 is not None else 0
        ext = (float(r["Close"]) - float(r["EMA20"])) / float(r["ATR"])
        if prof.get("min_rs") is not None and idx_ret63 is not None and not prof.get("scalp"):
            if side == "long" and rs < prof["min_rs"]:
                out.append("Weaker than QQQ over 3 months")
            if side == "short" and rs > -prof["min_rs"]:
                out.append("Stronger than QQQ over 3 months")
        if prof.get("max_ext_atr") is not None:
            if side == "long" and ext > prof["max_ext_atr"]:
                out.append("Too stretched above its 20-day average")
            if side == "short" and -ext > prof["max_ext_atr"]:
                out.append("Too stretched below its 20-day average")
    return out


def is_strong(r):
    """Strong signal: in a strong trend (ADX above C.STRONG_ADX)."""
    return _v(r, "ADX", 0) > C.STRONG_ADX


def stage2(r):
    """Minervini Trend Template (price/MA rules; RS rule handled by score)."""
    try:
        return bool(r["Close"] > r["SMA150"] > r["SMA200"]
                    and r["SMA50"] > r["SMA150"] and r["Close"] > r["SMA50"]
                    and r["SMA200"] > r["SMA200_1mo"]
                    and r["Close"] >= 1.25 * r["Low252"]
                    and r["Close"] >= 0.75 * r["High252"])
    except Exception:
        return False


def stage4(r):
    """Mirror of the trend template: a stock in a confirmed decline (Weinstein stage 4)."""
    try:
        return bool(r["Close"] < r["SMA150"] < r["SMA200"]
                    and r["SMA50"] < r["SMA150"] and r["Close"] < r["SMA50"]
                    and r["SMA200"] < r["SMA200_1mo"]
                    and r["Close"] <= 0.75 * r["High252"])
    except Exception:
        return False


# ---------------------------------------------------------------- setups
def detect_setups(df, i, rsi2_max=10, short=False):
    """All LONG setups that fire on bar i (today's close), in priority order.
    short=True judges the trend on the 50-day (3x ETFs)."""
    r, p = df.iloc[i], df.iloc[i - 1]
    found = []
    recent = df.iloc[i - 5:i]
    if uptrend(r, short):
        last3 = df.iloc[i - 3:i]
        if (r["ADX"] > 30 and (last3["Low"] <= last3["EMA20"] + 0.25 * last3["ATR"]).any()
                and r["Close"] > p["High"] and r["Close"] > r["EMA20"]):
            found.append("Holy Grail")
        touched = ((recent["Low"] - recent["EMA20"]) <= 0.5 * recent["ATR"]).any() or (recent["RSI"] < 45).any()
        if touched and r["Close"] > p["High"] and r["Close"] > r["EMA20"] and 40 <= r["RSI"] <= 65:
            found.append("Pullback")
        if (_v(p, "SqueezeBars", 0) >= 4 and not bool(r["SqueezeOn"]) and r["Close"] > r["SMA20"]
                and r["Close"] > p["High"] and r["MACDhist"] > 0 and r["MACDhist"] > p["MACDhist"]):
            found.append("Squeeze")
        if (r["Close"] > _v(p, "High252", float("inf")) and r["Volume"] > 1.4 * r["VolAvg20"]
                and r["RSI"] < 80):
            found.append("52w High")
        if r["Close"] > p["High20"] and r["Volume"] > 1.5 * r["VolAvg20"] and r["RSI"] < 75:
            found.append("Breakout")
        if (bool(p["NR7"]) or bool(p["Inside"])) and r["Close"] > p["High"] and r["RSI"] < 75:
            found.append("NR7")
    if r["Close"] > (r["SMA50"] if short else r["SMA200"]) and _v(r, "RSI2", 100) < rsi2_max:
        found.append("RSI2")
    return found


def detect_short_setups(df, i, rsi2_max=10):
    """All SHORT setups on bar i: the long setups turned upside down, in a downtrend."""
    r, p = df.iloc[i], df.iloc[i - 1]
    found = []
    recent = df.iloc[i - 5:i]
    if downtrend(r):
        last3 = df.iloc[i - 3:i]
        if (r["ADX"] > 30 and (last3["High"] >= last3["EMA20"] - 0.25 * last3["ATR"]).any()
                and r["Close"] < p["Low"] and r["Close"] < r["EMA20"]):
            found.append("Bear Grail")
        touched = ((recent["EMA20"] - recent["High"]) <= 0.5 * recent["ATR"]).any() or (recent["RSI"] > 55).any()
        if touched and r["Close"] < p["Low"] and r["Close"] < r["EMA20"] and 35 <= r["RSI"] <= 60:
            found.append("Bear Pullback")
        if (_v(p, "SqueezeBars", 0) >= 4 and not bool(r["SqueezeOn"]) and r["Close"] < r["SMA20"]
                and r["Close"] < p["Low"] and r["MACDhist"] < 0 and r["MACDhist"] < p["MACDhist"]):
            found.append("Squeeze Down")
        if (r["Close"] < _v(p, "Low252", float("-inf")) and r["Volume"] > 1.4 * r["VolAvg20"]
                and r["RSI"] > 20):
            found.append("52w Low")
        if r["Close"] < _v(p, "Low20", float("-inf")) and r["Volume"] > 1.5 * r["VolAvg20"] and r["RSI"] > 25:
            found.append("Breakdown")
        if (bool(p["NR7"]) or bool(p["Inside"])) and r["Close"] < p["Low"] and r["RSI"] > 25:
            found.append("NR7 Down")
    if r["Close"] < r["SMA200"] and _v(r, "RSI2", 0) > 100 - rsi2_max:
        found.append("RSI2 Short")
    return found


def detect_setup(df, i):
    """v1 compatibility: first long setup for the active profile, or None."""
    prof = C.PROFILES[C.ACTIVE_PROFILE]
    s = [x for x in detect_setups(df, i, prof["rsi2_max"]) if x in prof["setups"]]
    return s[0] if s else None


def pick_setup(setups, prof, risk_on, side="long"):
    """Best setup this style is allowed to trade today, and whether it's half size."""
    allowed = [s for s in setups if s in prof["short_setups" if side == "short" else "setups"]]
    if risk_on:
        return (allowed[0], False) if allowed else (None, False)
    if prof["mr_in_risk_off"]:
        mr = [s for s in allowed if s in C.MEAN_REVERSION]
        if mr:
            return mr[0], True
    return None, False


# ---------------------------------------------------------------- plan
def trade_plan(r, prof=None, setup=None, half=False, account=None, side="long"):
    """Entry / stop / target / size from the latest bar for one style and side."""
    prof = prof or C.PROFILES[C.ACTIVE_PROFILE]
    account = account or C.ACCOUNT_SIZE
    entry = float(r["Close"])
    a = float(r["ATR"])
    mr = setup in C.MEAN_REVERSION
    sgn = 1 if side == "long" else -1           # +1 long, -1 short
    if prof.get("scalp"):
        stop = entry * (1 - sgn * prof["stop_pct"])
        target = entry * (1 + sgn * prof["target_pct"])
        exit_rule = (f"{'Sell' if sgn > 0 else 'Cover'} at {'+' if sgn > 0 else '-'}{prof['target_pct']*100:g}% "
                     f"or stop at {'-' if sgn > 0 else '+'}{prof['stop_pct']*100:g}%, or after {prof['time_stop']} days")
        time_stop = prof["time_stop"]
    elif mr:
        stop = entry - sgn * C.MR_STOP_ATR * a
        sma5 = _v(r, "SMA5", entry)
        target = max(sma5, entry + 0.5 * a) if sgn > 0 else min(sma5, entry - 0.5 * a)
        exit_rule = "Sell on a close above the 5-day average" if sgn > 0 else "Cover on a close below the 5-day average"
        time_stop = C.MR_TIME_STOP
    else:
        if sgn > 0:
            atr_stop = entry - prof["stop_atr"] * a
            swing_stop = float(r["Low10"]) - 0.1 * a
            stop = max(atr_stop, swing_stop)          # tighter of the two...
            stop = min(stop, entry - 1.0 * a)         # ...but never closer than 1 ATR (noise)
        else:
            atr_stop = entry + prof["stop_atr"] * a
            swing_stop = float(r["High10"]) + 0.1 * a
            stop = min(atr_stop, swing_stop)
            stop = max(stop, entry + 1.0 * a)
        target = entry + sgn * prof["target_r"] * abs(entry - stop)
        exit_rule = (f"Target {prof['target_r']:g}R; trail 3 ATR after +1R" if prof["trail"]
                     else f"Target {prof['target_r']:g}R; breakeven after +1R")
        time_stop = prof["time_stop"]
    risk_ps = abs(entry - stop)
    dollars_at_risk = account * prof["risk_per_trade"] * (0.5 if half else 1.0)
    shares = math.floor(dollars_at_risk / risk_ps) if risk_ps > 0 else 0
    max_shares = math.floor(account * prof["max_position_pct"] / entry)
    shares = max(0, min(shares, max_shares))
    return {
        "side": side,
        "entry": round(entry, 2), "stop": round(stop, 2), "target": round(target, 2),
        "risk_per_share": round(risk_ps, 2), "stop_pct": round(100 * risk_ps / entry, 1),
        "shares": shares, "position_value": round(shares * entry, 2),
        "dollars_at_risk": round(shares * risk_ps, 2),
        "reward_risk": round(abs(target - entry) / risk_ps, 2) if risk_ps > 0 else None,
        "time_stop_days": time_stop, "exit_rule": exit_rule, "half_size": half,
    }


def min_score(prof, setup):
    """Score bar for a signal. Mean-reversion trades are stretched by design, so the momentum
    part of the score is low; they get a 15-point allowance."""
    return prof["buy_score"] - (15 if setup in C.MEAN_REVERSION else 0)


def is_short_trend(ticker):
    return ticker in C.LEVERAGED


# ---------------------------------------------------------------- score
def score(r, p, idx_ret63, regime_pts, news_score):
    """0-100 quality score for a LONG. Returns (total, breakdown)."""
    b = {}
    t = 0
    t += 6 if r["Close"] > r["SMA200"] else 0
    t += 5 if r["SMA50"] > r["SMA200"] else 0
    t += 5 if r["EMA20"] > r["EMA50"] else 0
    t += 4 if r["ADX"] > 20 else 0
    t += 5 if stage2(r) else 0
    b["trend"] = t                                             # /25 (incl. Minervini template)
    m = 0
    m += 10 if r["MACDhist"] > p["MACDhist"] else 0
    m += 10 if 45 <= r["RSI"] <= 65 else (5 if 40 <= r["RSI"] < 75 else 0)
    b["momentum"] = m                                          # /20
    rs = (r["Ret63"] - idx_ret63) if idx_ret63 is not None else 0
    b["rel_strength"] = int(max(0, min(20, 10 + rs * 100)))    # /20  (+10% vs QQQ = full)
    vr = r["Volume"] / r["VolAvg20"] if r["VolAvg20"] else 1
    b["volume"] = int(max(0, min(10, (vr - 0.5) * 10)))        # /10
    ns = 0 if news_score is None else news_score
    b["news"] = int(round(7.5 + ns * 7.5))                     # /15  (-1..+1 -> 0..15)
    b["market"] = regime_pts                                   # /10
    return sum(b.values()), b


def score_short(r, p, idx_ret63, regime_pts, news_score):
    """0-100 quality score for a SHORT: the long score's mirror image."""
    b = {}
    t = 0
    t += 6 if r["Close"] < r["SMA200"] else 0
    t += 5 if r["SMA50"] < r["SMA200"] else 0
    t += 5 if r["EMA20"] < r["EMA50"] else 0
    t += 4 if r["ADX"] > 20 else 0
    t += 5 if stage4(r) else 0
    b["trend"] = t
    m = 0
    m += 10 if r["MACDhist"] < p["MACDhist"] else 0
    m += 10 if 35 <= r["RSI"] <= 55 else (5 if 25 < r["RSI"] <= 60 else 0)
    b["momentum"] = m
    rs = (r["Ret63"] - idx_ret63) if idx_ret63 is not None else 0
    b["rel_strength"] = int(max(0, min(20, 10 - rs * 100)))    # -10% vs QQQ = full
    vr = r["Volume"] / r["VolAvg20"] if r["VolAvg20"] else 1
    b["volume"] = int(max(0, min(10, (vr - 0.5) * 10)))
    ns = 0 if news_score is None else news_score
    b["news"] = int(round(7.5 - ns * 7.5))                     # bad news helps a short
    b["market"] = 10 - regime_pts                              # weak market helps a short
    return sum(b.values()), b
