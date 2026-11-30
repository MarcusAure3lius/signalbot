"""Live monitor: run on your own computer and leave it open.

    python live.py                # watch Sunday 8pm -> Friday 8pm ET, check every 20 s
    python live.py --every 30     # check every 30 seconds
    python live.py --once         # one check now, then exit (ignores the time window)
    python live.py --force        # run outside the Sunday-Friday window too
    NTFY_TOPIC=my-secret-topic python live.py   # also push alerts to your phone (ntfy app)

What it does each check:
  * Pulls the latest price for every watchlist stock and open position (Yahoo, incl.
    pre-market and after-hours). Yahoo has no 8pm-4am overnight prices, so overnight the
    last after-hours price is shown and marked stale.
  * Open positions (long or short): ALERT when the stop or target is touched, when price is
    within 1% of the stop, when +1R is reached (move the stop), or when an RSI(2) trade is
    past its 5-day average (exit).
  * Watchlist: re-runs the setups on a provisional "today" bar built from live prices
    (volume projected to a full day), for the side(s) picked in DIRECTION. These are
    PREVIEWS - setups are only confirmed at the 4pm close, which is what the backtest is based on.
  * Writes output/live.html (auto-refreshes every 5 s - open it in your browser) and
    output/live.json. Alerts are printed, beep, and pop up as desktop notifications
    if the optional `plyer` package is installed (pip install plyer).

Does not place trades. Put a real stop-loss order with your broker for every position.
"""
import argparse, html, json, os, sys, time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

import config as C
import indicators as I
import strategy as S
from scan import load, load_positions, OUT

ET = ZoneInfo("America/New_York")
POLL_SECONDS = getattr(C, "LIVE_POLL_SECONDS", 20)
NEAR_STOP_PCT = 1.0


# ------------------------------------------------------------------ time window
def in_window(now):
    """Sunday 20:00 ET through Friday 20:00 ET."""
    wd, hm = now.weekday(), now.hour * 60 + now.minute       # Mon=0 .. Sun=6
    if wd == 5:
        return False                                          # Saturday
    if wd == 6:
        return hm >= 20 * 60                                  # Sunday from 8pm
    if wd == 4:
        return hm < 20 * 60                                   # Friday until 8pm
    return True


def next_open(now):
    d = now
    while not in_window(d):
        d = (d + timedelta(minutes=10)).replace(second=0, microsecond=0)
    return d


def session_fraction(now):
    """How much of the 9:30-16:00 regular session has passed (for volume projection)."""
    start = now.replace(hour=9, minute=30, second=0, microsecond=0)
    f = (now - start).total_seconds() / (6.5 * 3600)
    return min(1.0, max(0.05, f))


# ------------------------------------------------------------------ data
class Feed:
    def __init__(self):
        self.daily, self.loaded_for = {}, None

    def refresh_daily(self, tickers, today):
        if self.loaded_for == today and all(t in self.daily for t in tickers):
            return
        print(f"[{datetime.now(ET):%H:%M:%S}] loading daily history for {len(tickers)} symbols...")
        raw = load(tickers, period="2y")
        self.daily = {}
        for t, df in raw.items():
            keep = df[[c for c in ("Open", "High", "Low", "Close", "Volume") if c in df.columns]]
            self.daily[t] = keep[keep.index.date < today]          # completed days only
        self.loaded_for = today

    def live_bars(self, tickers):
        """Today's 1-minute bars (incl. pre/post market) for each ticker."""
        raw = yf.download(tickers, period="1d", interval="1m", prepost=True, group_by="ticker",
                          progress=False, threads=True, auto_adjust=True)
        out = {}
        for t in tickers:
            try:
                df = raw[t] if len(tickers) > 1 else raw
                df = df.dropna(how="all")
                if len(df):
                    out[t] = df
            except KeyError:
                pass
        return out


def provisional(daily, bars, now):
    """Daily history + a provisional bar for today built from live minute bars."""
    if bars is None or not len(bars):
        return None, None, True
    idx = bars.index.tz_convert(ET) if bars.index.tz is not None else bars.index.tz_localize("UTC").tz_convert(ET)
    bars = bars.set_axis(idx)
    last_ts = bars.index[-1]
    day = last_ts.date()
    reg = bars.between_time("09:30", "15:59")
    src = reg if len(reg) else bars
    price = float(bars["Close"].iloc[-1])
    vol = float(src["Volume"].sum())
    if len(reg) and now.date() == day and now.hour < 16:
        vol = vol / session_fraction(now)                     # project to a full day
    today = pd.DataFrame({"Open": [float(src["Open"].iloc[0])], "High": [float(src["High"].max())],
                          "Low": [float(src["Low"].min())], "Close": [price], "Volume": [vol]},
                         index=[pd.Timestamp(day)])
    hist = daily[daily.index.date < day]
    df = I.add_all(pd.concat([hist, today]))
    stale = (now - last_ts) > timedelta(minutes=20)
    return df, last_ts, stale


