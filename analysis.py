"""Analyst ratings, fundamentals, earnings dates and a plain-English technical read.

Analyst + fundamentals come from Yahoo Finance and are cached for a day in
output/info_cache.json, so a scan doesn't re-download them every time.
None of this can be replayed historically, so the backtest doesn't use it.
"""
import json, os, time
from datetime import date
import pandas as pd
import yfinance as yf

import config as C

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "output", "info_cache.json")
ETFS = {"SPY", "QQQ", "TQQQ", "SQQQ", "SMH"}
RATING = {"strong_buy": "Strong Buy", "buy": "Buy", "hold": "Hold", "underperform": "Underperform",
          "sell": "Sell", "strong_sell": "Strong Sell", "none": None}


def _load_cache():
    try:
        with open(CACHE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_cache(c):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE, "w") as f:
        json.dump(c, f)


def _num(x):
    try:
        x = float(x)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def fetch(ticker):
    """Analyst view, a few fundamentals, and earnings dates (past + next) for one ticker."""
    out = {"rating": None, "rating_mean": None, "analysts": None, "target": None,
           "fwd_pe": None, "rev_growth": None, "eps_growth": None, "margin": None,
           "short_float": None, "next_earnings": None, "past_earnings": []}
    if ticker in ETFS:
        return out
    tk = yf.Ticker(ticker)
    try:
        i = tk.info or {}
        out.update({
            "rating": RATING.get(i.get("recommendationKey") or "none"),
            "rating_mean": _num(i.get("recommendationMean")),
            "analysts": i.get("numberOfAnalystOpinions"),
            "target": _num(i.get("targetMeanPrice")),
            "fwd_pe": _num(i.get("forwardPE")),
            "rev_growth": _num(i.get("revenueGrowth")),
            "eps_growth": _num(i.get("earningsGrowth")),
            "margin": _num(i.get("profitMargins")),
            "short_float": _num(i.get("shortPercentOfFloat")),
        })
    except Exception:
        pass
    today = date.today()
    try:
        ed = tk.get_earnings_dates(limit=12)
        if ed is not None and len(ed):
            days = sorted({pd.Timestamp(x).date() for x in ed.index})
            fut = [d for d in days if d >= today]
            out["next_earnings"] = fut[0].isoformat() if fut else None
            surprise = {}
            if "Surprise(%)" in ed.columns:
                for ix, v in ed["Surprise(%)"].items():
                    if v == v:
                        surprise[pd.Timestamp(ix).date().isoformat()] = round(float(v), 1)
            out["past_earnings"] = [{"date": d.isoformat(), "surprise": surprise.get(d.isoformat())}
                                    for d in days if d < today][-4:]
    except Exception:
        pass
    if not out["next_earnings"]:
        try:
            cal = tk.calendar
            d = cal.get("Earnings Date") if isinstance(cal, dict) else None
            if d:
                d = d[0] if isinstance(d, list) else d
                out["next_earnings"] = pd.Timestamp(d).date().isoformat()
        except Exception:
            pass
    return out


def get_all(tickers, max_age_hours=20):
    cache = _load_cache()
    now = time.time()
    res = {}
    for t in tickers:
        hit = cache.get(t)
        if hit and now - hit.get("_ts", 0) < max_age_hours * 3600:
            res[t] = hit
            continue
        try:
            v = fetch(t)
        except Exception:
            v = dict(hit) if hit else {}
        v["_ts"] = now
        cache[t] = v
        res[t] = v
    _save_cache(cache)
    return res


def upside(info, price):
    if not info or not info.get("target") or not price:
        return None
    return round(100 * (info["target"] / price - 1), 1)


def analyst_block(info, price, side):
    """Plain reason text if the analyst view argues against this trade, else None."""
    if not info or info.get("rating_mean") is None or not info.get("analysts"):
        return None
    m, up = info["rating_mean"], upside(info, price)
    if side == "long" and m >= C.ANALYST_SELL_MEAN:
        return f"Analysts rate it {info.get('rating') or 'Underperform'} ({m:.1f} on a 1-5 scale)"
    if side == "short" and m <= C.ANALYST_STRONGBUY_MEAN and up is not None and up >= C.ANALYST_SHORT_UPSIDE:
        return f"Analysts rate it {info.get('rating') or 'Strong Buy'} with a target {up:.0f}% above the price"
    return None


def analysis_summary(info, price):
    """One short line: analyst rating, target, and growth."""
    if not info or not (info.get("rating") or info.get("target")):
        return None
    bits = []
    if info.get("rating"):
        bits.append(f"Analysts: {info['rating']}" + (f" ({info['analysts']})" if info.get("analysts") else ""))
    up = upside(info, price)
    if info.get("target"):
        bits.append(f"12-mo target ${info['target']:,.0f} ({'+' if up and up > 0 else ''}{up:.0f}%)" if up is not None
                    else f"12-mo target ${info['target']:,.0f}")
    if info.get("rev_growth") is not None:
        bits.append(f"revenue {'+' if info['rev_growth'] >= 0 else ''}{100*info['rev_growth']:.0f}% y/y")
    if info.get("fwd_pe"):
        bits.append(f"fwd P/E {info['fwd_pe']:.0f}")
    return " · ".join(bits)


def technical_read(r, p, idx_ret63):
    """A few plain-English lines describing the chart, like an analyst's notes."""
    c = float(r["Close"])
    lines = []
    if c > r["SMA200"] and r["SMA50"] > r["SMA200"]:
        trend = "Uptrend: above the 50 and 200-day averages"
    elif c < r["SMA200"] and r["SMA50"] < r["SMA200"]:
        trend = "Downtrend: below the 50 and 200-day averages"
    elif c > r["SMA200"]:
        trend = "Above the 200-day but the trend is mixed"
    else:
        trend = "Below the 200-day; trend is mixed"
    adx = float(r["ADX"])
    trend += f" (trend strength ADX {adx:.0f}: {'strong' if adx > 25 else 'weak' if adx < 18 else 'moderate'})"
    lines.append(trend)
    rsi = float(r["RSI"])
    zone = ("overbought" if rsi >= 70 else "oversold" if rsi <= 30 else
            "bullish momentum" if rsi >= 55 else "bearish momentum" if rsi <= 45 else "neutral")
    macd = "MACD rising" if r["MACDhist"] > p["MACDhist"] else "MACD falling"
    lines.append(f"RSI {rsi:.0f} ({zone}); {macd}")
    sup = max(float(r["Low20"]), float(r["SMA50"])) if c > r["SMA50"] else float(r["Low20"])
    res = float(r["High20"]) if c < float(r["High20"]) * 0.995 else float(r["High252"])
    lines.append(f"Support near ${sup:,.2f}; resistance near ${res:,.2f}")
    if bool(r["SqueezeOn"]):
        lines.append("Volatility squeeze: a big move is building")
    rs = 100 * (float(r["Ret63"]) - idx_ret63) if idx_ret63 is not None else 0
    if abs(rs) >= 0.05:
        lines.append(f"{'Beating' if rs >= 0 else 'Lagging'} QQQ by {abs(rs):.1f}% over 3 months")
    return lines
