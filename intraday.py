"""Day trades: the gap-down rebound (held a few hours, out by the close).

THE SETUP (the only intraday method that held up in testing on this watchlist)
  1. A big tech stock that's in an uptrend (yesterday's close above its 50-day average)
  2. opens 3.5% or more BELOW yesterday's close (a gap down),
  3. trades below VWAP, then a 5-minute candle closes back ABOVE VWAP between 9:45 and 11:30.
  -> Buy at the next candle. Stop just under the day's low. Target = yesterday's close (the gap
     fills). If neither is hit, sell at 3:55pm. Never held overnight.

WHAT WAS TESTED AND DROPPED (Nov 2026 data)
  * Gap-and-go (gap up 2%+ on heavy volume, buy the first 5-min high): lost money over 2 years.
  * 5-minute opening range breakout (Zarattini/Aziz style): unstable, lost money in half the test.
  * The same rebound on 20 more volatile names (COIN, MSTR, SMCI, HOOD, ...): lost money.

    python intraday.py --backtest     re-test the rule on the last 60 days of 5-minute bars
"""
import json, math, os, sys
from datetime import datetime, timedelta, time as dtime

import numpy as np
import pandas as pd

import config as C

GAP = getattr(C, "DAY_GAP", 0.035)          # gap down of at least 3.5%
WINDOW_END = dtime(11, 30)                  # reclaim must happen by 11:30
FIRST_BAR = 3                               # not before the 9:45 candle
SELL_BY = dtime(15, 55)
COST = 0.0003

# Results of the tests (kept here so the dashboard can show them; re-run --backtest to refresh the 60-day part)
TESTED = {
    "hourly_2y": {"label": "2 years, hourly bars", "trades": 104, "win_rate": 51.9, "avg_r": 0.07,
                  "first_year_avg_r": 0.04, "second_year_avg_r": 0.09},
    "dropped": [
        "Gap-and-go (buy gap-ups of 2%+ on heavy volume at the first 5-min high): lost money over 2 years",
        "5-minute opening range breakout: profitable in one half of the test, losing in the other",
        "The same rebound on 20 more volatile stocks (COIN, MSTR, SMCI, HOOD...): lost money",
        "Selling after 3 hours instead of holding to the gap fill or the close: the edge disappeared",
    ],
}


def _et(idx):
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    return idx.tz_convert(et) if idx.tz is not None else idx.tz_localize("UTC").tz_convert(et)


def to_5m(mbars):
    """1-minute bars (any session) -> today's regular-session 5-minute bars."""
    if mbars is None or not len(mbars):
        return None
    b = mbars.set_axis(_et(mbars.index))
    day = b.index[-1].date()
    b = b[b.index.date == day]
    reg = b.between_time("09:30", "15:59")
    if not len(reg):
        return None
    r = reg.resample("5min", label="left", closed="left").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna(subset=["Open"])
    return r


def vwap(b):
    v = b["Volume"].replace(0, np.nan).fillna(1)
    tp = (b["High"] + b["Low"] + b["Close"]) / 3
    return (tp * v).cumsum() / v.cumsum()


def day_trades_used(log, today):
    """Day trades opened in the last 5 business days (US pattern-day-trader rule)."""
    start = (pd.Timestamp(today) - pd.offsets.BDay(4)).date()
    return sum(1 for d in (log or []) if start <= pd.Timestamp(d).date() <= today)