# ------------------------------------------------------------------ checks
def check_day_position(pos, df, now):
    """A day trade: stop, gap-fill target, and out before the close."""
    r = df.iloc[-1]
    entry, stop = float(pos["entry"]), float(pos["stop"])
    target = float(pos.get("target") or entry)
    price, low, high = float(r["Close"]), float(r["Low"]), float(r["High"])
    risk = entry - float(pos.get("initial_stop", stop))
    out = {"ticker": pos["ticker"], "side": "long", "kind": "intraday", "price": round(price, 2), "entry": entry,
           "stop": stop, "target": round(target, 2), "r": round((price - entry) / risk, 2) if risk > 0 else 0,
           "pnl": round((price - entry) * float(pos.get("shares", 0)), 2), "alerts": []}
    if price <= stop or low <= stop:
        out["alerts"].append(("SELL", f"day trade STOP {stop:.2f} touched (price {price:.2f})"))
    elif high >= target or price >= target:
        out["alerts"].append(("SELL", f"day trade TARGET {target:.2f} hit: the gap filled"))
    elif pos.get("entry_date") and pos["entry_date"] < now.date().isoformat():
        out["alerts"].append(("SELL", "day trade still open from a previous day: sell it"))
    elif now.weekday() < 5 and (now.hour, now.minute) >= (15, 45) and now.hour < 16:
        out["alerts"].append(("SELL", "day trade: sell before the close (3:55pm)"))
    return out


def check_position(pos, df, prof):
    r = df.iloc[-1]
    side = pos.get("side", "long")
    sg = 1 if side == "long" else -1
    entry, stop = float(pos["entry"]), float(pos["stop"])
    risk = abs(entry - float(pos.get("initial_stop", stop)))
    price, low, high = float(r["Close"]), float(r["Low"]), float(r["High"])
    scalp = bool(prof.get("scalp"))
    mr = pos.get("setup") in C.MEAN_REVERSION and not scalp
    target = entry * (1 + sg * prof["target_pct"]) if scalp else entry + sg * prof["target_r"] * risk
    r_mult = sg * (price - entry) / risk if risk > 0 else 0
    out_kind = "SELL" if sg > 0 else "COVER"
    out = {"ticker": pos["ticker"], "side": side, "price": round(price, 2), "entry": entry, "stop": stop,
           "target": round(target, 2), "r": round(r_mult, 2),
           "pnl": round(sg * (price - entry) * float(pos.get("shares", 0)), 2), "alerts": []}
    worst = low if sg > 0 else high
    bestp = high if sg > 0 else low
    if sg * (price - stop) <= 0 or sg * (worst - stop) <= 0:
        out["alerts"].append((out_kind, f"STOP {stop:.2f} touched (price {price:.2f})"))
    elif abs(price - stop) <= stop * NEAR_STOP_PCT / 100:
        out["alerts"].append(("WARN", f"within {NEAR_STOP_PCT:g}% of stop {stop:.2f}"))
    if mr and sg * (price - float(r["SMA5"])) > 0:
        out["alerts"].append((out_kind, f"RSI2 exit: {'above' if sg > 0 else 'below'} 5-day avg {float(r['SMA5']):.2f}"))
    if not mr and (sg * (price - target) >= 0 or sg * (bestp - target) >= 0):
        out["alerts"].append((out_kind, f"TARGET {target:.2f} reached"))
    elif not mr and not scalp and risk > 0 and sg * (bestp - entry) >= C.BREAKEVEN_AT_R * risk and sg * (entry - stop) > 0:
        out["alerts"].append(("RAISE STOP" if sg > 0 else "LOWER STOP", f"+1R reached: move stop to at least {entry:.2f}"))
    return out


