"""Is a stock "hot" on social media right now? (the fire icon on the dashboard)

Sources (free, no account needed):
  * ApeWisdom: ticker mentions across Reddit (wallstreetbets, stocks, investing, ...) in the
    last 24 hours, and the 24 hours before that.
  * StockTwits: the symbols trending on StockTwits right now.
Hot = mentioned a lot AND buzz is jumping (or it's a top-10 most-mentioned ticker, or trending
on StockTwits). Buzz is shown as information only: it doesn't change buy/short decisions,
because heavy chatter often comes right before a reversal.
"""
import json, urllib.request

import config as C

UA = {"User-Agent": "Mozilla/5.0 signalbot", "Accept": "application/json"}


def _get(url, timeout=12):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def reddit_mentions(pages=3):
    out = {}
    for pg in range(1, pages + 1):
        try:
            d = _get(f"https://apewisdom.io/api/v1.0/filter/all-stocks/page/{pg}")
        except Exception:
            break
        for x in d.get("results", []):
            t = str(x.get("ticker", "")).upper()
            if t and t not in out:
                out[t] = {"rank": int(x.get("rank") or 999), "mentions": int(x.get("mentions") or 0),
                          "mentions_prev": int(x.get("mentions_24h_ago") or 0),
                          "rank_prev": int(x.get("rank_24h_ago") or 999)}
        if pg >= int(d.get("pages") or 1):
            break
    return out


def stocktwits_trending():
    try:
        d = _get("https://api.stocktwits.com/api/2/trending/symbols.json")
        return [str(s.get("symbol", "")).upper() for s in d.get("symbols", [])]
    except Exception:
        return None


def heat(tickers):
    """{ticker: {hot, score 0-100, reason, mentions, ...}} plus a status line."""
    red = reddit_mentions()
    st = stocktwits_trending()
    st_rank = {t: i + 1 for i, t in enumerate(st or [])}
    ok = bool(red) or st is not None
    res = {}
    for t in tickers:
        m = red.get(t)
        mentions = m["mentions"] if m else 0
        prev = m["mentions_prev"] if m else 0
        jump = (mentions / prev) if prev else (2.0 if mentions >= C.HOT_MIN_MENTIONS else 0)
        on_st = t in st_rank
        reasons = []
        if m and mentions >= C.HOT_MIN_MENTIONS and jump >= C.HOT_MENTION_JUMP:
            reasons.append(f"Reddit mentions {mentions} in 24h, up {jump:.1f}x")
        if m and m["rank"] <= C.HOT_TOP_RANK:
            reasons.append(f"#{m['rank']} most-mentioned stock on Reddit")
        if on_st:
            reasons.append(f"trending on StockTwits (#{st_rank[t]})")
        hot = bool(reasons)
        sc = 0
        if m:
            sc += max(0, 40 - m["rank"]) + min(30, mentions // 5) + (20 if jump >= C.HOT_MENTION_JUMP else 0)
        if on_st:
            sc += 30
        res[t] = {"hot": hot, "score": int(min(100, sc)), "mentions": mentions, "mentions_prev": prev,
                  "rank": m["rank"] if m else None, "stocktwits": st_rank.get(t),
                  "reason": "; ".join(reasons) if reasons else
                  (f"Reddit mentions {mentions} in 24h (#{m['rank']})" if m else "Quiet on social media")}
    status = ("Social data: Reddit (ApeWisdom)" + (" + StockTwits" if st is not None else "")) if ok \
        else "Social data unavailable right now"
    return res, status
