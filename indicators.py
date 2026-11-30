import numpy as np
import pandas as pd


def sma(s, n):
    return s.rolling(n).mean()


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def macd(close, fast=12, slow=26, sig=9):
    line = ema(close, fast) - ema(close, slow)
    signal = ema(line, sig)
    return line, signal, line - signal


def atr(df, n=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def adx(df, n=14):
    h, l = df["High"], df["Low"]
    up, dn = h.diff(), -l.diff()
    plus = np.where((up > dn) & (up > 0), up, 0.0)
    minus = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(df, n)
    pdi = 100 * pd.Series(plus, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    mdi = 100 * pd.Series(minus, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def add_all(df):
    df = df.copy()
    c = df["Close"]
    df["SMA5"] = sma(c, 5)
    df["SMA20"] = sma(c, 20)
    df["SMA50"] = sma(c, 50)
    df["SMA150"] = sma(c, 150)
    df["SMA200"] = sma(c, 200)
    df["SMA200_1mo"] = df["SMA200"].shift(21)        # for "200-day rising"
    df["EMA20"] = ema(c, 20)
    df["EMA50"] = ema(c, 50)
    df["RSI"] = rsi(c)
    df["RSI2"] = rsi(c, 2)                           # Connors
    df["MACD"], df["MACDsig"], df["MACDhist"] = macd(c)
    df["ATR"] = atr(df)
    df["ADX"] = adx(df)
    df["VolAvg20"] = df["Volume"].rolling(20).mean()
    df["High20"] = df["High"].rolling(20).max()
    df["Low10"] = df["Low"].rolling(10).min()
    df["High10"] = df["High"].rolling(10).max()          # short-side swing stop
    df["Low20"] = df["Low"].rolling(20).min()            # breakdown level
    df["High252"] = df["High"].rolling(252, min_periods=200).max()
    df["Low252"] = df["Low"].rolling(252, min_periods=200).min()
    df["Ret63"] = c.pct_change(63)
    # TTM squeeze: Bollinger(20, 2) inside Keltner(20 EMA +/- 1.5 ATR)
    sd = c.rolling(20).std()
    bb_up, bb_dn = df["SMA20"] + 2 * sd, df["SMA20"] - 2 * sd
    kc_up, kc_dn = df["EMA20"] + 1.5 * df["ATR"], df["EMA20"] - 1.5 * df["ATR"]
    df["SqueezeOn"] = (bb_up < kc_up) & (bb_dn > kc_dn)
    df["SqueezeBars"] = df["SqueezeOn"].astype(int).rolling(6).sum()
    # Crabel NR7 / inside day
    rng = df["High"] - df["Low"]
    df["NR7"] = rng <= rng.rolling(7).min()
    df["Inside"] = (df["High"] <= df["High"].shift()) & (df["Low"] >= df["Low"].shift())
    # O'Neil distribution day: down > 0.2% on higher volume than the day before
    dist = (c < c.shift() * 0.998) & (df["Volume"] > df["Volume"].shift())
    df["Dist25"] = dist.astype(int).rolling(25).sum()
    return df
