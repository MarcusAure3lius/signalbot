"""Daily scan (v6): run after the close. Writes output/signals.json and output/charts.json.
Every stock is scored and then judged under each trading style in config.PROFILES, for both
sides: long (buy) and short (sell short). The dashboard's LONG / SHORT / BOTH switch picks
which side it shows, so changing it doesn't need a new scan.

    python scan.py            # scan watchlist + check positions
    python scan.py --no-news  # skip headlines, analyst data and social buzz (faster)
"""
import json, sys, os
from datetime import datetime, date, timedelta
import pandas as pd
import yfinance as yf

import config as C
import indicators as I
import strategy as S
import news as N
import analysis as A
import social as SO

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "output")
CHART_BARS = 130


def load(tickers, period="2y"):
    tickers = list(dict.fromkeys(tickers))                 # QQQ is both watchlist and benchmark
    raw = yf.download(tickers, period=period, auto_adjust=True, group_by="ticker",
                      progress=False, threads=True)
    data = {}
    for t in tickers:
        try:
            df = raw[t].dropna(how="all") if len(tickers) > 1 else raw.dropna(how="all")
            if len(df) > 220:
                data[t] = I.add_all(df)
        except KeyError:
            pass
    return data


def load_positions():
    p = os.path.join(HERE, "positions.json")
    if not os.path.exists(p):
        return []
    with open(p) as f:
        return json.load(f).get("positions", [])


def fmt_day(d):
    return pd.Timestamp(d).strftime("%a %b %-d") if os.name != "nt" else pd.Timestamp(d).strftime("%a %b %d")


# ------------------------------------------------------------------ positions
def manage_day_position(pos, df):
    r = df.iloc[-1]
    entry, stop = float(pos["entry"]), float(pos["stop"])
    target = float(pos.get("target") or entry)
    price = float(r["Close"])
    risk = entry - float(pos.get("initial_stop", stop))
    action, reason = "SELL", "Day trade: it should have been sold by 3:55pm on the day you bought it"
    if pd.Timestamp(pos["entry_date"]).date() >= df.index[-1].date():
        action, reason = "HOLD", "Day trade: stop, gap-fill target, or sell by 3:55pm today"
    return {"ticker": pos["ticker"], "side": "long", "kind": "intraday", "entry": entry, "price": round(price, 2),
            "shares": pos.get("shares"), "stop": round(stop, 2), "target": round(target, 2),
            "r_multiple": round((price - entry) / risk, 2) if risk > 0 else 0, "days_held": 0,
            "action": action, "reason": reason, "profile": "Day trade", "setup": "Gap rebound",
            "pnl": round((price - entry) * float(pos.get("shares", 0)), 2)}


