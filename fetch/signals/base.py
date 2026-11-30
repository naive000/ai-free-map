"""signals 共用：訊號建構、RSS／Atom 解析、日期、關鍵字規則。"""
import datetime as dt
import email.utils
import re
import xml.etree.ElementTree as ET

from fetch.common import TZ, clean

KINDS = ("model_new", "price_drop", "free_added", "free_removed", "expiring", "official", "trending", "community", "page_change")

# 官方公告標題規則（openai、olshansk 共用）
INCLUDE = re.compile(r"\b(release|launch|introduc|model|pricing|deprecat|apis?\b|free|available)", re.I)
EXCLUDE = re.compile(r"customer|case study|podcast|stories", re.I)


def official_title_ok(title):
    return bool(title) and bool(INCLUDE.search(title)) and not EXCLUDE.search(title)


def signal(*, id, date, kind, source, title, url, score, published_at=None, summary=None, tags=None):
    """候選訊號。date 先放今天；真正的「第一次出現日」由 signals.py 合併時決定。"""
    return {
        "id": id, "date": date, "published_at": published_at, "kind": kind, "source": source,
        "title": clean(title, 160), "summary": clean(summary, 200) or "", "url": url,
        "score": max(0, min(100, int(round(score)))), "tags": list(dict.fromkeys(tags or [])),
    }


def tw_date(d):
    """aware datetime → 台灣日期字串。"""
    return d.astimezone(TZ).date().isoformat()


def parse_dt(s):
    """RFC822 或 ISO8601 → aware datetime（UTC）；失敗回 None。"""
    s = (s or "").strip()
    if not s:
        return None
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        d = None
    if d is None:
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _child_text(el, *names):
    for c in el:
        if _local(c.tag) in names and (c.text or "").strip():
            return c.text.strip()
    return None


def parse_feed(xml_text):
    """RSS 2.0 / Atom → [{title, url, summary, published(datetime|None)}]，依原順序。"""
    root = ET.fromstring(xml_text.lstrip("﻿").strip().encode("utf-8"))
    out = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        link = _child_text(el, "link")
        if not link:                               # Atom：<link href="..."/>
            for c in el:
                if _local(c.tag) == "link" and c.get("href"):
                    link = c.get("href")
                    if c.get("rel") in (None, "alternate"):
                        break
        out.append({
            "title": clean(_child_text(el, "title")),
            "url": (link or "").strip(),
            "summary": clean(_child_text(el, "description", "summary", "content", "encoded")),
            "published": parse_dt(_child_text(el, "pubDate", "published", "updated", "date")),
        })
    return out
