"""Backtest the technical rules (regime + trend + setups + stops) over history, for every
trading style in config.PROFILES (v2).
News and earnings filters can't be replayed historically, so they're excluded.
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


def simulate(df, idx, vix, prof, start=252):
    trades = []
    i = start
    n = len(df)
    slip = C.SLIPPAGE
    while i < n - 1:
        d = df.index[i]
        if d not in idx.index:
            i += 1; continue
        ir = idx.loc[d]
        vx = float(vix.asof(d)) if vix is not None and len(vix) else None
        risk_on, pts, _ = S.market_regime(ir, None, vx, prof)
        setups = S.detect_setups(df, i, prof["rsi2_max"])
        setup, half = S.pick_setup(setups, prof, risk_on)
        if not setup or (half and vx is not None and vx > 35):
            i += 1; continue
        row = df.iloc[i]
        if prof["need_stage2"] and not S.stage2(row):
            i += 1; continue
        sc, _ = S.score(row, df.iloc[i - 1], float(ir["Ret63"]), pts, None)
        if sc < S.min_score(prof, setup):
            i += 1; continue
        plan = S.trade_plan(row, prof, setup, half)
        entry = float(df["Open"].iloc[i + 1]) * (1 + slip)      # buy next morning's open
        risk = plan["entry"] - plan["stop"]
        if risk <= 0:
            i += 1; continue
        mr = setup in C.MEAN_REVERSION
        stop = entry - risk
        target = entry + prof["target_r"] * risk
        tstop = C.MR_TIME_STOP if mr else prof["time_stop"]
        hh = entry
        exit_px, reason, j = None, None, i + 1
        while j < n:
            bar = df.iloc[j]
            moved = stop > entry - risk + 1e-9
            if bar["Open"] <= stop:                               # gap through stop
                exit_px, reason = float(bar["Open"]), ("trail" if stop > entry else "breakeven" if moved else "stop"); break
            if bar["Low"] <= stop:
                exit_px, reason = stop, ("trail" if stop > entry + 1e-9 else "breakeven" if moved else "stop"); break
            if not mr and bar["High"] >= target:
                exit_px, reason = max(target, float(bar["Open"])), "target"; break
            if mr and bar["Close"] > bar["SMA5"]:
                exit_px, reason = float(bar["Close"]), "5-day MA"; break
            if not mr and bar["Close"] < bar["EMA50"]:
                exit_px, reason = float(bar["Close"]), "trend break"; break
            if j - (i + 1) + 1 >= tstop:
                exit_px, reason = float(bar["Close"]), "time"; break
            hh = max(hh, float(bar["High"]))
            if not mr and hh >= entry + C.BREAKEVEN_AT_R * risk:  # manage after the close
                stop = max(stop, entry)
                if prof["trail"]:
                    stop = max(stop, hh - C.CHANDELIER_ATR * float(bar["ATR"]))
            j += 1
        if exit_px is None:
            break
        exit_px *= (1 - slip)
        trades.append({"date": str(df.index[i + 1].date()), "setup": setup, "half": half,
                       "r": round((exit_px - entry) / risk, 2), "reason": reason,
                       "days": j - i, "score": int(sc),
                       "exit_date": str(df.index[j].date())})
        i = j + 1
    return trades


def portfolio(allt, prof):
    """Replay trades as one account: max open positions, max new trades per week,
    best score first on the same day. Returns account-level stats in % of account."""
    risk_pct = prof["risk_per_trade"] * 100
    by_day = {}
    for t in allt:
        by_day.setdefault(t["date"], []).append(t)
    open_exits, taken, week_count = [], [], {}
    for day in sorted(by_day):
        open_exits = [e for e in open_exits if e > day]   # exited before today's open
        wk = pd.Timestamp(day).to_period("W").strftime("%Y-%W")
        for t in sorted(by_day[day], key=lambda x: -x["score"]):
            if len(open_exits) >= prof["max_open"] or week_count.get(wk, 0) >= prof["max_per_week"]:
                break
            if any(o["ticker"] == t["ticker"] and o["exit_date"] > day for o in taken[-20:]):
                continue
            taken.append(t); open_exits.append(t["exit_date"]); week_count[wk] = week_count.get(wk, 0) + 1
    eq, cum, peak, mdd, curve = 0, 0.0, 0.0, 0.0, []
    for t in sorted(taken, key=lambda x: x["exit_date"]):
        cum += t["r"] * risk_pct * (0.5 if t["half"] else 1.0)
        peak, mdd = max(peak, cum), max(mdd, peak - cum)
        curve.append({"date": t["exit_date"], "pct": round(cum, 2)})
    rs = np.array([t["r"] for t in taken]) if taken else np.array([0.0])
    return {"acct_trades": len(taken), "acct_return_pct": round(cum, 1),
            "acct_return_per_year_pct": round(cum / YEARS, 1),
            "acct_max_drawdown_pct": round(mdd, 1),
            "acct_win_rate": round(100 * float((rs > 0).mean()), 1),
            "acct_avg_r": round(float(rs.mean()), 2),
            "acct_curve": curve[::max(1, len(curve) // 150)]}


def summarize(allt, prof, years):
    rs = np.array([t["r"] for t in allt]) if allt else np.array([])
    wins, losses = rs[rs > 0], rs[rs <= 0]
    by_setup = {}
    for s in S.SETUP_ORDER:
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
        "by_setup": by_setup, "by_score": score_bands, "exits": reasons,
        "equity_r": equity[::max(1, len(equity) // 150)],
    }


def main():
    data = load(C.WATCHLIST + [C.MARKET_INDEX], period=f"{YEARS}y")
    idx = data[C.MARKET_INDEX]
    v = yf.download(C.VOL_INDEX, period=f"{YEARS}y", progress=False, auto_adjust=True)
    vix = v["Close"].squeeze() if len(v) else None
    profiles = {}
    for k, prof in C.PROFILES.items():
        allt = []
        for t in C.WATCHLIST:
            if t in data:
                for tr in simulate(data[t], idx, vix, prof):
                    tr["ticker"] = t
                    allt.append(tr)
        profiles[k] = summarize(allt, prof, YEARS)
        profiles[k].update(portfolio(allt, prof))
    res = dict(profiles[C.ACTIVE_PROFILE])
    res.update({
        "active_profile": C.ACTIVE_PROFILE,
        "profiles": profiles,
        "note": (f"Each trade risks 1R. Technical rules only (no news/earnings filter). "
                 f"{C.SLIPPAGE*100:.2f}% slippage per side, no commissions. Account stats replay the "
                 f"trades with the position and weekly limits; simple (non-compounded) returns."),
    })
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "backtest.json"), "w") as f:
        json.dump(res, f, indent=1)
    for k, p in profiles.items():
        print(json.dumps({kk: vv for kk, vv in p.items() if kk not in ("equity_r", "acct_curve")}))


if __name__ == "__main__":
    main()