def run_once(feed, prof_key, now, direction=None):
    prof = C.PROFILES[prof_key]
    direction = direction or getattr(C, "DIRECTION", "long")
    sides = ["long", "short"] if direction == "both" else [direction]
    positions = load_positions()
    tickers = sorted(set(C.WATCHLIST) | {p["ticker"] for p in positions}) + [C.MARKET_INDEX, C.SEMIS_INDEX]
    feed.refresh_daily(tickers, now.date())
    bars = feed.live_bars(tickers + [C.VOL_INDEX])
    vix = round(float(bars[C.VOL_INDEX]["Close"].iloc[-1]), 2) if C.VOL_INDEX in bars else None

    frames, stale_any = {}, False
    for t in tickers:
        if t in feed.daily:
            df, ts, stale = provisional(feed.daily[t], bars.get(t), now)
            if df is not None:
                frames[t] = (df, ts, stale)
                stale_any |= stale and t in C.WATCHLIST
    if C.MARKET_INDEX not in frames:
        raise RuntimeError("no live QQQ data")
    idx = frames[C.MARKET_INDEX][0]
    semis = frames.get(C.SEMIS_INDEX, (None,))[0]
    ir = idx.iloc[-1]
    risk_on, pts, notes = S.market_regime(ir, semis.iloc[-1] if semis is not None else None, vix, prof)
    short_ok, short_notes = S.short_market(ir, prof)
    idx_ret63 = float(idx["Ret63"].iloc[-1])

    pos_rows = []
    for p in positions:
        if p["ticker"] in frames:
            if p.get("kind") == "intraday":
                pos_rows.append(check_day_position(p, frames[p["ticker"]][0], now))
                continue
            pp = C.PROFILES.get(p.get("profile") or prof_key, prof)
            pos_rows.append(check_position(p, frames[p["ticker"]][0], pp))

    # day trades: gap-down rebound on today's 5-minute bars
    try:
        import intraday
        from scan import HERE
        log = []
        try:
            with open(os.path.join(HERE, "positions.json")) as f:
                log = json.load(f).get("day_trade_log", [])
        except (OSError, ValueError):
            pass
        day = intraday.scan_session(feed.daily, bars, now, C.ACCOUNT_SIZE, log)
    except Exception as ex:
        day = {"error": str(ex), "rows": []}

    previews = []
    held = {p["ticker"] for p in positions}
    for t in C.WATCHLIST:
        if t not in frames or t in held:
            continue
        df, ts, stale = frames[t]
        i = len(df) - 1
        row = df.iloc[i]
        for side in sides:
            if side == "long":
                setups = [s for s in S.detect_setups(df, i, prof["rsi2_max"], S.is_short_trend(t)) if s in prof["setups"]]
                ron = S.ticker_risk_on(t, risk_on, ir, vix, prof)
                sc, _ = S.score(row, df.iloc[i - 1], idx_ret63, pts, None)
                tmpl = S.stage2(row)
            else:
                if t in C.NO_SHORT:
                    continue
                setups = [s for s in S.detect_short_setups(df, i, prof["rsi2_max"]) if s in prof["short_setups"]]
                ron = short_ok
                sc, _ = S.score_short(row, df.iloc[i - 1], idx_ret63, pts, None)
                tmpl = S.stage4(row)
            if not setups:
                continue
            setup, half = S.pick_setup(setups, prof, ron, side)
            plan = S.trade_plan(row, prof, setups[0], half, side=side)
            extra = S.extra_blocks(row, idx_ret63, prof, setup, side) if setup else []
            ok = bool(setup) and sc >= S.min_score(prof, setup) and not extra and \
                (not prof["need_stage2"] or tmpl)
            previews.append({"ticker": t, "side": side, "setups": setups, "score": int(sc), "would_buy": ok,
                             "strong": ok and S.is_strong(row),
                             "why_not": "" if ok else ((("market risk-off" if side == "long" else "market too strong to short")
                                                        if not setup else (extra[0] if extra else "score/trend template"))),
                             "price": plan["entry"], "stop": plan["stop"], "target": plan["target"],
                             "shares": plan["shares"], "stale": bool(stale)})
    previews.sort(key=lambda x: (not x["would_buy"], -x["score"]))
    quotes = {}
    for t, (df, ts, stale) in frames.items():
        if len(df) >= 2:
            last, prev = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
            quotes[t] = {"price": round(last, 2), "change_pct": round(100 * (last / prev - 1), 2),
                         "day": df.index[-1].strftime("%Y-%m-%d"), "time": ts.strftime("%H:%M") if ts is not None else "",
                         "stale": bool(stale)}
    return {"time": now.strftime("%Y-%m-%d %H:%M:%S %Z"), "profile": prof["label"], "direction": direction,
            "market": {"risk_on": bool(risk_on), "notes": notes, "short_ok": bool(short_ok),
                       "short_notes": short_notes, "vix": vix, "qqq": round(float(ir["Close"]), 2)},
            "stale": bool(stale_any), "positions": pos_rows, "previews": previews, "intraday": day,
            "quotes": quotes}