def manage_position(pos, df):
    """Strict exit rules for an open position (uses the style and side it was entered under)."""
    if pos.get("kind") == "intraday":
        return manage_day_position(pos, df)
    prof = C.PROFILES.get(pos.get("profile") or C.ACTIVE_PROFILE, C.PROFILES[C.ACTIVE_PROFILE])
    side = pos.get("side", "long")
    sg = 1 if side == "long" else -1
    setup = pos.get("setup")
    scalp = bool(prof.get("scalp"))
    mr = setup in C.MEAN_REVERSION and not scalp
    r = df.iloc[-1]
    entry, stop = float(pos["entry"]), float(pos["stop"])
    risk = abs(entry - float(pos.get("initial_stop", stop)))
    price = float(r["Close"])
    since = df[df.index >= pd.Timestamp(pos["entry_date"])]
    days = int(len(since) - 1)
    r_mult = sg * (price - entry) / risk if risk > 0 else 0
    target_r = prof["target_r"]
    target = entry * (1 + sg * prof["target_pct"]) if scalp else entry + sg * target_r * risk
    if scalp and risk > 0:
        target_r = abs(target - entry) / risk
    best = (float(since["High"].max()) if sg > 0 else float(since["Low"].min())) if len(since) else price
    action, reason, new_stop = "HOLD", "Inside plan", stop
    time_stop = prof["time_stop"] if scalp else (C.MR_TIME_STOP if mr else prof["time_stop"])
    hit_stop = float(r["Low"]) <= stop if sg > 0 else float(r["High"]) >= stop
    hit_target = float(r["High"]) >= target if sg > 0 else float(r["Low"]) <= target
    out_word = "Sell" if sg > 0 else "Buy to cover"
    if hit_stop:
        action, reason = "SELL" if sg > 0 else "COVER", f"Stop {stop:.2f} hit: {out_word.lower()}"
    elif mr and (price > float(r["SMA5"]) if sg > 0 else price < float(r["SMA5"])):
        action, reason = ("SELL" if sg > 0 else "COVER"), f"Closed {'above' if sg > 0 else 'below'} the 5-day average (RSI2 exit)"
    elif not mr and hit_target:
        action, reason = ("SELL" if sg > 0 else "COVER"), (f"Target {target:.2f} ({'+' if sg > 0 else '-'}{prof['target_pct']*100:g}%) hit" if scalp
                                                           else f"Target {target:.2f} (+{target_r:g}R) hit")
    elif days >= time_stop:
        action, reason = ("SELL" if sg > 0 else "COVER"), f"Time stop: {days} trading days"
    elif not mr and not scalp and (price < float(r["EMA50"]) if sg > 0 else price > float(r["EMA50"])):
        action, reason = ("SELL" if sg > 0 else "COVER"), f"Closed {'below' if sg > 0 else 'above'} the 50 EMA (trend broken)"
    elif not mr and not scalp and sg * (best - entry) >= C.BREAKEVEN_AT_R * risk:
        cand = entry
        if prof["trail"]:
            trail = best - sg * C.CHANDELIER_ATR * float(r["ATR"])
            cand = max(entry, trail) if sg > 0 else min(entry, trail)
        if sg * (cand - stop) > 0.005:
            why = "chandelier trail" if cand != entry else "breakeven"
            action, reason, new_stop = "RAISE STOP" if sg > 0 else "LOWER STOP", \
                f"Reached +{sg*(best-entry)/risk:.1f}R: move stop to {cand:.2f} ({why})", cand
    return {"ticker": pos["ticker"], "side": side, "entry": entry, "price": round(price, 2),
            "shares": pos.get("shares"), "stop": round(new_stop, 2), "target": round(target, 2),
            "r_multiple": round(r_mult, 2), "days_held": days, "action": action, "reason": reason,
            "profile": prof["label"], "setup": setup or "-",
            "pnl": round(sg * (price - entry) * float(pos.get("shares", 0)), 2)}


# ------------------------------------------------------------------ plain-English reasons
PARTS = {"trend": ("trend", 25), "momentum": ("momentum", 20), "rel_strength": ("strength vs QQQ", 20),
         "volume": ("volume", 10), "news": ("news", 15), "market": ("market", 10)}


def why_score(total, need, b, ctx):
    weak = sorted(PARTS, key=lambda k: b[k] / PARTS[k][1])[:2]
    det = {"momentum": f"RSI {ctx['rsi']:.0f}", "rel_strength": f"{ctx['rs']:+.1f}% vs QQQ in 3 months",
           "volume": f"{ctx['vr']:.1f}x normal volume", "news": "headlines" if ctx["ns"] is None else f"headlines {ctx['ns']:+.2f}",
           "trend": "moving averages", "market": "QQQ/VIX"}
    bits = [f"{PARTS[k][0]} {b[k]}/{PARTS[k][1]} ({det[k]})" for k in weak]
    return f"Quality score {total} is below the {need} this mode needs. Weakest: {', '.join(bits)}"


def trend_reason(r, side, ticker):
    c, s200, s50 = float(r["Close"]), float(r["SMA200"]), float(r["SMA50"])
    if side == "long":
        if S.is_short_trend(ticker):
            if c < s50:
                return f"Below its 50-day average (${s50:,.2f}): no uptrend"
            return "Short-term trend is down (20-day average below the 50-day)"
        if c < s200:
            return f"Downtrend: ${c:,.2f} is {100*(1-c/s200):.1f}% below its 200-day average (${s200:,.2f})"
        if s50 < s200:
            return "No uptrend yet: the 50-day average is still below the 200-day"
        if r["EMA20"] < r["EMA50"]:
            return "Short-term trend is down: the 20-day average is below the 50-day"
        return None
    if c > s200:
        return f"Uptrend: ${c:,.2f} is {100*(c/s200-1):.1f}% above its 200-day average (${s200:,.2f}), nothing to short"
    if s50 > s200:
        return "No downtrend yet: the 50-day average is still above the 200-day"
    if r["EMA20"] > r["EMA50"]:
        return "Short-term trend is up: the 20-day average is above the 50-day"
    return None


