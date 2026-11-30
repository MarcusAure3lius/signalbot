"""Flatten output/signals.json into dashboard data files (output/dash/*.json).
v6: per-style columns for both sides. Long = c_/b_/a_/u_, short = cx_/bx_/ax_/ux_
(conservative / balanced / aggressive / ultra)."""
import json, os
import config as C

STYLES = {"conservative": "c", "balanced": "b", "aggressive": "a", "ultra": "u"}

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "output", "signals.json")
DST = os.path.join(HERE, "output", "dash")


def _side_fields(pre, pv):
    pp = pv["plan"]
    return {
        f"{pre}_signal": pv["signal"], f"{pre}_setup": pv["setup"], f"{pre}_strong": pv.get("strong", False),
        f"{pre}_why_not": "; ".join(pv["blocks"]) or "All rules pass",
        f"{pre}_why": pv.get("why") or [], f"{pre}_score": pv.get("score"),
        f"{pre}_entry": pp["entry"], f"{pre}_stop": pp["stop"], f"{pre}_target": pp["target"],
        f"{pre}_stop_pct": pp["stop_pct"], f"{pre}_shares": pp["shares"],
        f"{pre}_risk_dollars": pp["dollars_at_risk"], f"{pre}_rr": pp.get("reward_risk"),
        f"{pre}_exit_rule": pp.get("exit_rule"), f"{pre}_half": pp.get("half_size"),
        f"{pre}_sell_by": pp.get("sell_by"), f"{pre}_hold": pp.get("hold_text"), f"{pre}_days": pp.get("time_stop_days"),
    }


