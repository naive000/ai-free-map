"""NLnet Foundation：開源／開放網路技術補助（單筆 €5,000–€50,000）。AI 不是必要條件 → 目前開放的徵件全收，extra.ai_specific=False。
徵件來源：/propose/（通用 open call 與下一個截止日）、/funding/（側欄「Currently open for proposals」列出目前開放的基金）、
各開放基金頁與其 eligibility 頁（Restack、CodeSupply…）。每兩個月（單數月 3 日）一個截止日，back-to-back 常態開放。
版權：nlnet.nl 找不到轉載條款 → license=unknown，description 縮短。抓不到、格式不對一律 raise RuntimeError。"""
import datetime as dt
import html
import re
import time

from ..common import BROWSER_UA, OFFLINE, clean, http_get, make_item

NAME = "nlnet"
BASE = "https://nlnet.nl"
SLEEP = 0.4
_state = {"n": 0}
_MON = {m: i for i, m in enumerate("january february march april may june july august september october november december".split(), 1)}


def _get(path):
    if not OFFLINE and _state["n"]:
        time.sleep(SLEEP)
    _state["n"] += 1
    return http_get(BASE + path, headers={"User-Agent": BROWSER_UA})


def _body(page):
    """去掉 script／style／選單，回傳單行純文字。"""
    t = re.sub(r"(?s)<(script|style|noscript)[^>]*>.*?</\1>", " ", page)
    t = re.sub(r"(?s)<!--.*?-->", " ", t)
    return clean(html.unescape(re.sub(r"<[^>]+>", " ", t))) or ""


_DATE = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})\s*(?:st|nd|rd|th)?,?\s+(\d{4})"
                   r"(?:\s+(\d{1,2}:\d{2})\s*(CET|CEST))?", re.I)


def parse_date(text):
    """'January 3 rd 2027 12:00 CET (noon)' → ('2027-01-03', 'January 3rd 2027 12:00 CET')；找不到回 (None, None)。
    日期照官方寫的當地（荷蘭）日期，不做時區轉換。"""
    m = _DATE.search(text or "")
    if not m:
        return None, None
    try:
        d = dt.date(int(m.group(3)), _MON[m.group(1).lower()], int(m.group(2)))
    except ValueError:
        return None, None
    raw = re.sub(r"\s+(st|nd|rd|th)\b", r"\1", clean(m.group(0)))
    return d.isoformat(), raw


def _tidy(s):
    """去掉標籤剝除後留下的標點前空白；開頭的小節標題（'Eligibility '）不要。"""
    s = re.sub(r"\s+([.,;:)!?])", r"\1", s or "")
    return clean(re.sub(r"^(?:Eligibility|Definition of persons[^.]*?)\s+(?=[A-Z])", "", s))


def _deadline_of(text):
    """頁面文字裡『deadline … <日期>』後面的日期；同一頁有多處時優先取有時刻的那個。"""
    found = [parse_date(m.group(1)) for m in re.finditer(
        r"(?:next deadline:?|with a deadline of|deadline of|deadline is)\s+(.{0,60})", text, re.I)]
    found = [f for f in found if f[0]]
    return next((f for f in found if re.search(r"\d:\d{2}", f[1])), found[0] if found else (None, None))


def parse_range(text):
    """'between 5.000 and 50.000 €'、'Between € 5 000 and € 50 000' → (5000, 50000)；沒有回 None。"""
    m = re.search(r"between\s+(?:€\s*)?(\d[\d.\s  ,]*\d)\s*(?:€|euros?)?\s+and\s+(?:€\s*)?(\d[\d.\s  ,]*\d)", text, re.I)
    if not m:
        return None
    lo, hi = (int(re.sub(r"\D", "", g)) for g in m.groups())
    return (lo, hi) if 0 < lo <= hi else None


def _sentence(text, pattern):
    for s in re.split(r"(?<=[.!?])\s+", text):
        if re.search(pattern, s, re.I):
            return s
    return None


def _open_funds(funding_page):
    """側欄『Currently open for proposals:』底下的基金連結 → [(slug, 名稱)]。"""
    i = funding_page.find("Currently open for proposals")
    if i < 0:
        return []
    seg = funding_page[i:i + 800]
    seg = seg[:seg.find("</ul>")] if "</ul>" in seg else seg
    return [(m.group(1), clean(m.group(2))) for m in re.finditer(r'<a href="/([a-z0-9_-]+)/?">([^<]+)</a>', seg)]