def no_setup_reason(r, p, side):
    if side == "long":
        return (f"No entry signal yet. A buy needs a dip toward the 20-day average (${float(r['EMA20']):,.2f}) "
                f"then a close above the prior high (${float(p['High']):,.2f}), or a breakout above "
                f"${float(p['High20']):,.2f} on heavy volume")
    return (f"No short signal yet. A short needs a bounce toward the 20-day average (${float(r['EMA20']):,.2f}) "
            f"then a close below the prior low (${float(p['Low']):,.2f}), or a breakdown below "
            f"${float(p['Low20']):,.2f} on heavy volume")


def extra_reason(b, r, idx_ret63, prof):
    rs = 100 * (float(r["Ret63"]) - idx_ret63) if idx_ret63 is not None else 0
    ext = (float(r["Close"]) - float(r["EMA20"])) / float(r["ATR"])
    if b.startswith("Moves too little"):
        return f"Only moves {S.atr_pct(r):.1f}% a day; Ultra needs {prof.get('min_atr_pct', 0):g}%+ to reach a {prof['target_pct']*100:g}% scalp"
    if b.startswith("Weaker than QQQ"):
        return f"Lagging QQQ by {abs(rs):.1f}% over 3 months: this mode only buys leaders"
    if b.startswith("Stronger than QQQ"):
        return f"Beating QQQ by {rs:.1f}% over 3 months: this mode only shorts laggards"
    if b.startswith("Too stretched above"):
        return f"{ext:.1f} ATR above its 20-day average: too extended, wait for a pullback"
    if b.startswith("Too stretched below"):
        return f"{-ext:.1f} ATR below its 20-day average: too extended, wait for a bounce"
    return b



SETUP_TEXT = {
    "Holy Grail": "Holy Grail setup: a strong trend (ADX {adx:.0f}) pulled back to its 20-day average and closed back above yesterday's high (${ph:,.2f})",
    "Pullback": "Pullback setup: dipped toward the 20-day average (${ema:,.2f}) and closed back above yesterday's high (${ph:,.2f})",
    "Squeeze": "Squeeze fired: price was coiled tight for 4+ days and broke upward with rising momentum",
    "52w High": "New 52-week high on {vr:.1f}x normal volume",
    "Breakout": "Broke above its 20-day high (${h20:,.2f}) on {vr:.1f}x normal volume",
    "NR7": "Broke above the tightest trading range of the last 7 days",
    "RSI2": "2-day RSI is {rsi2:.0f}: sharply oversold inside an uptrend, set up for a quick bounce",
    "Bear Grail": "Bear Grail setup: a strong downtrend (ADX {adx:.0f}) bounced to its 20-day average and closed back below yesterday's low (${pl:,.2f})",
    "Bear Pullback": "Bear pullback: bounced toward the 20-day average (${ema:,.2f}) and closed back below yesterday's low (${pl:,.2f})",
    "Squeeze Down": "Squeeze fired down: price was coiled tight for 4+ days and broke lower with falling momentum",
    "52w Low": "New 52-week low on {vr:.1f}x normal volume",
    "Breakdown": "Broke below its 20-day low (${l20:,.2f}) on {vr:.1f}x normal volume",
    "NR7 Down": "Broke below the tightest trading range of the last 7 days",
    "RSI2 Short": "2-day RSI is {rsi2:.0f}: sharply overbought inside a downtrend, set up for a quick drop",
}