def analyze(ticker, mbars, daily, now, account=None, used=0):
    """One ticker's day-trade status right now. daily = completed daily bars with indicators."""
    account = account or C.ACCOUNT_SIZE
    out = {"ticker": ticker, "group": C.GROUP_OF.get(ticker, "Other"), "status": "NO SETUP", "why": [],
           "gap_pct": None, "price": None, "plan": None, "chart": None}
    if daily is None or len(daily) < 60:
        out["why"].append("Not enough daily history")
        return out
    raw = mbars.set_axis(_et(mbars.index)) if mbars is not None and len(mbars) else None
    b = to_5m(mbars)
    session = (raw.index[-1].date() if raw is not None else now.date())
    prev = daily[daily.index.date < session]
    if len(prev) < 50:
        return out
    pc = float(prev["Close"].iloc[-1])
    sma50 = float(prev["Close"].rolling(50).mean().iloc[-1])
    import indicators as I
    atr = float(prev["ATR"].iloc[-1]) if "ATR" in prev else float(I.atr(prev).iloc[-1])
    uptrend = pc > sma50
    out.update(prev_close=round(pc, 2), sma50=round(sma50, 2), uptrend=bool(uptrend), session=session.isoformat())
    if b is None:                                            # pre-market only
        if raw is None or not len(raw):
            out["why"].append("No prices yet today")
            return out
        last = float(raw["Close"].iloc[-1])
        gap = last / pc - 1
        out.update(gap_pct=round(100 * gap, 2), price=round(last, 2))
        if gap <= -GAP and uptrend:
            out["status"] = "PRE-MARKET"
            out["why"] = [f"Down {abs(100*gap):.1f}% before the open in an uptrend: on the list for 9:30",
                          f"At the open it needs a 5-minute close back above VWAP between 9:45 and 11:30"]
        else:
            out["why"] = [_no_setup_reason(gap, uptrend, pc, sma50)]
        return out
    vw = vwap(b)
    gap = float(b["Open"].iloc[0]) / pc - 1
    price = float(b["Close"].iloc[-1])
    out.update(gap_pct=round(100 * gap, 2), price=round(price, 2),
               chart={"t": [x.strftime("%H:%M") for x in b.index], "c": [round(float(x), 2) for x in b["Close"]],
                      "h": [round(float(x), 2) for x in b["High"]], "l": [round(float(x), 2) for x in b["Low"]],
                      "vwap": [round(float(x), 2) for x in vw]})
    if not (gap <= -GAP and uptrend):
        out["why"].append(_no_setup_reason(gap, uptrend, pc, sma50))
        return out
    # completed candles only (the last one may still be forming)
    live_session = session == now.date() and now.time() < dtime(16, 0)
    done = len(b) - 1 if live_session and b.index[-1] + timedelta(minutes=5) > now else len(b)
    below, reclaim = False, None
    for j in range(1, min(done, 24)):
        if b.index[j].time() >= WINDOW_END:
            break
        c = float(b["Close"].iloc[j])
        if c < vw.iloc[j]:
            below = True
        if j >= FIRST_BAR and below and c > vw.iloc[j]:
            reclaim = j
            break
    head = f"Gapped down {abs(100*gap):.1f}% at the open in an uptrend (above its 50-day average ${sma50:,.2f})"
    if reclaim is None:
        window_open = live_session and now.time() < WINDOW_END
        if window_open:
            out["status"] = "WAITING"
            out["why"] = [head, f"Now ${price:,.2f}, VWAP ${float(vw.iloc[-1]):,.2f}. Buy signal if a 5-minute candle "
                          f"closes above VWAP before 11:30"]
        else:
            out["status"] = "NO TRADE"
            out["why"] = [head, "Never closed back above VWAP before 11:30: sellers stayed in control, so no trade"]
        return out
    lod = float(b["Low"].iloc[:reclaim + 1].min())
    stop = lod - 0.05 * atr
    entry = float(b["Open"].iloc[reclaim + 1]) if reclaim + 1 < len(b) else price
    target = pc
    t_reclaim = b.index[reclaim]
    if target <= entry:
        out["status"] = "NO TRADE"
        out["why"] = [head, "The gap had already filled by the time it reclaimed VWAP: nothing left to gain"]
        return out
    risk = entry - stop
    shares = math.floor(account * getattr(C, "DAY_RISK", 0.01) / risk) if risk > 0 else 0
    shares = max(0, min(shares, math.floor(account * getattr(C, "DAY_MAX_POSITION", 0.5) / entry)))
    plan = {"entry": round(entry, 2), "stop": round(stop, 2), "target": round(target, 2),
            "shares": shares, "risk_dollars": round(shares * risk, 2),
            "reward_risk": round((target - entry) / risk, 2) if risk > 0 else None,
            "stop_pct": round(100 * risk / entry, 2), "sell_by": "3:55pm",
            "triggered_at": (t_reclaim + timedelta(minutes=5)).strftime("%H:%M")}
    out["plan"] = plan
    why = [head,
           f"Closed back above VWAP (${float(vw.iloc[reclaim]):,.2f}) on the {t_reclaim:%H:%M} candle: buyers took control",
           f"Buy ~${entry:,.2f}, stop ${stop:,.2f} (just under today's low ${lod:,.2f}), target ${target:,.2f} "
           f"= yesterday's close, where the gap fills ({plan['reward_risk']}R)",
           "Sell at 3:55pm if neither is hit. Never hold it overnight"]
    after = b.iloc[reclaim + 1:done] if reclaim + 1 < done else b.iloc[0:0]
    hit_stop = after.index[after["Low"] <= stop]
    hit_tgt = after.index[after["High"] >= target]
    fresh = live_session and reclaim >= done - 2 and now.time() < dtime(12, 0)
    if len(hit_stop) and (not len(hit_tgt) or hit_stop[0] <= hit_tgt[0]):
        out["status"] = "STOPPED"
        why.append(f"Hit the stop at {hit_stop[0]:%H:%M}")
    elif len(hit_tgt):
        out["status"] = "TARGET HIT"
        why.append(f"Filled the gap (target) at {hit_tgt[0]:%H:%M}")
    elif fresh:
        out["status"] = "BUY NOW"
    elif live_session:
        out["status"] = "IN PLAY"
        why.append(f"Signal fired at {plan['triggered_at']}; now ${price:,.2f}. Late entries get a worse price for the same stop")
    else:
        out["status"] = "CLOSED"
        why.append(f"Session over: closed at ${price:,.2f}")
    if account < 25000 and used >= 3 and out["status"] in ("BUY NOW", "IN PLAY"):
        why.append("You've used 3 day trades in the last 5 business days: under $25k a 4th gets the account "
                   "flagged as a pattern day trader, so skip this one")
        out["pdt_block"] = True
    out["why"] = why
    return out


