"""Olshansk/rss-feeds：各家官方部落格 feed（Google AI、Mistral、xAI、Groq、Cohere、Ollama、Meta AI）。"""
import datetime as dt

from fetch.common import http_get, raw_gh
from .base import official_title_ok, parse_feed, signal, tw_date

FEEDS = {"google_ai": "Google AI", "mistral": "Mistral", "xainews": "xAI", "groq": "Groq",
         "cohere": "Cohere", "ollama": "Ollama", "meta_ai": "Meta AI"}
STALE_DAYS = 45


def _one(ctx, feed, label):
    name = f"olshansk:{feed}"
    if ctx["fail"] & {"olshansk", name, feed}:
        raise RuntimeError("AIINTEL_FAIL 模擬失敗")
    entries = [e for e in parse_feed(http_get(raw_gh("Olshansk/rss-feeds", f"feeds/feed_{feed}.xml"))) if e["published"]]
    cutoff = ctx["now"] - dt.timedelta(hours=ctx["official_h"])
    latest = max((e["published"] for e in entries), default=None)
    items = []
    for e in entries:
        if e["published"] >= cutoff and e["url"] and official_title_ok(e["title"]):
            items.append(signal(id=f"{name}:{e['url']}", date=ctx["today"], kind="official", source=name,
                                title=f"{label} 公告：{e['title']}", url=e["url"], score=72,
                                published_at=tw_date(e["published"]), summary=e["summary"],
                                tags=["official", feed.replace("_", "-")]))
    stale = latest is None or ctx["now"] - latest > dt.timedelta(days=STALE_DAYS)
    return {"name": name, "items": items, "last_item_at": tw_date(latest) if latest else None,
            "stale": stale, "error": None, "state": None}


def collect(ctx):
    out = []
    for feed, label in FEEDS.items():
        try:
            out.append(_one(ctx, feed, label))
        except Exception as e:  # noqa: BLE001
            out.append({"name": f"olshansk:{feed}", "items": [], "last_item_at": None, "stale": False,
                        "error": str(e)[:300], "state": None})
    return out