def build(d):
    """signals.json dict -> the flat tables the dashboards draw."""
    m = d["market"]
    market = [{
        "as_of": d["as_of"], "generated": d["generated"],
        "status": "Risk-on" if m["risk_on"] else "Risk-off",
        "regime_score": m["score"], "vix": m["vix"], "qqq": m["qqq"],
        "qqq_vs_200": m["qqq_vs_200"], "qqq_vs_50": m["qqq_vs_50"],
        "notes": "; ".join(m["notes"]) or "All clear",
        "open_positions": d["account"]["open_positions"], "max_positions": d["account"]["max_positions"],
        "trades_this_week": d["account"]["trades_this_week"], "max_per_week": d["account"]["max_per_week"],
        "account_size": d["account"]["size"], "risk_pct": d["account"]["risk_pct"],
        "dist_days": m.get("dist_days"), "active_profile": d.get("active_profile", "balanced"),
        "social_status": d.get("social_status", ""),
    }]
    for k, pre in STYLES.items():
        mp = (m.get("profiles") or {}).get(k)
        if mp:
            market[0][f"{pre}_status"] = "Risk-on" if mp["risk_on"] else "Risk-off"
            market[0][f"{pre}_notes"] = "; ".join(mp["notes"]) or "All clear"
            market[0][f"{pre}x_status"] = "Short OK" if mp.get("short_ok") else "No shorts"
            market[0][f"{pre}x_notes"] = "; ".join(mp.get("short_notes") or []) or "Market weak enough to short"
    sig, heads = [], []
    for x in d["signals"]:
        p, b = x["plan"], x["breakdown"]
        row = {
            "ticker": x["ticker"], "group": x.get("group") or C.GROUP_OF.get(x["ticker"], "Other"), "signal": x["signal"], "setup": x["setup"],
            "score": x["score"], "score_short": x.get("score_short"),
            "price": x["price"], "change_pct": x["change_pct"], "rsi": x["rsi"], "adx": x["adx"],
            "rs_vs_qqq": x["rs_vs_qqq"], "news": x["news_score"], "earnings": x["earnings"],
            "earnings_days": x.get("earnings_days"), "past_earnings": x.get("past_earnings") or [],
            "entry": p["entry"], "stop": p["stop"], "target": p["target"], "stop_pct": p["stop_pct"],
            "shares": p["shares"], "position_value": p["position_value"], "risk_dollars": p["dollars_at_risk"],
            "why_not": "; ".join(b2 for b2 in x["blocks"]) or "All rules pass",
            "s_trend": b["trend"], "s_momentum": b["momentum"], "s_rs": b["rel_strength"],
            "s_volume": b["volume"], "s_news": b["news"], "s_market": b["market"],
            "setups": ", ".join(x.get("setups") or []) or "-",
            "short_setups": ", ".join(x.get("short_setups") or []) or "-", "rsi2": x.get("rsi2"),
            "stage2": x.get("stage2"), "stage4": x.get("stage4"), "squeeze_on": x.get("squeeze_on"),
            "pct_from_52w_high": x.get("pct_from_52w_high"), "atr_pct": x.get("atr_pct"), "kind": x.get("kind"),
            "analysis": x.get("analysis"), "analyst": x.get("analyst") or {}, "upside": x.get("upside"),
            "ta": x.get("ta") or [], "hot": bool(x.get("hot")), "heat": x.get("heat", 0),
            "buzz": x.get("buzz", ""), "mentions": x.get("mentions", 0),
            "spark": x.get("spark") or [],
        }
        for k, pre in STYLES.items():
            pv = (x.get("profiles") or {}).get(k)
            if not pv:
                continue
            if "long" in pv:                                  # v6 shape: {long: ..., short: ...}
                row.update(_side_fields(pre, pv["long"]))
                row.update(_side_fields(pre + "x", pv["short"]))
            else:                                             # older scan output
                row.update(_side_fields(pre, pv))
        sig.append(row)
        for h in x["headlines"][:3]:
            heads.append({"ticker": x["ticker"], "date": h["date"], "publisher": h["publisher"],
                          "title": h["title"], "score": h["score"], "url": h["url"]})
    bt = d.get("backtest") or {}
    keys = ("years", "trades", "trades_per_year", "win_rate", "avg_r", "avg_win_r", "avg_loss_r",
            "profit_factor", "avg_days", "total_r", "max_drawdown_r", "risk_pct",
            "acct_trades", "acct_return_pct", "acct_return_per_year_pct", "acct_max_drawdown_pct",
            "acct_win_rate", "acct_avg_r")
    bt_sum, equity, bands = [], [], []
    active = d.get("active_profile", "balanced")
    for side, profs in (("long", bt.get("profiles") or {active: bt} if bt else {}),
                        ("short", bt.get("profiles_short") or {})):
        for k in sorted(profs, key=lambda k: k != active):        # active style first
            p = profs[k]
            row = {"profile": k, "side": side, "label": p.get("profile", k.title()), **{kk: p.get(kk) for kk in keys}}
            row.update({f"exit_{kk}": v for kk, v in (p.get("exits") or {}).items()})
            bt_sum.append(row)
            for n, e in enumerate(p.get("acct_curve") or []):
                equity.append({"id": f"{side}-{k}-{n}", "profile": k, "side": side, "n": n + 1,
                               "date": e["date"], "pct": e["pct"]})
            for kk, v in (p.get("by_score") or {}).items():
                bands.append({"id": f"{side}-{k}-score-{kk}", "profile": k, "side": side, "kind": "score", "band": kk, **v})
            for kk, v in (p.get("by_tier") or {}).items():
                bands.append({"id": f"{side}-{k}-tier-{kk}", "profile": k, "side": side, "kind": "tier", "band": kk, **v})
            for kk, v in (p.get("by_setup") or {}).items():
                bands.append({"id": f"{side}-{k}-setup-{kk}", "profile": k, "side": side, "kind": "setup", "band": kk, **v})
    try:
        import intraday
        tested = intraday.TESTED
    except Exception:
        tested = {}
    return {"market": market, "signals": sig, "headlines": heads, "positions": d["positions"],
            "groups": d.get("groups") or [], "backtest": bt_sum, "equity": equity, "bands": bands,
            "day_bt": bt.get("intraday") or {}, "day_tested": tested}


def main():
    d = json.load(open(SRC))
    os.makedirs(DST, exist_ok=True)
    out = build(d)
    for k, v in out.items():
        json.dump(v, open(os.path.join(DST, f"{k}.json"), "w"))
    print({k: len(v) for k, v in out.items()})


if __name__ == "__main__":
    main()
