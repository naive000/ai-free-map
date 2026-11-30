"""OpenAI 官方新聞 RSS：只取窗口內、標題符合發布類關鍵字的項目。"""
import datetime as dt

from fetch.common import http_get
from .base import official_title_ok, parse_feed, signal, tw_date

URL = "https://openai.com/news/rss.xml"


def collect(ctx):
    entries = parse_feed(http_get(URL))
    cutoff = ctx["now"] - dt.timedelta(hours=ctx["official_h"])
    items, last = [], None
    for e in entries:
        if not e["published"]:
            continue
        d = tw_date(e["published"])
        last = max(last, d) if last else d
        if e["published"] >= cutoff and e["url"] and official_title_ok(e["title"]):
            items.append(signal(id=f"openai:official:{e['url']}", date=ctx["today"], kind="official", source="openai",
                                title=f"OpenAI 公告：{e['title']}", url=e["url"], score=85, published_at=d,
                                summary=e["summary"], tags=["official", "openai"]))
    return [{"name": "openai", "items": items, "last_item_at": last, "stale": False, "error": None, "state": None}]