def setup_text(setup, r, p):
    ctx = {"adx": float(r["ADX"]), "ph": float(p["High"]), "pl": float(p["Low"]), "ema": float(r["EMA20"]),
           "vr": float(r["Volume"] / r["VolAvg20"]) if r["VolAvg20"] else 1.0, "h20": float(p["High20"]),
           "l20": float(p["Low20"]), "rsi2": float(r["RSI2"])}
    try:
        return SETUP_TEXT[setup].format(**ctx)
    except Exception:
        return f"{setup} setup fired at the close"


def trend_good(r, side, ticker):
    c = float(r["Close"])
    if side == "long":
        base = float(r["SMA50"] if S.is_short_trend(ticker) else r["SMA200"])
        name = "50-day" if S.is_short_trend(ticker) else "200-day"
        return f"Uptrend: ${c:,.2f} is {100*(c/base-1):.1f}% above its {name} average, and the 20-day is above the 50-day"
    return (f"Downtrend: ${c:,.2f} is {100*(1-c/float(r['SMA200'])):.1f}% below its 200-day average, "
            "and the 20-day is below the 50-day")


def pros(prof, side, setup, half, r, p, total, ns, earn, earn_days, info, ticker, mkt_ok, plan=None):
    plan = plan or {}
    """Why this IS a trade: every rule it passed, in plain words."""
    out = [setup_text(setup, r, p), trend_good(r, side, ticker),
           f"Quality score {total} (this mode needs {S.min_score(prof, setup)})"]
    if plan.get("hold_text"):
        tgt = abs(plan["target"] - plan["entry"]) / plan["entry"] * 100
        out.append(f"{plan['hold_text']}. Target is {tgt:.1f}% away and it moves about {S.atr_pct(r):.1f}% a day")
    if side == "long":
        out.append("Market filter is on" if mkt_ok else "Market is weak, so this is a half-size dip-buy only")
    else:
        out.append("Market is weak: QQQ is below its 50 and 200-day averages")
    if earn:
        if plan.get("earnings_cut"):
            out.append(f"Earnings {fmt_day(earn)} ({earn_days} days away) would land inside the hold, so the sell-by date is the day before it")
        else:
            out.append(f"Next earnings {fmt_day(earn)} ({earn_days} days away), after the sell-by date")
    if ns is not None:
        out.append(f"Headlines {'support it' if (ns >= 0) == (side == 'long') else 'are mixed but not a veto'} (sentiment {ns:+.2f})")
    if info.get("rating"):
        out.append(f"Analysts: {info['rating']}" + (f" (12-month target ${info['target']:,.0f}, background only)" if info.get("target") else ""))
    if half:
        out.append("Half size because the market filter is off")
    return out


def watch_line(r, side, ticker, total):
    c = float(r["Close"])
    if side == "long":
        return f"On watch: above its {'50' if S.is_short_trend(ticker) else '200'}-day average with a score of {total}, but not a buy today because:"
    return f"On watch: below its 200-day average with a short score of {total}, but not a short today because:"

# ------------------------------------------------------------------ one decision
def hold_plan(plan, asof, earn, prof):
    """Sell-by date for a 1-3 week swing: entry at the next open, out after the time stop,
    and always before an earnings report that falls inside the hold."""
    if asof is None:
        return
    days = int(plan["time_stop_days"])
    sell_by = (pd.Timestamp(asof) + pd.offsets.BDay(days)).date()
    note = ""
    if earn and pd.Timestamp(asof).date() < earn <= sell_by:
        sell_by = (pd.Timestamp(earn) - pd.offsets.BDay(1)).date()
        note = f" (before earnings on {fmt_day(earn)})"
        plan["earnings_cut"] = True
    weeks = "1 week" if days <= 5 else f"{days // 5} weeks" if days % 5 == 0 else f"{days} trading days"
    plan["sell_by"] = sell_by.isoformat()
    plan["hold_text"] = (f"Hold up to {weeks}: sell by {fmt_day(sell_by)}{note}, "
                         f"sooner if the target or stop is hit")