# ------------------------------------------------------------------ output
_sent = set()
ALERTS = []                       # recent alerts, read by the local dashboard (app.py)


def notify(kind, msg, force=False):
    key = (datetime.now(ET).date(), kind, msg.split(":")[0])
    if key in _sent and not force:
        return
    _sent.add(key)
    print(f"\a*** {kind}: {msg}")
    ALERTS.append({"time": datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "msg": msg})
    del ALERTS[:-100]
    topic = (os.environ.get("NTFY_TOPIC") or getattr(C, "NTFY_TOPIC", "") or "").strip()
    if topic:                                  # phone push via the free ntfy app (ntfy.sh)
        try:
            import urllib.request
            urgent = kind in ("SELL", "COVER")
            req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=msg.encode("utf-8"),
                                         headers={"Title": f"Signal bot: {kind}",
                                                  "Priority": "high" if urgent else "default",
                                                  "Tags": "rotating_light" if urgent else "chart_with_upwards_trend"})
            urllib.request.urlopen(req, timeout=10)
        except Exception as ex:
            print(f"   (phone push failed: {ex})")
    try:
        from plyer import notification
        notification.notify(title=f"Signal bot: {kind}", message=msg[:250], timeout=10)
    except Exception:
        pass


def write_html(res):
    e = html.escape
    m = res["market"]
    rows_p = "".join(
        f"<tr><td>{e(p['ticker'])} {e(p.get('side', 'long'))}</td><td>{p['price']:.2f}</td><td>{p['entry']:.2f}</td><td>{p['stop']:.2f}</td>"
        f"<td>{p['target']:.2f}</td><td>{p['r']:+.2f}R</td><td>${p['pnl']:,.2f}</td>"
        f"<td>{e('; '.join(k + ': ' + v for k, v in p['alerts']) or 'OK')}</td></tr>" for p in res["positions"]
    ) or "<tr><td colspan=8>No open positions in positions.json</td></tr>"
    rows_s = "".join(
        f"<tr class={'buy' if s['would_buy'] else ''}><td>{e(s['ticker'])} {e(s['side'])}</td><td>{e(', '.join(s['setups']))}</td>"
        f"<td>{s['score']}</td><td>{s['price']:.2f}</td><td>{s['stop']:.2f}</td><td>{s['target']:.2f}</td>"
        f"<td>{s['shares']}</td><td>{('Would ' + ('BUY' if s['side'] == 'long' else 'SHORT') + ' at close') if s['would_buy'] else e(s['why_not'])}</td></tr>"
        for s in res["previews"]
    ) or "<tr><td colspan=8>No setups forming right now</td></tr>"
    page = f"""<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="5">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Live signals</title>
<style>body{{font-family:system-ui,sans-serif;margin:16px;background:#fff;color:#222}}
@media (prefers-color-scheme:dark){{body{{background:#161616;color:#ddd}}}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;margin-bottom:20px}}
td,th{{padding:5px 8px;border-bottom:1px solid #8884;text-align:right}}td:first-child,th:first-child,td:last-child,th:last-child{{text-align:left}}
.buy td{{color:#2a8a3a;font-weight:600}}.muted{{opacity:.7;font-size:13px}}</style></head><body>
<h2>Live signals ({e(res['profile'])} style, {e(res.get('direction', 'long'))})</h2>
<p>Market: <b>{'Risk-on' if m['risk_on'] else 'Risk-off'}</b> {e('; '.join(m['notes']))} &middot; QQQ {m['qqq']} &middot; VIX {m['vix'] if m['vix'] is not None else '-'}</p>
<p class="muted">Updated {e(res['time'])}{' &middot; prices may be stale (overnight: no free data 8pm-4am)' if res['stale'] else ''}.
Setups are previews until the 4pm close.</p>
<h3>Open positions</h3><table><tr><th>Ticker</th><th>Price</th><th>Entry</th><th>Stop</th><th>Target</th><th>R</th><th>P&amp;L</th><th>Status</th></tr>{rows_p}</table>
<h3>Setups forming now</h3><table><tr><th>Ticker</th><th>Setup</th><th>Score</th><th>Price</th><th>Stop</th><th>Target</th><th>Shares</th><th>Status</th></tr>{rows_s}</table>
</body></html>"""
    with open(os.path.join(OUT, "live.html"), "w") as f:
        f.write(page)
    with open(os.path.join(OUT, "live.json"), "w") as f:
        json.dump(res, f, indent=1, default=str)


