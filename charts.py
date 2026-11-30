"""Live charts for the dashboard: pulled fresh from Yahoo Finance whenever a chart is opened
(and every 20 seconds while it stays open), not from the last scan.

Ranges:
  1d  today in 5-minute candles, with VWAP (the last session when the market is closed)
  5d  last 5 days in 15-minute candles, with VWAP per day
  3m  daily candles incl. today's live candle, 20 EMA / 50 / 200-day averages
  1y  the same over a year
"""
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf

import indicators as I

ET = ZoneInfo("America/New_York")
RANGES = {"1d": ("5d", "5m"), "5d": ("5d", "15m"), "3m": ("2y", "1d"), "1y": ("2y", "1d")}
TTL = 15                      # seconds: several viewers / refreshes share one download
_cache = {}


def _rnd(s):
    return [None if (x is None or (isinstance(x, float) and np.isnan(x))) else round(float(x), 2) for x in s]


def _vwap_by_day(b):
    v = b["Volume"].replace(0, np.nan).fillna(1)
    tp = (b["High"] + b["Low"] + b["Close"]) / 3
    day = b.index.date
    return (tp * v).groupby(day).cumsum() / v.groupby(day).cumsum()


def market_open(now=None):
    now = now or datetime.now(ET)
    return now.weekday() < 5 and (now.hour, now.minute) >= (9, 30) and now.hour < 16


def fetch(ticker, rng="3m"):
    rng = rng if rng in RANGES else "3m"
    key = (ticker, rng)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    period, interval = RANGES[rng]
    df = yf.Ticker(ticker).history(period=period, interval=interval, prepost=False, auto_adjust=True)
    if df is None or df.empty:
        raise RuntimeError(f"Yahoo Finance returned no prices for {ticker}")
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
    idx = df.index.tz_convert(ET) if df.index.tz is not None else df.index.tz_localize(ET)
    df = df.set_axis(idx)
    intraday = interval != "1d"
    if intraday:
        df = df.between_time("09:30", "15:59")
        if rng == "1d":
            df = df[df.index.date == df.index[-1].date()]          # today, or the last session
        out = {"d": [x.strftime("%Y-%m-%d %H:%M") for x in df.index], "vwap": _rnd(_vwap_by_day(df)),
               "ema20": _rnd(I.ema(df["Close"], 20)), "sma50": [None] * len(df), "sma200": [None] * len(df),
               "rsi": _rnd(I.rsi(df["Close"]))}
    else:
        full = I.add_all(df.set_axis(df.index.tz_localize(None).normalize()))
        n = 63 if rng == "3m" else 252
        d = full.iloc[-n:]
        df = df.iloc[-n:]
        out = {"d": [x.strftime("%Y-%m-%d") for x in d.index], "vwap": None, "ema20": _rnd(d["EMA20"]),
               "sma50": _rnd(d["SMA50"]), "sma200": _rnd(d["SMA200"]), "rsi": _rnd(d["RSI"])}
    out.update({"o": _rnd(df["Open"]), "h": _rnd(df["High"]), "l": _rnd(df["Low"]), "c": _rnd(df["Close"]),
                "v": [int(x) if x == x else 0 for x in df["Volume"]]})
    # last price and change vs the previous session's close
    last = float(df["Close"].iloc[-1])
    daily = yf.Ticker(ticker).history(period="5d", interval="1d", auto_adjust=True) if intraday else None
    if daily is not None and len(daily) >= 2:
        dix = daily.index.tz_convert(ET).date if daily.index.tz is not None else daily.index.date
        prev = daily["Close"][[x < df.index[-1].date() for x in dix]]
        prev_close = float(prev.iloc[-1]) if len(prev) else None
    elif not intraday and len(df) >= 2:
        prev_close = float(df["Close"].iloc[-2])
    else:
        prev_close = None
    now = datetime.now(ET)
    res = {"ok": True, "ticker": ticker, "range": rng, "intraday": intraday, **out,
           "last": round(last, 2), "prev_close": round(prev_close, 2) if prev_close else None,
           "change_pct": round(100 * (last / prev_close - 1), 2) if prev_close else None,
           "last_bar": df.index[-1].strftime("%Y-%m-%d %H:%M" if intraday else "%Y-%m-%d"),
           "market_open": market_open(now), "updated": now.strftime("%H:%M:%S"),
           "source": "Yahoo Finance (live, about 1 minute behind at most)"}
    _cache[key] = (time.time(), res)
    return res
