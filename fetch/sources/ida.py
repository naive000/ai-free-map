"""經濟部產業發展署（IDA）新聞發布 RSS（t=1）：只收受理補助申請類公告。
政府網站條款寫非商業用途 → 只放名稱、截止日、連結：description、value、eligibility 一律 None，
extra.license = "non-commercial"、extra.license_limited = True。
RSS 與公告內頁都沒有截止日（只在附件 PDF），所以 claim_deadline 一律 None，靠公告日 ≤120 天把關。"""
import datetime as dt
import re
import xml.etree.ElementTree as ET

from ..common import BROWSER_UA, http_get, is_ai_related, make_item, today, clean

NAME = "ida"
URL = "https://www.ida.gov.tw/ctlr?PRO=rss.RSSView&t=1"
PROVIDER = "經濟部產業發展署"
MAX_AGE_DAYS = 120
DROPPED = []                   # 診斷用：每次 fetch() 重置

ACTION = re.compile(r"補助|資助|獎助|徵求|徵案|徵件|徵選|受理申請|受理.{0,12}申請|接受申請|開放申請|申請須知")
NEGATIVE = re.compile(
    r"名單|名冊|結果|成果|核定|通過|得獎|獲獎|頒獎|揭曉|徵才|甄選|職缺|人事|約僱|約聘|約用|招考|助理|專任|人員|"
    r"標售|招標|採購|投標|維護|維修|暫停|停止|終止|延長|說明會|研討會|論壇|工作坊|座談|徵稿|論文|修正|修訂|草案|預告|"
    r"轉知|開幕|揭幕|圓滿|落幕|花絮|回顧|資格條件及補助科目")     # 最後一條是法規性質的資格／科目公告，不是受理公告
_PUB = re.compile(r"(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4})")
_MON = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}


def _published(s):
    """RSS 的 pubDate 帶「CST」（台灣時間，但標準解析器會當成美國中部），所以直接取字串裡的日期。"""
    m = _PUB.search(s or "")
    if not m or m.group(2).title() not in _MON:
        return None
    try:
        return dt.date(int(m.group(3)), _MON[m.group(2).title()], int(m.group(1))).isoformat()
    except ValueError:
        return None


def _age_days(published, day):
    try:
        return (dt.date.fromisoformat(day) - dt.date.fromisoformat(published)).days
    except (TypeError, ValueError):
        return None


def fetch(fetched_at):
    DROPPED.clear()
    raw = http_get(URL, binary=True, headers={"User-Agent": BROWSER_UA})
    try:
        nodes = ET.fromstring(raw).findall("./channel/item")
    except ET.ParseError as e:
        raise RuntimeError(f"IDA RSS 不是合法 XML（{e}）") from e
    if not nodes:
        raise RuntimeError("IDA RSS 沒有任何 item（格式可能改了）")
    day, seen, out = today(), set(), []
    for n in nodes:
        title = clean(n.findtext("title"))
        guid = clean(n.findtext("guid"))
        link = clean(n.findtext("link"))
        if not title or not guid or not link or guid in seen:
            continue
        seen.add(guid)
        if NEGATIVE.search(title) or not ACTION.search(title):
            DROPPED.append(("標題不符可申請公告", title))
            continue
        published = _published(n.findtext("pubDate"))
        age = _age_days(published, day)
        if age is not None and age > MAX_AGE_DAYS:
            DROPPED.append((f"無截止日且公告已 {age} 天", title))
            continue
        extra = {"kind": "grant", "ai_specific": bool(is_ai_related(title, clean(n.findtext("description")))),
                 "license": "non-commercial", "license_limited": True, "published": published}
        out.append(make_item(
            source=NAME, ref=guid, category="grant", title=title, provider=PROVIDER, url=link,
            description=None, value=None, eligibility=None, claim_deadline=None, region=["taiwan"],
            tags=["ida", "tw-gov"], extra={k: v for k, v in extra.items() if v is not None},
            fetched_at=fetched_at))
    return out
