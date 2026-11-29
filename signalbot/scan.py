"""Daily scan (v2): run after the close. Writes output/signals.json.
Every stock is scored once and then judged under each trading style in config.PROFILES.

    python scan.py            # scan watchlist + check positions
    python scan.py --no-news  # skip headline fetch (faster)
"""
import json, sys, os
from datetime import datetime, date, timedelta
import pandas as pd
import yfinance as yf

import config as C
import indicators as I
import strategy as S
import news as N

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "output")


def load(tickers, period="2y"):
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


def next_earnings(t):
    try:
        cal = yf.Ticker(t).calendar
        d = cal.get("Earnings Date") if isinstance(cal, dict) else None
        if d:
            d = d[0] if isinstance(d, list) else d
            return pd.Timestamp(d).date()
    except Exception:
        pass
    return None


def load_positions():
    p = os.path.join(HERE, "positions.json")
    if not os.path.exists(p):
        return []
    with open(p) as f:
        return json.load(f).get("positions", [])


def manage_position(pos, df):
    """Strict exit rules for an open position (uses the style it was entered under)."""
    prof = C.PROFILES.get(pos.get("profile") or C.ACTIVE_PROFILE, C.PROFILES[C.ACTIVE_PROFILE])
    setup = pos.get("setup")
    mr = setup in C.MEAN_REVERSION
    r = df.iloc[-1]
    entry, stop = float(pos["entry"]), float(pos["stop"])
    risk = entry - float(pos.get("initial_stop", stop))
    price = float(r["Close"])
    since = df[df.index >= pd.Timestamp(pos["entry_date"])]
    days = int(len(since) - 1)
    r_mult = (price - entry) / risk if risk > 0 else 0
    target_r = prof["target_r"]
    target = entry + target_r * risk
    high_since = float(since["High"].max()) if len(since) else price
    action, reason, new_stop = "HOLD", "Inside plan", stop
    time_stop = C.MR_TIME_STOP if mr else prof["time_stop"]
    if float(r["Low"]) <= stop:
        action, reason = "SELL", f"Stop {stop:.2f} hit"
    elif mr and price > float(r["SMA5"]):
        action, reason = "SELL", "Closed above 5-day average (RSI2 exit)"
    elif not mr and float(r["High"]) >= target:
        action, reason = "SELL", f"Target {target:.2f} (+{target_r:g}R) hit"
    elif days >= time_stop:
        action, reason = "SELL", f"Time stop: {days} trading days"
    elif not mr and price < float(r["EMA50"]):
        action, reason = "SELL", "Closed below 50 EMA (trend broken)"
    elif not mr and high_since >= entry + C.BREAKEVEN_AT_R * risk:
        cand = entry
        if prof["trail"]:
            cand = max(entry, high_since - C.CHANDELIER_ATR * float(r["ATR"]))
        if cand > stop + 0.005:
            why = "chandelier trail" if cand > entry else "breakeven"
            action, reason, new_stop = "RAISE STOP", f"Reached +{(high_since-entry)/risk:.1f}R: move stop to {cand:.2f} ({why})", cand
    return {"ticker": pos["ticker"], "entry": entry, "price": round(price, 2),
            "shares": pos.get("shares"), "stop": round(new_stop, 2), "target": round(target, 2),
            "r_multiple": round(r_mult, 2), "days_held": days, "action": action, "reason": reason,
            "profile": prof["label"], "setup": setup or "-",
            "pnl": round((price - entry) * float(pos.get("shares", 0)), 2)}


def evaluate(prof, setups, risk_on, r, total, ns, earn_days, held, liquid):
    """Signal for one style on one stock."""
    setup, half = S.pick_setup(setups, prof, risk_on)
    plan = S.trade_plan(r, prof, setup, half)
    blocks = []
    if not setups:
        blocks.append("No setup today")
    elif not setup:
        if not any(s in prof["setups"] for s in setups):
            blocks.append(f"Setup not used in this style ({', '.join(setups)})")
        elif prof["mr_in_risk_off"]:
            blocks.append("Market risk-off (only RSI2 bounces allowed)")
        else:
            blocks.append("Market risk-off")
    if not setups and not risk_on:
        blocks.append("Market risk-off")
    if setup and prof["need_stage2"] and not S.stage2(r):
        blocks.append("Fails Minervini trend template")
    if earn_days is not None and 0 <= earn_days <= prof["earnings_blackout"]:
        blocks.append(f"Earnings in {earn_days}d")
    if not liquid:
        blocks.append("Low liquidity")
    if ns is not None and ns < prof["news_veto"]:
        blocks.append("Negative news")
    if held:
        blocks.append("Already holding")
    if setup and plan["shares"] == 0:
        blocks.append("Stop too wide for risk limit")
    if setup and total < S.min_score(prof, setup):
        blocks.append(f"Score below {S.min_score(prof, setup)}")
    if not blocks:
        signal = "BUY"
    elif r["Close"] > r["SMA200"] and total >= C.WATCH_SCORE:
        signal = "WATCH"
    else:
        signal = "AVOID"
    return {"signal": signal, "setup": setup or (setups[0] if setups else "-"), "blocks": blocks,
            "plan": plan, "half_size": half}


