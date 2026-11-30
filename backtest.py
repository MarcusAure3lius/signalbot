"""Backtest the technical rules (regime + trend + setups + stops) over history, for every
trading style in config.PROFILES and for both sides (long and short) (v6).
News, analyst and earnings filters can't be replayed historically, so they're excluded.
Each stock is simulated on its own (one trade at a time per stock). Those trades are then
replayed as one account with the style's max positions / trades per week ("acct_*" stats),
which is the realistic picture of what you would have made.

    python backtest.py
"""
import json, os
import numpy as np
import pandas as pd
import yfinance as yf
import config as C
import strategy as S
from scan import load, OUT

YEARS = 5


def simulate(df, idx, vix, prof, start=252, ticker="", side="long"):
    """One stock, one style, one side. Short trades are the exact mirror of long trades:
    sell at the next open, stop above, cover at the target / stop / time stop."""
    trades = []
    if side == "short" and ticker in C.NO_SHORT:
        return trades
    i = start
    n = len(df)
    slip = C.SLIPPAGE
    sg = 1 if side == "long" else -1
    short = S.is_short_trend(ticker)
    scalp = bool(prof.get("scalp"))
    while i < n - 1:
        d = df.index[i]
        if d not in idx.index:
            i += 1; continue
        ir = idx.loc[d]
        vx = float(vix.asof(d)) if vix is not None and len(vix) else None
        risk_on, pts, _ = S.market_regime(ir, None, vx, prof)
        if sg > 0:
            risk_on = S.ticker_risk_on(ticker, risk_on, ir, vx, prof)
            setups = S.detect_setups(df, i, prof["rsi2_max"], short)
        else:
            risk_on = S.short_market(ir, prof)[0]
            setups = S.detect_short_setups(df, i, prof["rsi2_max"])
        setup, half = S.pick_setup(setups, prof, risk_on, side)
        if not setup or (half and sg > 0 and vx is not None and vx > 35):
            i += 1; continue
        row = df.iloc[i]
        if prof["need_stage2"] and not (S.stage2(row) if sg > 0 else S.stage4(row)):
            i += 1; continue
        idx_ret = float(ir["Ret63"])
        if S.extra_blocks(row, idx_ret, prof, setup, side):
            i += 1; continue
        sc, _ = (S.score if sg > 0 else S.score_short)(row, df.iloc[i - 1], idx_ret, pts, None)
        if sc < S.min_score(prof, setup):
            i += 1; continue
        plan = S.trade_plan(row, prof, setup, half, side=side)
        entry = float(df["Open"].iloc[i + 1]) * (1 + sg * slip)   # enter at next morning's open
        mr = setup in C.MEAN_REVERSION and not scalp
        if scalp:
            stop, target = entry * (1 - sg * prof["stop_pct"]), entry * (1 + sg * prof["target_pct"])
            risk = abs(entry - stop)
        else:
            risk = abs(plan["entry"] - plan["stop"])
            if risk <= 0:
                i += 1; continue
            stop = entry - sg * risk
            target = entry + sg * prof["target_r"] * risk
        tstop = prof["time_stop"] if scalp else (C.MR_TIME_STOP if mr else prof["time_stop"])
        best = entry
        exit_px, reason, j = None, None, i + 1
        while j < n:
            bar = df.iloc[j]
            o, hi, lo, cl = float(bar["Open"]), float(bar["High"]), float(bar["Low"]), float(bar["Close"])
            moved = sg * (stop - (entry - sg * risk)) > 1e-9
            kind = "trail" if sg * (stop - entry) > 1e-9 else "breakeven" if moved else "stop"
            if sg * (o - stop) <= 0:                               # gap through stop
                exit_px, reason = o, kind; break
            if sg * ((lo if sg > 0 else hi) - stop) <= 0:
                exit_px, reason = stop, kind; break
            if not mr and sg * ((hi if sg > 0 else lo) - target) >= 0:
                exit_px, reason = (max(target, o) if sg > 0 else min(target, o)), "target"; break
            if mr and sg * (cl - float(bar["SMA5"])) > 0:
                exit_px, reason = cl, "5-day MA"; break
            if not mr and not scalp and sg * (cl - float(bar["EMA50"])) < 0:
                exit_px, reason = cl, "trend break"; break
            if j - (i + 1) + 1 >= tstop:
                exit_px, reason = cl, "time"; break
            best = max(best, hi) if sg > 0 else min(best, lo)
            if not mr and not scalp and sg * (best - entry) >= C.BREAKEVEN_AT_R * risk:  # manage after the close
                stop = max(stop, entry) if sg > 0 else min(stop, entry)
                if prof["trail"]:
                    tr = best - sg * C.CHANDELIER_ATR * float(bar["ATR"])
                    stop = max(stop, tr) if sg > 0 else min(stop, tr)
            j += 1
        if exit_px is None:
            break
        exit_px *= (1 - sg * slip)
        trades.append({"date": str(df.index[i + 1].date()), "setup": setup, "half": half, "side": side,
                       "r": round(sg * (exit_px - entry) / risk, 2), "reason": reason,
                       "ret_pct": round(100 * sg * (exit_px / entry - 1), 2),
                       "risk_frac": round(risk / entry, 4),
                       "days": j - i, "score": int(sc),
                       "strong": S.is_strong(row),
                       "stage2": S.stage2(row), "n_setups": len(setups),
                       "rs": round(100 * (float(row["Ret63"]) - idx_ret), 1),
                       "adx": round(float(row["ADX"]), 1),
                       "exit_date": str(df.index[j].date())})
        i = j + 1
    return trades


