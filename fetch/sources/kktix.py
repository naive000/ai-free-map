"""KKTIX 活動（台灣售票／報名平台）：events.atom 近 100 筆 → 只收「AI 相關且是比賽類」且還沒結束的。

atom 只有 100 筆、比賽很少，回 0 筆是常態（課程、講座、工作坊、meetup、研討會、演唱會佔絕大多數）。
atom 的 <content> 只有「時間：起 ~ 迄」與「地點」（活動本身的時間，不是報名截止）。符合的活動再開個別活動頁（200，帶 JSON-LD Event），
用 offers 的 validThrough（售票／報名結束時間）當 claim_deadline；活動頁 403 或解析不到就不追，claim_deadline 填 None，
改用 atom 的活動結束時間判斷有沒有過期。
"""
import datetime as dt
import html as htmllib
import json
import re
import time
import xml.etree.ElementTree as ET

from ..common import BROWSER_UA, OFFLINE, TZ, clean, http_get, is_ai_related, make_item, to_date, today

NAME = "kktix"
FEED = "https://kktix.com/events.atom"
HDR = {"User-Agent": BROWSER_UA}
MAX_PAGES = 80
SLEEP = 0.4
NS = {"a": "http://www.w3.org/2005/Atom"}

# 比賽類：標題要有比賽字樣，或摘要有明確的比賽字樣（黑客松、徵件…；單獨的「競賽」「比賽」出現在摘要太容易是課程廣告）
CONTEST_TITLE = re.compile(r"黑客松|hackathon|datathon|競賽|大賽|挑戰賽|創作賽|徵件|徵稿|選拔賽|contest|competition|cup\b|盃", re.I)
CONTEST_SUMMARY = re.compile(r"黑客松|hackathon|datathon|徵件|徵稿|創作賽|挑戰賽|大賽", re.I)
# 標題帶這些字就不是比賽：課程、講座、工作坊、meetup、研討會、說明會…
NOT_CONTEST_TITLE = re.compile(
    r"課程|講座|工作坊|workshop|meet[\s-]?up|研討會|論壇|說明會|分享會|沙龍|訓練營|培訓|班(?=$|[\s（(【\]｜|\-])|認證|webinar|直播課|"
    r"演唱會|展覽|音樂會|講堂|讀書會|座談|座談會|見面會|粉絲", re.I)
_TIME = re.compile(r"時間[:：]\s*(\d{4}/\d{1,2}/\d{1,2})\s*(\d{1,2}:\d{2})?(?:\(([+-]\d{4})\))?\s*(?:[~～]\s*(\d{4}/\d{1,2}/\d{1,2})\s*(\d{1,2}:\d{2})?(?:\(([+-]\d{4})\))?)?")
_PLACE = re.compile(r"地點[:：]\s*([^\n]+)")


def _iso(d, t, tz):
    """'2026/12/04' + '09:00' + '+0800' → '2026-12-04T09:00:00+08:00'（沒有時間就只回日期）。"""
    y, mo, dd = (int(x) for x in d.split("/"))
    try:
        day = dt.date(y, mo, dd).isoformat()
    except ValueError:
        return None
    if not t:
        return day
    z = f"{tz[:3]}:{tz[3:]}" if tz else "+08:00"
    return f"{day}T{int(t.split(':')[0]):02d}:{t.split(':')[1]}:00{z}"


def _parse_feed(xml):
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise RuntimeError(f"KKTIX events.atom 不是合法 XML（可能被擋或改版）：{e}") from e
    if not root.tag.endswith("feed"):
        raise RuntimeError(f"KKTIX events.atom 根節點不是 feed：{root.tag}")
    entries = []
    for e in root.findall("a:entry", NS):
        def tx(tag):
            n = e.find(tag, NS)
            return (n.text or "").strip() if n is not None and n.text else ""
        link = e.find("a:link[@rel='alternate']", NS)
        content = htmllib.unescape(tx("a:content"))
        m = _TIME.search(content)
        starts = ends = None
        if m:
            starts = _iso(m.group(1), m.group(2), m.group(3))
            ends = _iso(m.group(4), m.group(5), m.group(6)) if m.group(4) else None
        pl = _PLACE.search(content)
        au = e.find("a:author/a:name", NS)
        entries.append({
            "id": tx("a:id"), "title": clean(tx("a:title")) or "", "summary": clean(tx("a:summary")) or "",
            "url": link.get("href") if link is not None else "", "starts": starts, "ends": ends,
            "place": clean(pl.group(1)) if pl else None, "author": clean(au.text) if au is not None and au.text else None,
        })
    return entries


def _is_contest(en):
    t, s = en["title"], en["summary"]
    if NOT_CONTEST_TITLE.search(t):
        return False
    return bool(CONTEST_TITLE.search(t) or CONTEST_SUMMARY.search(s))


def _ref(en):
    """atom entry id 'tag:kktix.com,2005:Event/127042' → 'Event/127042'；沒有 id 就用活動網址路徑。"""
    m = re.search(r"((?:Collection)?Event/\d+)\s*$", en["id"])
    if m:
        return m.group(1)
    m = re.match(r"https?://([^/]+)/events/([^/?#]+)", en["url"])
    return f"{m.group(1)}/{m.group(2)}" if m else None


def _event_page(url):
    """個別活動頁 → (JSON-LD Event dict 或 None)。403／連不上／沒有 JSON-LD 都回 None（不追）。"""
    try:
        html = http_get(url, headers=HDR)
    except RuntimeError:
        return None
    for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            j = json.loads(m.group(1))
        except ValueError:
            continue
        for g in (j if isinstance(j, list) else [j]):
            if isinstance(g, dict) and g.get("@type") == "Event":
                return g
    return None


def _ticket_deadline(ev):
    """JSON-LD offers 的售票結束時間（validThrough，取最晚的）→ 台灣日期；沒有回 None。"""
    best = None
    for o in (ev or {}).get("offers") or []:
        v = o.get("validThrough") if isinstance(o, dict) else None
        d = to_date(v)
        if d and (best is None or d > best):
            best = d
    return best


def fetch(fetched_at):
    day = today()
    entries = _parse_feed(http_get(FEED, headers=HDR))
    if not entries:
        raise RuntimeError("KKTIX events.atom 沒有任何 entry（格式變了？）")
    out, seen, requests = [], set(), 1
    for en in entries:
        if not is_ai_related(en["title"], en["summary"]) or not _is_contest(en):
            continue
        ref = _ref(en)
        if not ref or ref in seen or not en["url"]:
            continue
        end = to_date(en["ends"] or en["starts"])
        if end and end < day:
            continue                                   # 活動本身已經結束
        ev = None
        if requests < MAX_PAGES:
            if not OFFLINE:
                time.sleep(SLEEP)
            requests += 1
            ev = _event_page(en["url"])
        deadline = _ticket_deadline(ev)
        if deadline and deadline < day:
            continue                                   # 報名／售票已結束
        seen.add(ref)
        prices = [o.get("price") for o in (ev or {}).get("offers") or [] if isinstance(o, dict) and o.get("price") is not None]
        extra = {"kind": "contest"}
        if prices:
            extra["ticket_twd_min"] = int(min(prices))
        out.append(make_item(
            source=NAME, ref=ref, category="hackathon",
            title=en["title"], provider=en["author"] or "KKTIX", url=en["url"],
            value=None, prize_usd=None, claim_deadline=deadline,
            description=en["summary"][:600], starts_at=en["starts"], ends_at=en["ends"],
            location=en["place"], mode=None, region=["taiwan"], tags=["kktix", "contest"],
            extra=extra, fetched_at=fetched_at,
        ))
    return out