def report(res):
    m = res["market"]
    print(f"[{res['time']}] market {'RISK-ON' if m['risk_on'] else 'RISK-OFF'} QQQ {m['qqq']} VIX {m['vix']}"
          f" | {len(res['positions'])} positions | {sum(s['would_buy'] for s in res['previews'])} signal previews"
          f"{' | stale prices' if res['stale'] else ''}")
    for p in res["positions"]:
        for kind, msg in p["alerts"]:
            notify(kind, f"{p['ticker']}: {msg}")
    if getattr(C, "INTRADAY_ALERTS", True):
        for d in (res.get("intraday") or {}).get("rows", []):
            if d.get("status") == "BUY NOW" and d.get("plan") and not d.get("pdt_block"):
                p = d["plan"]
                notify("DAY TRADE", f"{d['ticker']}: gapped down {abs(d['gap_pct']):.1f}% and reclaimed VWAP. Buy ~{p['entry']:.2f}, "
                                    f"stop {p['stop']:.2f}, target {p['target']:.2f} (gap fill), {p['shares']} sh, out by 3:55pm")
            elif d.get("status") == "WAITING":
                notify("DAY WATCH", f"{d['ticker']}: gapped down {abs(d['gap_pct']):.1f}% in an uptrend. "
                                    "Watching for a 5-min close back above VWAP before 11:30")
    for s in res["previews"]:
        if s["would_buy"]:
            word = "BUY PREVIEW" if s["side"] == "long" else "SHORT PREVIEW"
            notify(word, f"{s['ticker']}: {', '.join(s['setups'])} forming at {s['price']:.2f} "
                         f"(stop {s['stop']:.2f}, target {s['target']:.2f}, {s['shares']} sh) - confirm at close")


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--every", type=int, default=POLL_SECONDS, help="seconds between checks (min 10)")
    ap.add_argument("--profile", default=C.ACTIVE_PROFILE, choices=list(C.PROFILES))
    ap.add_argument("--direction", default=getattr(C, "DIRECTION", "long"), choices=list(C.DIRECTIONS))
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--force", action="store_true", help="ignore the Sunday 8pm - Friday 8pm window")
    ap.add_argument("--max-minutes", type=float, default=0, help="stop after this many minutes (GitHub Actions)")
    ap.add_argument("--exit-outside-window", action="store_true", help="exit instead of sleeping outside the window")
    a = ap.parse_args()
    every = max(10, a.every)              # faster than ~10 s gets blocked by Yahoo
    os.makedirs(OUT, exist_ok=True)
    feed, fails = Feed(), 0
    started = time.time()
    print(f"Live monitor ({a.profile}, {a.direction}), every {every}s. Open {os.path.join(OUT, 'live.html')} in your browser. Ctrl+C to stop.")
    while True:
        now = datetime.now(ET)
        if a.max_minutes and time.time() - started > a.max_minutes * 60:
            print(f"[{now:%H:%M}] reached {a.max_minutes:g} minutes; exiting")
            break
        if not (a.once or a.force or in_window(now)) and a.exit_outside_window:
            print(f"[{now:%a %H:%M}] outside Sunday 8pm - Friday 8pm ET; exiting")
            break
        if not (a.once or a.force or in_window(now)):
            nxt = next_open(now)
            print(f"[{now:%a %H:%M}] outside Sunday 8pm - Friday 8pm ET; sleeping until {nxt:%a %H:%M} ET")
            time.sleep(min(3600, max(60, (nxt - now).total_seconds())))
            continue
        try:
            res = run_once(feed, a.profile, now, a.direction)
            write_html(res)
            report(res)
            fails = 0
        except KeyboardInterrupt:
            raise
        except Exception as ex:
            fails += 1
            print(f"[{now:%H:%M:%S}] check failed ({ex}); retrying in {min(300, every * 2 ** fails)}s")
            if a.once:
                sys.exit(1)
            time.sleep(min(300, every * 2 ** fails))
            continue
        if a.once:
            break
        time.sleep(every)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("stopped")