def evaluate(prof, side, setups, mkt_ok, mkt_notes, r, p, total, breakdown, ns, earn, earn_days,
             held, liquid, idx_ret63, ticker, info, asof=None):
    """Signal for one style and one side on one stock, with a reason for every block."""
    setup, half = S.pick_setup(setups, prof, mkt_ok, side)
    plan = S.trade_plan(r, prof, setup, half, side=side)
    hold_plan(plan, asof, earn, prof)
    blocks, why = [], []

    def add(code, text):
        if code not in blocks and text not in why:
            blocks.append(code)
            why.append(text)

    if side == "short" and ticker in C.NO_SHORT:
        add("Never shorted", "3x ETFs are never shorted: they decay and are costly to borrow. Use SQQQ to bet on a drop")
    tr = trend_reason(r, side, ticker)
    if prof.get("scalp") and S.atr_pct(r) < prof.get("min_atr_pct", 0):
        add("Moves too little", extra_reason("Moves too little", r, idx_ret63, prof))
    if not mkt_ok:
        notes = "; ".join(mkt_notes) if mkt_notes else "market conditions"
        if side == "long":
            txt = (f"Market filter is off ({notes}): only quick RSI(2) dip-buys are allowed, at half size"
                   if prof["mr_in_risk_off"] else f"Market filter is off ({notes}), so this mode isn't buying")
            if ticker in C.INVERSE:
                txt = "SQQQ only signals while QQQ is below its 50-day average (it profits when the Nasdaq falls)"
        else:
            txt = f"{notes}, so no mode is shorting"
        if not setup:
            add("Market risk-off" if side == "long" else "Market too strong", txt)
    if not setups:
        if tr:
            add("Trend", tr)
        add("No setup today", no_setup_reason(r, p, side))
    elif not setup and mkt_ok:
        add("Setup not used", f"Today's setup ({', '.join(setups)}) isn't one the {prof['label']} mode trades")
    if setup and prof["need_stage2"]:
        if side == "long" and not S.stage2(r):
            add("Fails trend template", "Fails the trend template: needs price above a rising 150 and 200-day average and within 25% of its high")
        if side == "short" and not S.stage4(r):
            add("Not stage 4", "Not in a confirmed decline: needs price below a falling 150 and 200-day average")
    if setup:
        for b in S.extra_blocks(r, idx_ret63, prof, setup, side):
            add(b, extra_reason(b, r, idx_ret63, prof))
    if earn_days is not None and 0 <= earn_days <= prof["earnings_blackout"]:
        add(f"Earnings in {earn_days}d",
            f"Earnings on {fmt_day(earn)} (in {earn_days} day{'s' if earn_days != 1 else ''}) falls inside a {prof['time_stop']}-day hold: the price can gap right past the stop")
    if not liquid:
        add("Low liquidity", "Trades less than $50M a day: hard to get in and out at a fair price")
    if ns is not None:
        if side == "long" and ns < prof["news_veto"]:
            add("Negative news", f"Recent headlines lean negative (sentiment {ns:+.2f})")
        if side == "short" and ns > prof["news_veto_short"]:
            add("Positive news", f"Recent headlines lean positive (sentiment {ns:+.2f}): bad time to bet against it")
    ab = A.analyst_block(info, float(r["Close"]), side)
    if ab:
        add("Analysts disagree", ab)
    if held:
        add("Already holding", "You already have a position in it")
    if setup and plan["shares"] == 0:
        add("Stop too wide", f"The stop is {plan['stop_pct']}% away: too wide to size within {prof['risk_per_trade']*100:g}% risk")
    if setup and total < S.min_score(prof, setup):
        ctx = {"rsi": float(r["RSI"]), "rs": 100 * (float(r["Ret63"]) - idx_ret63) if idx_ret63 is not None else 0,
               "vr": float(r["Volume"] / r["VolAvg20"]) if r["VolAvg20"] else 1, "ns": ns}
        add(f"Score below {S.min_score(prof, setup)}", why_score(total, S.min_score(prof, setup), breakdown, ctx))
    if side == "long":
        ok_trend = r["Close"] > (r["SMA50"] if S.is_short_trend(ticker) else r["SMA200"])
    else:
        ok_trend = r["Close"] < r["SMA200"] and ticker not in C.NO_SHORT
    if not blocks:
        signal = "BUY" if side == "long" else "SHORT"
        why = pros(prof, side, setup, half, r, p, total, ns, earn, earn_days, info, ticker, mkt_ok, plan)
    elif ok_trend and total >= C.WATCH_SCORE:
        signal = "WATCH"
        why.insert(0, watch_line(r, side, ticker, total))
    else:
        signal = "AVOID"
        if tr and "Trend" not in blocks:
            blocks.insert(0, "Trend"); why.insert(0, tr)
        if not tr and total < C.WATCH_SCORE and not any(b.startswith("Score") for b in blocks):
            ctx = {"rsi": float(r["RSI"]), "rs": 100 * (float(r["Ret63"]) - idx_ret63) if idx_ret63 is not None else 0,
                   "vr": float(r["Volume"] / r["VolAvg20"]) if r["VolAvg20"] else 1, "ns": ns}
            blocks.append("Weak score"); why.append(why_score(total, C.WATCH_SCORE, breakdown, ctx))
    if not why:
        why = [f"{'No buy' if side == 'long' else 'No short'} today: score {total}, no rule passed cleanly"]
    return {"signal": signal, "side": side, "setup": setup or (setups[0] if setups else "-"), "blocks": blocks,
            "why": why, "plan": plan, "half_size": half, "score": int(total),
            "strong": signal in ("BUY", "SHORT") and S.is_strong(r)}