def main(use_news=True):
    os.makedirs(OUT, exist_ok=True)
    bench = [C.MARKET_INDEX, C.SEMIS_INDEX]
    data = load(C.WATCHLIST + bench)
    vix = yf.download(C.VOL_INDEX, period="1mo", progress=False, auto_adjust=True)
    vix_close = float(vix["Close"].squeeze().iloc[-1]) if len(vix) else None

    idx = data[C.MARKET_INDEX]
    semis = data.get(C.SEMIS_INDEX)
    semis_row = semis.iloc[-1] if semis is not None else None
    regimes = {k: S.market_regime(idx.iloc[-1], semis_row, vix_close, pf) for k, pf in C.PROFILES.items()}
    risk_on, regime_pts, regime_notes = regimes[C.ACTIVE_PROFILE]
    idx_ret63 = float(idx["Ret63"].iloc[-1])
    asof = idx.index[-1].date()

    positions = load_positions()
    held = {p["ticker"] for p in positions}
    week_start = asof - timedelta(days=asof.weekday())
    trades_this_week = sum(1 for p in positions if date.fromisoformat(p["entry_date"]) >= week_start)

    rows = []
    for t in C.WATCHLIST:
        df = data.get(t)
        if df is None:
            continue
        i = len(df) - 1
        r, p = df.iloc[i], df.iloc[i - 1]
        setups = S.detect_setups(df, i, rsi2_max=max(pf["rsi2_max"] for pf in C.PROFILES.values()))
        ns, heads = (N.headline_sentiment(t) if use_news else (None, []))
        total, breakdown = S.score(r, p, idx_ret63, regime_pts, ns)
        earn = next_earnings(t)
        earn_days = (earn - asof).days if earn else None
        liquid = (r["Close"] * r["VolAvg20"]) >= C.MIN_AVG_DOLLAR_VOL
        per = {}
        for k, pf in C.PROFILES.items():
            ss = [s for s in setups if s != "RSI2" or float(r["RSI2"]) < pf["rsi2_max"]]
            per[k] = evaluate(pf, ss, regimes[k][0], r, total, ns, earn_days, t in held, liquid)
        a = per[C.ACTIVE_PROFILE]
        rows.append({
            "ticker": t, "signal": a["signal"], "setup": a["setup"], "setups": setups,
            "score": int(total), "breakdown": breakdown, "blocks": a["blocks"],
            "price": round(float(r["Close"]), 2),
            "change_pct": round(100 * (r["Close"] / p["Close"] - 1), 2),
            "rsi": round(float(r["RSI"]), 1), "rsi2": round(float(r["RSI2"]), 1),
            "adx": round(float(r["ADX"]), 1),
            "rs_vs_qqq": round(100 * (float(r["Ret63"]) - idx_ret63), 1),
            "above_200": bool(r["Close"] > r["SMA200"]), "stage2": S.stage2(r),
            "squeeze_on": bool(r["SqueezeOn"]),
            "pct_from_52w_high": round(100 * (float(r["Close"]) / float(r["High252"]) - 1), 1),
            "news_score": ns, "headlines": heads,
            "earnings": earn.isoformat() if earn else None, "plan": a["plan"],
            "profiles": per,
            "spark": [round(float(x), 2) for x in df["Close"].iloc[-60:]],
        })

    # Enforce account rules per style: only as many BUYs as open slots / weekly allowance, best first
    for k, pf in C.PROFILES.items():
        allowed = max(0, min(pf["max_open"] - len(positions), pf["max_per_week"] - trades_this_week))
        buys = sorted([x for x in rows if x["profiles"][k]["signal"] == "BUY"], key=lambda x: -x["score"])
        for n, x in enumerate(buys):
            if n >= allowed:
                x["profiles"][k]["signal"] = "WATCH"
                x["profiles"][k]["blocks"].append("Position/weekly limit reached")
    for x in rows:
        a = x["profiles"][C.ACTIVE_PROFILE]
        x["signal"], x["blocks"] = a["signal"], a["blocks"]

    managed = [manage_position(p, data[p["ticker"]]) for p in positions if p["ticker"] in data]

    order = {"BUY": 0, "WATCH": 1, "AVOID": 2}
    best = lambda x: min(order[v["signal"]] for v in x["profiles"].values())
    rows.sort(key=lambda x: (order[x["signal"]], best(x), -x["score"]))
    bt_path = os.path.join(OUT, "backtest.json")
    ir = idx.iloc[-1]
    out = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "as_of": asof.isoformat(),
        "active_profile": C.ACTIVE_PROFILE,
        "market": {"risk_on": bool(risk_on), "score": regime_pts, "notes": regime_notes,
                   "vix": round(vix_close, 2) if vix_close else None,
                   "qqq": round(float(ir["Close"]), 2),
                   "qqq_vs_200": round(100 * (ir["Close"] / ir["SMA200"] - 1), 1),
                   "qqq_vs_50": round(100 * (ir["Close"] / ir["SMA50"] - 1), 1),
                   "dist_days": int(ir["Dist25"]),
                   "profiles": {k: {"risk_on": bool(v[0]), "notes": v[2]} for k, v in regimes.items()}},
        "account": {"size": C.ACCOUNT_SIZE, "risk_pct": C.RISK_PER_TRADE * 100,
                    "open_positions": len(positions), "max_positions": C.MAX_OPEN_POSITIONS,
                    "trades_this_week": trades_this_week, "max_per_week": C.MAX_NEW_TRADES_PER_WEEK},
        "positions": managed,
        "signals": rows,
        "backtest": json.load(open(bt_path)) if os.path.exists(bt_path) else None,
    }
    with open(os.path.join(OUT, "signals.json"), "w") as f:
        json.dump(out, f, indent=1, default=str)
    summ = []
    for k in C.PROFILES:
        nb = sum(1 for x in rows if x["profiles"][k]["signal"] == "BUY")
        nw = sum(1 for x in rows if x["profiles"][k]["signal"] == "WATCH")
        summ.append(f"{k}: {'ON' if regimes[k][0] else 'OFF'} {nb} BUY/{nw} WATCH")
    print(f"as of {asof} | " + " | ".join(summ) + f" | {len(managed)} positions")
    return out


if __name__ == "__main__":
    main(use_news="--no-news" not in sys.argv)
