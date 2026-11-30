"""Anthropic 官方更新：release notes（.md）依 `### Month D, YYYY` 分段；失敗改用 Olshansk feed。"""
import datetime as dt
import re

from fetch.common import clean, http_get, raw_gh
from .base import parse_feed, signal, tw_date

URL = "https://platform.claude.com/docs/en/release-notes/overview.md"
PAGE = "https://platform.claude.com/docs/en/release-notes/overview"
FALLBACK = raw_gh("Olshansk/rss-feeds", "feeds/feed_anthropic_news.xml")
HEAD = re.compile(r"^###\s+([A-Z][a-z]+ \d{1,2}, \d{4})\s*$", re.M)
KEY = re.compile(r"launch|announc|deprecat|retire|introduc|now available|released|new model|pricing|generally available", re.I)
LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


def _plain(s):
    s = LINK.sub(r"\1", s)
    return clean(re.sub(r"[*`_]{1,3}", "", s))


def _first_sentence(s, n=70):
    s = _plain(s) or ""
    m = re.match(r"(.+?[.。!?])(\s|$)", s)
    s = m.group(1) if m else s
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _from_md(ctx):
    text = http_get(URL)
    marks = list(HEAD.finditer(text))
    if not marks:
        raise RuntimeError("release notes 找不到 `### 日期` 段落")
    cutoff = tw_date(ctx["now"] - dt.timedelta(hours=ctx["official_h"]))
    items, last = [], None
    for i, m in enumerate(marks):
        d = dt.datetime.strptime(m.group(1), "%B %d, %Y").date().isoformat()
        last = max(last, d) if last else d
        if d < cutoff:
            continue
        body = text[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(text)]
        bullets = [b for b in re.findall(r"^\* (.+)$", body, re.M)]
        paras = [p for p in re.split(r"\n\s*\n", body.strip()) if p.strip()]
        key = next((b for b in bullets if KEY.search(b)), None)
        lead = _first_sentence(key or (bullets[0] if bullets else (paras[0] if paras else "")))
        n = len(bullets)
        title = f"Anthropic 平台更新（{d}）：{lead}" + (f" 等 {n} 項" if n > 1 else "")
        summary = " ".join((_first_sentence(b, 90) or "") for b in bullets[:3]) if bullets else (_plain(body) or "")
        items.append(signal(id=f"anthropic:official:{d}", date=ctx["today"], kind="official", source="anthropic",
                            title=title, url=f"{PAGE}#{dt.datetime.strptime(d, '%Y-%m-%d').strftime('%B-%-d-%Y').lower()}",
                            score=85, published_at=d, summary=summary, tags=["official", "anthropic", "release-notes"]))
    return items, last


def _from_feed(ctx):
    entries = parse_feed(http_get(FALLBACK))
    cutoff = ctx["now"] - dt.timedelta(hours=ctx["official_h"])
    items, last = [], None
    for e in entries:
        if not e["published"]:
            continue
        d = tw_date(e["published"])
        last = max(last, d) if last else d
        if e["published"] >= cutoff and e["title"] and e["url"]:
            items.append(signal(id=f"anthropic:official:{e['url']}", date=ctx["today"], kind="official", source="anthropic",
                                title=f"Anthropic 公告：{e['title']}", url=e["url"], score=85, published_at=d,
                                summary=e["summary"], tags=["official", "anthropic", "news"]))
    return items, last


def collect(ctx):
    try:
        items, last = _from_md(ctx)
    except Exception as e:  # noqa: BLE001
        print(f"  ! anthropic release notes 失敗（{e}），改用 Olshansk feed")
        items, last = _from_feed(ctx)
    return [{"name": "anthropic", "items": items, "last_item_at": last, "stale": False, "error": None, "state": None}]