# ------------------------------------------------------------------ main
def chart_rows(df):
    d = df.iloc[-CHART_BARS:]
    rnd = lambda s: [None if pd.isna(x) else round(float(x), 2) for x in s]
    return {"d": [x.strftime("%Y-%m-%d") for x in d.index], "o": rnd(d["Open"]), "h": rnd(d["High"]),
            "l": rnd(d["Low"]), "c": rnd(d["Close"]), "v": [int(x) if x == x else 0 for x in d["Volume"]],
            "ema20": rnd(d["EMA20"]), "sma50": rnd(d["SMA50"]), "sma200": rnd(d["SMA200"]), "rsi": rnd(d["RSI"])}


def main(use_news=True):
    os.makedirs(OUT, exist_ok=True)
    bench = [C.MARKET_INDEX, C.SEMIS_INDEX]
    positions = load_positions()
    extra = [p["ticker"] for p in positions if p["ticker"] not in C.WATCHLIST]
    data = load(C.WATCHLIST + bench + extra)
    vix = yf.download(C.VOL_INDEX, period="1mo", progress=False, auto_adjust=True)
    vix_close = float(vix["Close"].squeeze().iloc[-1]) if len(vix) else None

    idx = data[C.MARKET_INDEX]
    semis = data.get(C.SEMIS_INDEX)
    semis_row = semis.iloc[-1] if semis is not None else None
    ir = idx.iloc[-1]
    regimes = {k: S.market_regime(ir, semis_row, vix_close, pf) for k, pf in C.PROFILES.items()}
    short_mkts = {k: S.short_market(ir, pf) for k, pf in C.PROFILES.items()}
    risk_on, regime_pts, regime_notes = regimes[C.ACTIVE_PROFILE]
    idx_ret63 = float(idx["Ret63"].iloc[-1])
    asof = idx.index[-1].date()

    try:
        infos = A.get_all(C.WATCHLIST) if use_news else {}
    except Exception as e:                       # analyst data is extra: never let it stop the scan
        print(f"analyst data failed: {e}")
        infos = {}
    try:
        buzz, buzz_status = SO.heat(C.WATCHLIST) if use_news else ({}, "Social data skipped")
    except Exception as e:
        print(f"social data failed: {e}")
        buzz, buzz_status = {}, "Social data unavailable right now"

    held = {p["ticker"] for p in positions}
    week_start = asof - timedelta(days=asof.weekday())
    trades_this_week = sum(1 for p in positions if date.fromisoformat(p["entry_date"]) >= week_start)

    rows, charts = [], {}
    max_rsi2 = max(pf["rsi2_max"] for pf in C.PROFILES.values())
    for t in C.WATCHLIST:
        df = data.get(t)
        if df is None:
            continue
        i = len(df) - 1
        r, p = df.iloc[i], df.iloc[i - 1]
        charts[t] = chart_rows(df)
        short = S.is_short_trend(t)
        long_setups = S.detect_setups(df, i, rsi2_max=max_rsi2, short=short)
        short_setups = [] if t in C.NO_SHORT else S.detect_short_setups(df, i, rsi2_max=max_rsi2)
        try:
            ns, heads = (N.headline_sentiment(t) if use_news else (None, []))
        except Exception:
            ns, heads = None, []
        total, breakdown = S.score(r, p, idx_ret63, regime_pts, ns)
        total_s, breakdown_s = S.score_short(r, p, idx_ret63, regime_pts, ns)
        info = infos.get(t) or {}
        earn = date.fromisoformat(info["next_earnings"]) if info.get("next_earnings") else None
        earn_days = (earn - asof).days if earn else None
        liquid = (r["Close"] * r["VolAvg20"]) >= C.MIN_AVG_DOLLAR_VOL
        per = {}
        for k, pf in C.PROFILES.items():
            ls = [s for s in long_setups if s != "RSI2" or float(r["RSI2"]) < pf["rsi2_max"]]
            ss = [s for s in short_setups if s != "RSI2 Short" or float(r["RSI2"]) > 100 - pf["rsi2_max"]]
            ron = S.ticker_risk_on(t, regimes[k][0], ir, vix_close, pf)
            lnotes = regimes[k][2] if t not in C.INVERSE else []
            sok, snotes = short_mkts[k]
            per[k] = {
                "long": evaluate(pf, "long", ls, ron, lnotes, r, p, total, breakdown, ns, earn, earn_days,
                                 t in held, liquid, idx_ret63, t, info, asof),
                "short": evaluate(pf, "short", ss, sok, snotes, r, p, total_s, breakdown_s, ns, earn, earn_days,
                                  t in held, liquid, idx_ret63, t, info, asof),
            }
        a = per[C.ACTIVE_PROFILE]["long"]
        bz = buzz.get(t) or {}
        rows.append({
            "ticker": t, "group": C.GROUP_OF.get(t, "Other"),
            "signal": a["signal"], "setup": a["setup"], "setups": long_setups, "short_setups": short_setups,
            "score": int(total), "score_short": int(total_s), "breakdown": breakdown, "breakdown_short": breakdown_s,
            "blocks": a["blocks"], "price": round(float(r["Close"]), 2),
            "change_pct": round(100 * (r["Close"] / p["Close"] - 1), 2),
            "rsi": round(float(r["RSI"]), 1), "rsi2": round(float(r["RSI2"]), 1),
            "adx": round(float(r["ADX"]), 1), "atr_pct": round(S.atr_pct(r), 1),
            "kind": "inverse 3x ETF" if t in C.INVERSE else "3x ETF" if t in C.LEVERAGED else "ETF" if t in ("SPY", "QQQ") else "stock",
            "rs_vs_qqq": round(100 * (float(r["Ret63"]) - idx_ret63), 1),
            "above_200": bool(r["Close"] > r["SMA200"]), "stage2": S.stage2(r), "stage4": S.stage4(r),
            "squeeze_on": bool(r["SqueezeOn"]),
            "pct_from_52w_high": round(100 * (float(r["Close"]) / float(r["High252"]) - 1), 1),
            "news_score": ns, "headlines": heads,
            "earnings": earn.isoformat() if earn else None, "earnings_days": earn_days,
            "past_earnings": info.get("past_earnings") or [],
            "analysis": A.analysis_summary(info, float(r["Close"])),
            "analyst": {k: info.get(k) for k in ("rating", "rating_mean", "analysts", "target", "fwd_pe",
                                                  "rev_growth", "eps_growth", "short_float")},
            "upside": A.upside(info, float(r["Close"])),
            "ta": A.technical_read(r, p, idx_ret63),
            "hot": bool(bz.get("hot")), "heat": bz.get("score", 0), "buzz": bz.get("reason", ""),
            "mentions": bz.get("mentions", 0),
            "plan": a["plan"], "profiles": per,
            "spark": [round(float(x), 2) for x in df["Close"].iloc[-60:]],
        })

    # Account rules per style and side: only as many signals as open slots / weekly allowance, best first
    for k, pf in C.PROFILES.items():
        allowed = max(0, min(pf["max_open"] - len(positions), pf["max_per_week"] - trades_this_week))
        for side, word in (("long", "BUY"), ("short", "SHORT")):
            picks = sorted([x for x in rows if x["profiles"][k][side]["signal"] == word],
                           key=lambda x: (not x["profiles"][k][side]["strong"], -x["profiles"][k][side]["score"]))
            for n, x in enumerate(picks):
                if n >= allowed:
                    e = x["profiles"][k][side]
                    e.update(signal="WATCH", strong=False)
                    e["blocks"].append("Position/weekly limit reached")
                    e["why"].append(f"Already at this mode's limit ({pf['max_open']} open, {pf['max_per_week']} new a week); "
                                    "better-ranked signals took the slots")
    for x in rows:
        a = x["profiles"][C.ACTIVE_PROFILE]["long"]
        x["signal"], x["blocks"] = a["signal"], a["blocks"]

    managed = [manage_position(p, data[p["ticker"]]) for p in positions if p["ticker"] in data]

    order = {"BUY": 0, "SHORT": 0, "WATCH": 1, "AVOID": 2}
    rows.sort(key=lambda x: (order[x["signal"]], -x["score"]))
    groups = []
    for g, ts in C.GROUPS.items():
        gr = [x for x in rows if x["group"] == g]
        if not gr:
            continue
        groups.append({"group": g, "tickers": ts, "n": len(gr),
                       "avg_change": round(sum(x["change_pct"] for x in gr) / len(gr), 2),
                       "above_200": sum(1 for x in gr if x["above_200"]),
                       "avg_rs": round(sum(x["rs_vs_qqq"] for x in gr) / len(gr), 1),
                       "hot": sum(1 for x in gr if x["hot"])})
    bt_path = os.path.join(OUT, "backtest.json")
    out = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "as_of": asof.isoformat(),
        "active_profile": C.ACTIVE_PROFILE, "direction": C.DIRECTION,
        "market": {"risk_on": bool(risk_on), "score": regime_pts, "notes": regime_notes,
                   "vix": round(vix_close, 2) if vix_close else None,
                   "qqq": round(float(ir["Close"]), 2),
                   "qqq_vs_200": round(100 * (ir["Close"] / ir["SMA200"] - 1), 1),
                   "qqq_vs_50": round(100 * (ir["Close"] / ir["SMA50"] - 1), 1),
                   "dist_days": int(ir["Dist25"]),
                   "profiles": {k: {"risk_on": bool(v[0]), "notes": v[2],
                                    "short_ok": bool(short_mkts[k][0]), "short_notes": short_mkts[k][1]}
                                for k, v in regimes.items()}},
        "account": {"size": C.ACCOUNT_SIZE, "risk_pct": C.RISK_PER_TRADE * 100,
                    "open_positions": len(positions), "max_positions": C.MAX_OPEN_POSITIONS,
                    "trades_this_week": trades_this_week, "max_per_week": C.MAX_NEW_TRADES_PER_WEEK},
        "groups": groups, "social_status": buzz_status,
        "positions": managed,
        "signals": rows,
        "backtest": json.load(open(bt_path)) if os.path.exists(bt_path) else None,
    }
    with open(os.path.join(OUT, "signals.json"), "w") as f:
        json.dump(out, f, indent=1, default=str)
    with open(os.path.join(OUT, "charts.json"), "w") as f:
        json.dump(charts, f, separators=(",", ":"))
    summ = []
    for k in C.PROFILES:
        nb = sum(1 for x in rows if x["profiles"][k]["long"]["signal"] == "BUY")
        nsh = sum(1 for x in rows if x["profiles"][k]["short"]["signal"] == "SHORT")
        summ.append(f"{k}: {'ON' if regimes[k][0] else 'OFF'} {nb} BUY/{nsh} SHORT")
    print(f"as of {asof} | " + " | ".join(summ) + f" | {len(managed)} positions | hot: "
          + ", ".join(x["ticker"] for x in rows if x["hot"]))
    return out


if __name__ == "__main__":
    main(use_news="--no-news" not in sys.argv)
