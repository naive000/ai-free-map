"""Hacker News（Algolia）：近 36 小時、points ≥ 30、標題含 AI 關鍵字，取前 5。"""
import datetime as dt
import re

from fetch.common import OFFLINE, get_json
from .base import signal, tw_date

API = "https://hn.algolia.com/api/v1/search_by_date?tags=story&numericFilters=points>=30,created_at_i>{ts}&hitsPerPage=100"
KEYWORDS = re.compile(r"\b(ai|llms?|gpt|claude|gemini|openai|anthropic|models?|agents?|deepseek|mistral|llama|qwen)\b", re.I)
TOP = 5


def _fetch(ctx):
    # cutoff 取整點，讓同一小時內網址一致（.cache 的 key 是網址）；離線時往前找最近一份快取
    base = int((ctx["real_now"] - dt.timedelta(hours=36)).timestamp()) // 3600 * 3600
    last = None
    for k in range(0, 72 if OFFLINE else 1):
        try:
            return get_json(API.format(ts=base - k * 3600), retries=1)
        except RuntimeError as e:
            last = e
    raise last


def collect(ctx):
    hits = (_fetch(ctx) or {}).get("hits")
    if hits is None:
        raise RuntimeError("HN 回傳格式不符")
    ai = [h for h in hits if h.get("title") and KEYWORDS.search(h["title"])]
    ai.sort(key=lambda h: h.get("points") or 0, reverse=True)
    items = []
    for h in ai[:TOP]:
        oid = h["objectID"]
        hn_url = f"https://news.ycombinator.com/item?id={oid}"
        pts, com = h.get("points") or 0, h.get("num_comments") or 0
        created = dt.datetime.fromtimestamp(h["created_at_i"], dt.timezone.utc) if h.get("created_at_i") else None
        items.append(signal(
            id=f"hn:community:{oid}", date=ctx["today"], kind="community", source="hn",
            title=f"HN 熱議：{h['title']}（{pts} 分，{com} 則留言）", url=h.get("url") or hn_url,
            score=min(75, 30 + pts // 10), published_at=tw_date(created) if created else None,
            summary=f"Hacker News {pts} 分、{com} 則留言；討論串 {hn_url}", tags=["hn", "community"]))
    last = max((h["created_at_i"] for h in hits if h.get("created_at_i")), default=None)
    return [{"name": "hn", "items": items, "stale": False, "error": None, "state": None,
             "last_item_at": tw_date(dt.datetime.fromtimestamp(last, dt.timezone.utc)) if last else None}]