def _no_setup_reason(gap, uptrend, pc, sma50):
    if gap > -GAP:
        if gap >= 0.02:
            return (f"Gapped UP {100*gap:.1f}%: gap-and-go buys lost money in testing, so gap-ups aren't traded")
        return f"Opened {100*gap:+.1f}% vs yesterday: needs a gap down of {100*GAP:.1f}% or more"
    return (f"Gapped down {abs(100*gap):.1f}% but it's in a downtrend (yesterday ${pc:,.2f} is below its 50-day "
            f"average ${sma50:,.2f}): falling stocks keep falling, so no rebound buy")


def scan_session(feed_daily, mbars_by_ticker, now, account=None, log=None):
    used = day_trades_used(log, now.date())
    rows = []
    for t in C.WATCHLIST:
        try:
            rows.append(analyze(t, mbars_by_ticker.get(t), feed_daily.get(t), now, account, used))
        except Exception as e:
            rows.append({"ticker": t, "group": C.GROUP_OF.get(t, "Other"), "status": "ERROR", "why": [str(e)]})
    rank = {"BUY NOW": 0, "IN PLAY": 1, "WAITING": 2, "PRE-MARKET": 3, "TARGET HIT": 4, "STOPPED": 5,
            "CLOSED": 6, "NO TRADE": 7, "NO SETUP": 8, "ERROR": 9}
    rows.sort(key=lambda x: (rank.get(x["status"], 9), x.get("gap_pct") or 0))
    session = next((x.get("session") for x in rows if x.get("session")), now.date().isoformat())
    is_open = now.weekday() < 5 and dtime(9, 30) <= now.time() < dtime(16, 0) and session == now.date().isoformat()
    return {"session": session, "open": is_open, "window_open": is_open and now.time() < WINDOW_END,
            "day_trades_used": used, "pdt_applies": (account or C.ACCOUNT_SIZE) < 25000, "rows": rows}


# ------------------------------------------------------------------ backtest (60 days of 5-minute bars)
def backtest(tickers=None):
    import yfinance as yf
    from scan import load
    tickers = tickers or [t for t in C.WATCHLIST]
    daily = load(tickers, period="2y")
    raw = yf.download(tickers, period="60d", interval="5m", group_by="ticker", progress=False,
                      auto_adjust=True, threads=True)
    trades = []
    for t in tickers:
        if t not in daily or t not in raw.columns.get_level_values(0):
            continue
        x = raw[t].dropna(how="all")
        x = x.set_axis(_et(x.index)).between_time("09:30", "15:59")
        d = daily[t]
        for day, b in x.groupby(x.index.date):
            if len(b) < 60:
                continue
            prev = d[d.index.date < day]
            if len(prev) < 50:
                continue
            pc, sma50, atr = float(prev["Close"].iloc[-1]), float(prev["SMA50"].iloc[-1]), float(prev["ATR"].iloc[-1])
            gap = float(b["Open"].iloc[0]) / pc - 1
            if gap > -GAP or pc < sma50:
                continue
            vw, below = vwap(b), False
            for j in range(1, 24):
                c = float(b["Close"].iloc[j])
                if c < vw.iloc[j]:
                    below = True
                if j >= FIRST_BAR and below and c > vw.iloc[j]:
                    entry = float(b["Open"].iloc[j + 1])
                    stop = float(b["Low"].iloc[:j + 1].min()) - 0.05 * atr
                    if pc <= entry:
                        break
                    risk, r = entry - stop, None
                    for k in range(j + 1, len(b)):
                        bar = b.iloc[k]
                        if bar["Low"] <= stop:
                            r = (min(stop, bar["Open"]) - entry) / risk; why = "stop"; break
                        if bar["High"] >= pc:
                            r = (pc - entry) / risk; why = "gap filled"; break
                    if r is None:
                        r = (float(b["Close"].iloc[-1]) - entry) / risk; why = "3:55pm"
                    r -= 2 * COST * entry / risk
                    trades.append({"ticker": t, "date": str(day), "r": round(r, 2), "exit": why,
                                   "gap_pct": round(100 * gap, 1)})
                    break
    rs = np.array([t["r"] for t in trades]) if trades else np.array([])
    days = len({str(d) for d in x.index.date}) if len(trades) else 60
    return {"label": "last 60 days, 5-minute bars", "trades": len(trades),
            "per_week": round(len(trades) / max(1, days / 5), 1),
            "win_rate": round(100 * float((rs > 0).mean()), 1) if len(rs) else 0,
            "avg_r": round(float(rs.mean()), 2) if len(rs) else 0,
            "total_r": round(float(rs.sum()), 1) if len(rs) else 0, "list": trades[-20:]}


if __name__ == "__main__":
    if "--backtest" in sys.argv:
        print(json.dumps({k: v for k, v in backtest().items() if k != "list"}, indent=1))
