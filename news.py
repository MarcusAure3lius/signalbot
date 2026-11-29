"""Headline sentiment from Yahoo Finance news, scored with VADER + finance terms."""
from datetime import datetime, timedelta, timezone
import yfinance as yf
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

_an = SentimentIntensityAnalyzer()
_an.lexicon.update({
    "beat": 2.0, "beats": 2.0, "upgrade": 2.2, "upgraded": 2.2, "outperform": 1.8,
    "raises": 1.5, "raised": 1.2, "record": 1.2, "surge": 2.0, "surges": 2.0, "soars": 2.2,
    "rally": 1.5, "bullish": 2.0, "buyback": 1.5, "guidance raised": 2.0,
    "miss": -2.0, "misses": -2.0, "downgrade": -2.2, "downgraded": -2.2, "underperform": -1.8,
    "cuts": -1.5, "lawsuit": -1.8, "probe": -1.8, "investigation": -1.8, "antitrust": -1.5,
    "plunge": -2.2, "plunges": -2.2, "tumbles": -2.0, "slump": -1.8, "bearish": -2.0,
    "recall": -1.5, "layoffs": -1.0, "sec": -0.5, "warns": -1.8, "selloff": -1.8,
})


def _parse(item):
    c = item.get("content", item)
    title = c.get("title") or ""
    when = c.get("pubDate") or c.get("displayTime")
    if when:
        try:
            dt = datetime.fromisoformat(when.replace("Z", "+00:00"))
        except Exception:
            dt = None
    elif item.get("providerPublishTime"):
        dt = datetime.fromtimestamp(item["providerPublishTime"], tz=timezone.utc)
    else:
        dt = None
    url = ((c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url")
           or item.get("link") or "")
    pub = (c.get("provider") or {}).get("displayName") or item.get("publisher") or ""
    return title, dt, url, pub


def headline_sentiment(ticker, days=7):
    """Returns (avg_score -1..1 or None, headlines list)."""
    try:
        items = yf.Ticker(ticker).news or []
    except Exception:
        return None, []
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for it in items:
        title, dt, url, pub = _parse(it)
        if not title or (dt and dt < cutoff):
            continue
        s = _an.polarity_scores(title)["compound"]
        out.append({"title": title, "score": round(s, 2), "url": url, "publisher": pub,
                    "date": dt.strftime("%Y-%m-%d") if dt else ""})
    if not out:
        return None, []
    # weight newer headlines more
    w = [1.0 / (1 + i * 0.15) for i in range(len(out))]
    avg = sum(h["score"] * wi for h, wi in zip(out, w)) / sum(w)
    return round(avg, 2), out[:6]
