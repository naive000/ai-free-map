"""國科會（NSTC）RSS：最新消息、活動訊息、新聞稿三個頻道（hr 是人事，不收）。
只收可申請的補助／徵求／徵案／徵件公告。政府網站條款寫非商業用途 → 只放名稱、截止日、連結：
description、value、eligibility 一律 None，extra.license = "non-commercial"、extra.license_limited = True。"""
import datetime as dt
import email.utils
import re
import time
import xml.etree.ElementTree as ET

from ..common import BROWSER_UA, OFFLINE, TZ, http_get, is_ai_related, make_item, parse_tw_date, today, clean

NAME = "nstc"
FEEDS = ["https://www.nstc.gov.tw/nstc/rss/news",
         "https://www.nstc.gov.tw/nstc/rss/events",
         "https://www.nstc.gov.tw/nstc/rss/newsdata"]
PROVIDER = "國家科學及技術委員會"
MAX_AGE_DAYS = 120
DROPPED = []                   # 診斷用：每次 fetch() 重置

ACTION = re.compile(r"補助|資助|獎助|徵求|徵案|徵件|徵選|受理申請|受理.{0,12}申請|接受申請|開放申請|申請須知")
NEGATIVE = re.compile(
    r"名單|名冊|結果|成果|核定|通過|得獎|獲獎|頒獎|徵才|甄選|職缺|人事|約僱|約聘|約用|招考|助理|研究員|專任|人員|"
    r"標售|招標|採購|投標|維護|維修|暫停|停止|終止|延長|說明會|研討會|論壇|工作坊|座談|徵稿|論文|修正|修訂|草案|預告|"
    r"轉知|開幕|揭幕|圓滿|落幕|花絮|回顧|免責聲明")
_DATE = r"\d{2,4}\s*[年/.\-]\s*\d{1,2}\s*[月/.\-]\s*\d{1,2}\s*日?"
_RANGE_END = re.compile(rf"(?:至|~|～|－|—|到)\s*({_DATE})")
_BEFORE = re.compile(rf"({_DATE})[^。，,;；\n]{{0,16}}?(?:前|止|截止)")
_LABEL = re.compile(r"(?:受理申請|受理|申請|徵案|徵選|徵件|收件|報名|計畫申請)(?:期間|時間|期限|日期)|截止(?:日期|日|時間)")
_TRAIL_DATE = re.compile(r"\s*\d{2,3}年\d{1,2}月\d{1,2}日\s*$")


def _first_end(win):
    cands = [m for m in (_RANGE_END.search(win), _BEFORE.search(win)) if m]
    if not cands:
        return None
    return parse_tw_date(min(cands, key=lambda x: x.start()).group(1))


def _deadline(title, desc):
    """標題裡的「自即日起至 115年12月24日止」優先；其次描述裡「申請期限」之類標籤後的結束日。只用來算截止日，描述不存。"""
    d = _first_end(title)
    if d:
        return d
    for m in _LABEL.finditer(desc or ""):
        d = _first_end(desc[m.end(): m.end() + 160].split("。")[0])
        if d:
            return d
    return None


def _plain(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def _published(s):
    try:
        return email.utils.parsedate_to_datetime(s).astimezone(TZ).date().isoformat()
    except (TypeError, ValueError):
        return None


def _age_days(published, day):
    try:
        return (dt.date.fromisoformat(day) - dt.date.fromisoformat(published)).days
    except (TypeError, ValueError):
        return None


def fetch(fetched_at):
    DROPPED.clear()
    day, seen, out = today(), set(), []
    for i, url in enumerate(FEEDS):
        if i and not OFFLINE:
            time.sleep(0.4)
        raw = http_get(url, binary=True, headers={"User-Agent": BROWSER_UA})
        try:
            nodes = ET.fromstring(raw).findall("./channel/item")
        except ET.ParseError as e:
            raise RuntimeError(f"NSTC RSS 不是合法 XML：{url}（{e}）") from e
        if not nodes:
            raise RuntimeError(f"NSTC RSS 沒有任何 item（格式可能改了）：{url}")
        for n in nodes:
            title = clean(n.findtext("title"))
            guid = clean(n.findtext("guid")) or clean(n.findtext("link"))
            link = clean(n.findtext("link"))
            if not title or not guid or not link or guid in seen:
                continue
            seen.add(guid)
            if NEGATIVE.search(title) or not ACTION.search(title):
                DROPPED.append(("標題不符可申請公告", title))
                continue
            desc = _plain(n.findtext("description"))
            published = _published(n.findtext("pubDate"))
            deadline = _deadline(title, desc)
            if deadline and deadline < day:
                DROPPED.append((f"已截止 {deadline}", title))
                continue
            if not deadline:
                age = _age_days(published, day)
                if age is not None and age > MAX_AGE_DAYS:
                    DROPPED.append((f"無截止日且公告已 {age} 天", title))
                    continue
            extra = {"kind": "grant", "ai_specific": bool(is_ai_related(title, desc)), "license": "non-commercial",
                     "license_limited": True, "published": published}
            out.append(make_item(
                source=NAME, ref=guid, category="grant", title=_TRAIL_DATE.sub("", title), provider=PROVIDER,
                url=link, description=None, value=None, eligibility=None, claim_deadline=deadline,
                region=["taiwan"], tags=["nstc", "tw-gov"],
                extra={k: v for k, v in extra.items() if v is not None}, fetched_at=fetched_at))
    return out