def fetch(fetched_at):
    propose = _get("/propose/")
    ptext = _body(propose)
    p_deadline, p_raw = _deadline_of(ptext)
    if not p_deadline:
        raise RuntimeError("NLnet /propose/ 解析不到 Next deadline（頁面改版？）")
    rng = parse_range(ptext) or (5000, 50000)

    funding = _get("/funding/")
    ftext = _body(funding)
    funds = _open_funds(funding)
    if "In principle anyone can apply" not in ftext:
        raise RuntimeError("NLnet /funding/ 找不到資格說明段落（頁面改版？）")
    elig_general = _sentence(ftext, r"In principle anyone can apply")
    european = _sentence(ptext, r"EU-supported funds require a strong European dimension")
    amount_value = f"每案 €{rng[0]:,}–€{rng[1]:,}"

    def common_extra(deadline_raw, **kw):
        e = {"kind": "grant", "license": "unknown", "region_raw": "europe", "ai_specific": False, "currency": "EUR",
             "amount": rng[1], "amount_min": rng[0], "deadline_local": deadline_raw,
             "note": "Open source / open internet technology grants; proposals must be made by humans, not AI (NLnet generative AI policy)."}
        e.update(kw)
        return {k: v for k, v in e.items() if v is not None}

    out = [make_item(
        source=NAME, ref="open-call", category="grant", title="NLnet open call: grants for open source and open internet technology",
        provider="NLnet Foundation", url=BASE + "/propose/", value=amount_value,
        description=clean("Back-to-back open call for first grants to technical development of free/libre open source software, hardware, standards and content. "
                          "Deadline on the 3rd of every odd month.", 200),
        claim_deadline=p_deadline, region=["other"], tags=["nlnet", "open-source", "eu-ngi"],
        eligibility=clean(_tidy(" ".join(x for x in (elig_general, european) if x)), 300), src_status="open",
        extra=common_extra(p_raw, fund="open call"), fetched_at=fetched_at)]

    for slug, name in funds:
        main = _get(f"/{slug}/")
        mt = _body(main)
        elig_page = _get(f"/{slug}/eligibility/")
        et = _body(elig_page)
        deadline, raw = _deadline_of(mt)
        if not deadline:
            deadline, raw = p_deadline, p_raw
        opened = None
        m = re.search(r"opened up on\s+(.{0,40})", mt, re.I)
        if m:
            opened = parse_date(m.group(1))[0]
        r = parse_range(mt) or rng
        tagline = None
        mm = re.search(r"(?s)<h2[^>]*>\s*([^<]{8,120}?)\s*</h2>", main)
        if mm:
            tagline = clean(html.unescape(mm.group(1)))
        goal = _sentence(mt, r"^The goal of this fund") or (re.search(r"Part of the budget of .*?\.(?=\s|$)", mt) or [None])[0]
        elig = None
        m = re.search(r"Definition of persons or categories of persons which may receive financial support\s+(.*?)(?:\s+Young people|\s+Search\b|$)", et)
        if m:
            elig = clean(_tidy(m.group(1)), 300)
        ai_note = _sentence(ftext, rf"{re.escape(name)}.*AI-related projects") or _sentence(ftext, r"AI-related projects are not in scope")
        out.append(make_item(
            source=NAME, ref=slug, category="grant", title=f"NLnet {name} fund" + (f": {tagline}" if tagline else ""),
            provider="NLnet Foundation", url=f"{BASE}/{slug}/", value=f"每案 €{r[0]:,}–€{r[1]:,}",
            description=clean(" ".join(x for x in (goal,) if x) or tagline, 200), claim_deadline=deadline, starts_at=opened,
            region=["other"], tags=["nlnet", "open-source", "eu-ngi", slug], eligibility=elig, src_status="open",
            extra=common_extra(raw, fund=name, amount=r[1], amount_min=r[0],
                               ai_note=clean(ai_note, 200) if slug == "restack" else None),
            fetched_at=fetched_at))
    return out