def portfolio(allt, prof):
    """Replay trades as one cash account: max open positions, max new trades per week,
    positions sized by the style's risk and capped at max_position_pct, and never more
    money in the market than the account holds. Best score first on the same day.
    Returns account-level stats in % of the starting account (simple, not compounded)."""
    risk_pct = prof["risk_per_trade"] * 100
    cap = prof["max_position_pct"]
    by_day = {}
    for t in allt:
        by_day.setdefault(t["date"], []).append(t)
    held, taken, week_count = [], [], {}          # held: (exit_date, ticker, position fraction)
    for day in sorted(by_day):
        held = [h for h in held if h[0] > day]   # exited before today's open
        wk = pd.Timestamp(day).to_period("W").strftime("%Y-%W")
        for t in sorted(by_day[day], key=lambda x: -x["score"]):
            if len(held) >= prof["max_open"] or week_count.get(wk, 0) >= prof["max_per_week"]:
                break
            if any(h[1] == t["ticker"] for h in held):
                continue
            rf = max(t.get("risk_frac") or 0.02, 1e-4)
            eff = risk_pct * (0.5 if t["half"] else 1.0)
            frac = min(cap, eff / 100 / rf)                  # share of the account in this trade
            used = sum(h[2] for h in held)
            if used + frac > 1.0 + 1e-9:
                frac = 1.0 - used                            # only the cash that is left
                if frac < 0.05:
                    continue
            t = dict(t, acct_pct=100 * frac * rf * t["r"])  # this trade's P&L in % of the account
            taken.append(t); held.append((t["exit_date"], t["ticker"], frac))
            week_count[wk] = week_count.get(wk, 0) + 1
    cum, peak, mdd, curve = 0.0, 0.0, 0.0, []
    for t in sorted(taken, key=lambda x: x["exit_date"]):
        cum += t["acct_pct"]
        peak, mdd = max(peak, cum), max(mdd, peak - cum)
        curve.append({"date": t["exit_date"], "pct": round(cum, 2)})
    rs = np.array([t["r"] for t in taken]) if taken else np.array([0.0])
    return {"acct_trades": len(taken), "acct_return_pct": round(cum, 1),
            "acct_return_per_year_pct": round(cum / YEARS, 1),
            "acct_max_drawdown_pct": round(mdd, 1),
            "acct_win_rate": round(100 * float((rs > 0).mean()), 1) if taken else 0,
            "acct_avg_r": round(float(rs.mean()), 2) if taken else 0,
            "acct_curve": curve[::max(1, len(curve) // 150)]}


def summarize(allt, prof, years):
    rs = np.array([t["r"] for t in allt]) if allt else np.array([])
    wins, losses = rs[rs > 0], rs[rs <= 0]
    by_setup = {}
    for s in S.SETUP_ORDER + S.SHORT_ORDER:
        x = np.array([t["r"] for t in allt if t["setup"] == s])
        if len(x):
            by_setup[s] = {"trades": int(len(x)), "win_rate": round(100 * (x > 0).mean(), 1),
                           "avg_r": round(float(x.mean()), 2)}
    reasons = {}
    for t in allt:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
    allt = sorted(allt, key=lambda t: t["date"])
    equity, cum, peak, mdd = [], 0.0, 0.0, 0.0
    for t in allt:
        # half-size trades risk half an R of account money
        cum += t["r"] * (0.5 if t["half"] else 1.0)
        peak, mdd = max(peak, cum), max(mdd, peak - cum)
        equity.append({"n": len(equity) + 1, "date": t["date"], "cum_r": round(cum, 2)})
    tiers = {}
    for name, sel in (("Strong buy", True), ("Buy", False)):
        x = np.array([t["r"] for t in allt if bool(t.get("strong")) == sel])
        if len(x):
            tiers[name] = {"trades": int(len(x)), "win_rate": round(100 * (x > 0).mean(), 1),
                           "avg_r": round(float(x.mean()), 2)}
    score_bands = {}
    for lo, hi in ((0, 55), (55, 65), (65, 75), (75, 101)):
        x = np.array([t["r"] for t in allt if lo <= t["score"] < hi])
        if len(x):
            score_bands[f"{lo}-{min(hi, 100)}"] = {"trades": int(len(x)), "win_rate": round(100 * (x > 0).mean(), 1),
                                                   "avg_r": round(float(x.mean()), 2)}
    risk_pct = prof["risk_per_trade"] * 100
    return {
        "profile": prof["label"], "years": years, "trades": int(len(rs)),
        "trades_per_year": round(len(rs) / years, 1),
        "win_rate": round(100 * len(wins) / len(rs), 1) if len(rs) else 0,
        "avg_r": round(float(rs.mean()), 2) if len(rs) else 0,
        "avg_win_r": round(float(wins.mean()), 2) if len(wins) else 0,
        "avg_loss_r": round(float(losses.mean()), 2) if len(losses) else 0,
        "profit_factor": round(float(wins.sum() / -losses.sum()), 2) if len(losses) and losses.sum() < 0 else None,
        "avg_days": round(float(np.mean([t["days"] for t in allt])), 1) if allt else 0,
        "total_r": round(cum, 1), "max_drawdown_r": round(mdd, 1),
        "risk_pct": risk_pct, "max_drawdown_pct": round(mdd * risk_pct, 1),
        "by_setup": by_setup, "by_score": score_bands, "by_tier": tiers, "exits": reasons,
        "equity_r": equity[::max(1, len(equity) // 150)],
    }


def main():
    data = load(C.WATCHLIST + [C.MARKET_INDEX], period=f"{YEARS}y")
    idx = data[C.MARKET_INDEX]
    v = yf.download(C.VOL_INDEX, period=f"{YEARS}y", progress=False, auto_adjust=True)
    vix = v["Close"].squeeze() if len(v) else None
    profiles, profiles_short = {}, {}
    for k, prof in C.PROFILES.items():
        for side, dest in (("long", profiles), ("short", profiles_short)):
            allt = []
            for t in C.WATCHLIST:
                if t in data:
                    for tr in simulate(data[t], idx, vix, prof, ticker=t, side=side):
                        tr["ticker"] = t
                        allt.append(tr)
            dest[k] = summarize(allt, prof, YEARS)
            dest[k].update(portfolio(allt, prof))
            dest[k]["side"] = side
    res = dict(profiles[C.ACTIVE_PROFILE])
    res.update({
        "active_profile": C.ACTIVE_PROFILE,
        "profiles": profiles, "profiles_short": profiles_short,
        "note": (f"Each trade risks 1R. Technical rules only (no news/analyst/earnings filter). "
                 f"{C.SLIPPAGE*100:.2f}% slippage per side, no commissions or short borrow fees. Account stats "
                 f"replay the trades with the position and weekly limits; simple (non-compounded) returns."),
    })
    try:
        import intraday
        res["intraday"] = intraday.backtest()
    except Exception as e:
        res["intraday"] = {"error": str(e)}
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "backtest.json"), "w") as f:
        json.dump(res, f, indent=1)
    for k in profiles:
        for side, src in (("long", profiles), ("short", profiles_short)):
            p = src[k]
            print(side, k, {kk: p.get(kk) for kk in ("trades", "win_rate", "avg_r", "profit_factor",
                                                     "acct_return_per_year_pct", "acct_max_drawdown_pct")})


if __name__ == "__main__":
    main()
