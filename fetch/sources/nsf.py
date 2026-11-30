"""NSF 計畫公告 RSS：只收標題或描述提到 AI／運算／資料的項目；截止日盡量從描述抽，抽不到就留空。"""
import datetime as dt
import re
import xml.etree.ElementTree as ET

from ..common import http_get, make_item, to_date, today, clean

NAME = "nsf"
URL = "https://www.nsf.gov/rss/rss_www_funding_pgm_annc_inf.xml"
KEY_CI = re.compile(r"\b(artificial intelligence|machine learning|computing|data)\b", re.I)
KEY_AI = re.compile(r"\bAI\b")          # 大小寫要分（ai 會誤中其他字）
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
DEADLINE = re.compile(
    rf"(?:deadline|due(?: date)?|closes?)\W{{0,20}}?(?:is |on |:)?\s*({_MONTH}\s+\d{{1,2}},?\s+\d{{4}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})",
    re.I)


def _parse_date(s):
    s = s.strip().replace("Sept", "Sep")
    for fmt in ("%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y", "%b. %d, %Y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def extract_deadline(text):
    m = DEADLINE.search(text or "")
    return _parse_date(m.group(1)) if m else None


def fetch(fetched_at):
    root = ET.fromstring(http_get(URL, binary=True))
    nodes = root.findall("./channel/item")
    if not nodes:
        raise RuntimeError("NSF RSS 沒有任何 item（格式可能改了）")
    day, out = today(), []
    for n in nodes:
        title = clean(n.findtext("title"), 160)
        link = clean(n.findtext("link")) or clean(n.findtext("guid"))
        desc = clean(n.findtext("description"))
        if not title or not link:
            continue
        text = f"{title} {desc or ''}"
        if not (KEY_CI.search(text) or KEY_AI.search(text)):
            continue
        dl = extract_deadline(desc)
        if dl and dl < day:
            continue
        it = make_item(
            source=NAME, ref=link,
            category="grant", title=title, provider="NSF", url=link,
            description=desc, value="美國聯邦補助（金額見公告）", claim_deadline=dl,
            region=["us"], tags=["nsf", "us-federal"],
            extra={k: v for k, v in {"published": to_date(n.findtext("pubDate"))}.items() if v},
            fetched_at=fetched_at,
        )
        it["value"] = "美國聯邦補助（金額見公告）"      # 直接覆寫：short_value 會砍掉全形括號後面的字
        out.append(it)
    return out
