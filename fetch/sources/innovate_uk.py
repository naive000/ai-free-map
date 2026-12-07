"""英國 Innovate UK（Innovate UK Business Connect 的「目前開放」機會列表 + 各機會頁）。
列表頁（Search & Filter 的 `?_sfm_currently_open=1`，每頁 21 筆）有標題、開放日、截止日、簡介；
AI 相關的再開詳情頁拿 Award 金額、Who can apply 資格、截止時刻、IFS 申請連結（competition id）。
WordPress REST（wp-json/wp/v2/opportunities）的 content／acf 是空的、沒有日期，所以不用。
版權：iuk-business-connect.org.uk 找不到轉載條款 → license=unknown，description 縮短。
抓不到、格式不對一律 raise RuntimeError。每次最多 8 頁列表 + 15 個詳情頁。"""
import datetime as dt
import html
import os
import re
import time

from ..common import BROWSER_UA, OFFLINE, clean, http_get, is_ai_related, make_item, today

NAME = "innovate_uk"
LIST_URL = "https://iuk-business-connect.org.uk/opportunities/?_sfm_currently_open=1&sf_paged={page}"
MAX_LIST_PAGES = 8
MAX_DETAIL = 15
SLEEP = 0.4
_state = {"n": 0}


def _get(url):
    if not OFFLINE and _state["n"]:
        time.sleep(SLEEP)
    _state["n"] += 1
    return http_get(url, headers={"User-Agent": BROWSER_UA})


def _text(s):
    return clean(html.unescape(re.sub(r"<[^>]+>", " ", s or "")))


_CARD = re.compile(r'<a class="group[^>]*href="(https://iuk-business-connect\.org\.uk/opportunities/[^"]+)"[^>]*>(.*?)</a>', re.S)
_DMY = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")


def dmy(s):
    """'20/01/2027' → '2027-01-20'；不合法回 None。"""
    m = _DMY.search(s or "")
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def _cards(page_html):
    out = []
    for url, body in _CARD.findall(page_html):
        h3 = re.search(r"(?s)<h3[^>]*>(.*?)</h3>", body)
        title = _text(h3.group(1)) if h3 else None
        o = re.search(r"Opens:\s*(?:</b>)?\s*([\d/]+)", body)
        c = re.search(r"Closes:\s*(?:</b>)?\s*([\d/]+)", body)
        intro = re.search(r'(?s)line-clamp-5[^>]*>(.*?)</div>', body)
        if not title:
            continue
        out.append({"url": url, "title": title, "opens": dmy(o.group(1)) if o else None,
                    "closes": dmy(c.group(1)) if c else None, "intro": _text(intro.group(1)) if intro else None})
    return out


# ---- 金額 ----
_AMT = r"[£€]\s?([\d][\d,]*(?:\.\d+)?)\s*(k|m|bn|million|thousand|billion)?"
_MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "bn": 1e9, "billion": 1e9}


def _num(num, unit):
    return int(round(float(num.replace(",", "")) * _MULT.get((unit or "").lower(), 1)))


def _fmt(n, sym):
    if n >= 1_000_000 and n % 100_000 == 0:
        return sym + f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    return f"{sym}{n:,}"


def parse_amount(text):
    """英文金額描述 → (value 字串, 整數金額, 幣別 GBP/EUR)；抓不到回 (None, None, None)。不換算幣別。"""
    t = clean(text) or ""
    sym = "€" if "€" in t and "£" not in t else "£"
    cur = "EUR" if sym == "€" else "GBP"
    m = re.search(r"between\s+" + _AMT + r"\s+and\s+" + _AMT, t, re.I) or \
        re.search(_AMT + r"\s*(?:-|–|—|to)\s*" + _AMT, t, re.I)
    if m:
        lo, hi = _num(m.group(1), m.group(2)), _num(m.group(3), m.group(4))
        if lo > hi:
            lo, hi = hi, lo
        return (f"每案 {_fmt(lo, sym)}–{_fmt(hi, sym)}" if lo != hi else f"每案 {_fmt(hi, sym)}"), hi, cur
    m = re.search(r"up to\s+" + _AMT, t, re.I)
    if m:
        n = _num(m.group(1), m.group(2))
        before, after = t[max(0, m.start() - 60):m.start()].lower(), t[m.end():m.end() + 30].lower()
        if re.search(r"each|per (?:project|company|applicant)", after):
            return f"每案最高 {_fmt(n, sym)}", n, cur
        if re.search(r"total|pool|share of|invest|budget|pot\b|fund(?:ing)? of|funds?\b|grants?\b.*\bshare", before):
            return f"總預算 {_fmt(n, sym)}", n, cur
        return f"最高 {_fmt(n, sym)}", n, cur
    m = re.search(_AMT, t)
    if m:
        n = _num(m.group(1), m.group(2))
        before, after = t[max(0, m.start() - 40):m.start()].lower(), t[m.end():m.end() + 30].lower()
        if re.search(r"each|per (?:project|company|applicant)", after):
            return f"每案 {_fmt(n, sym)}", n, cur
        if "total" in before:
            return f"總預算 {_fmt(n, sym)}", n, cur
        return f"金額 {_fmt(n, sym)}", n, cur
    return None, None, None


# ---- 詳情頁 ----
def _section(page_html, label, end_labels):
    """純文字裡 label 後面、下一個 end_label 之前的片段。"""
    t = _text(re.sub(r"(?s)<(script|style|noscript)[^>]*>.*?</\1>", " ", page_html)) or ""
    t = re.sub(r"\s*WP_Term Object.*?\)\s*-->", " ", t)
    i = t.find(label)
    if i < 0:
        return None
    rest = t[i + len(label):]
    cut = min([rest.find(e) for e in end_labels if rest.find(e) >= 0] or [len(rest)])
    return clean(rest[:cut])


def parse_detail(page_html):
    out = {"closes_raw": None, "award": None, "org": None, "who": None, "ifs": None, "apply_url": None, "type": None}
    m = re.search(r"Closes:\s*(?:</[a-z]+>\s*)*([\d/]+)\s*(?:<[^>]+>\s*)*(\d{1,2}[:.]\d{2}\s*[ap]m)?", page_html, re.I)
    if m:
        out["closes_raw"] = clean(m.group(1) + (" " + m.group(2) if m.group(2) else ""))
    out["award"] = _section(page_html, "Award", ["Organisation", "Sector", "Find out more"])
    out["type"] = _section(page_html, "Opportunity Type", ["Location", "Award", "Organisation", "Sector"])
    out["org"] = _section(page_html, "Organisation", ["Sector", "Find out more"])
    a = re.search(r'(?s)<a[^>]*href="(https://apply-for-innovation-funding\.service\.gov\.uk/competition/(\d+)/[^"]*)"[^>]*>\s*Find out more and apply', page_html)
    if a:
        out["apply_url"], out["ifs"] = a.group(1), a.group(2)
    w = re.search(r"(?s)<h3[^>]*>\s*Who can apply\?\s*</h3>(.*?)(?=<h3|</ul>)", page_html)
    if w:
        out["who"] = _text(w.group(1))
    return out


_TIME = re.compile(r"(\d{1,2})[:.](\d{2})\s*([ap])m", re.I)


def closed_already(deadline, closes_raw, day, now=None):
    """截止日就是「今天」且 closes_raw 裡的英國當地時刻（'20/01/2027 11:00am'）已過 → True。
    只在 deadline == day 時才判斷；沒有時刻、時區資料缺、格式讀不懂都回 False（照舊收）。
    now＝Europe/London 的現在（測試可傳入）；AIINTEL_TODAY 假裝今天時，時刻從當天 00:00 算（不會誤丟）。"""
    if not deadline or deadline != day:
        return False
    m = _TIME.search(closes_raw or "")
    if not m or not (1 <= int(m.group(1)) <= 12 and int(m.group(2)) < 60):
        return False
    hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "p" else 0)
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/London")
        d = dt.date.fromisoformat(deadline)
        due = dt.datetime(d.year, d.month, d.day, hour, int(m.group(2)), tzinfo=tz)
        if now is None:
            now = dt.datetime.now(tz)
            if os.environ.get("AIINTEL_TODAY"):
                now = dt.datetime.combine(dt.date.fromisoformat(os.environ["AIINTEL_TODAY"]), dt.time(0), tzinfo=tz)
        return due <= now
    except Exception:  # noqa: BLE001   時區資料缺或日期怪 → 判斷不了
        return False


def _selftest():
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/London")
    except Exception:  # noqa: BLE001   沒有時區資料就略過自測（closed_already 本身會回 False）
        return
    now = dt.datetime(2026, 12, 8, 12, 30, tzinfo=tz)
    assert closed_already("2026-12-08", "08/12/2026 11:00am", "2026-12-08", now) is True
    assert closed_already("2026-12-08", "08/12/2026 12:30pm", "2026-12-08", now) is True
    assert closed_already("2026-12-08", "08/12/2026 11:59pm", "2026-12-08", now) is False
    assert closed_already("2026-12-08", "08/12/2026 12:00am", "2026-12-08", now) is True      # 午夜 = 0 點
    assert closed_already("2026-12-08", "08/12/2026", "2026-12-08", now) is False             # 沒時刻
    assert closed_already("2026-12-09", "09/12/2026 9:00am", "2026-12-08", now) is False      # 不是今天
    assert closed_already(None, None, "2026-12-08", now) is False


_selftest()


def _slug(url):
    return url.rstrip("/").rsplit("/", 1)[-1]


def fetch(fetched_at):
    day = today()
    cards, seen_urls = [], set()
    for page in range(1, MAX_LIST_PAGES + 1):
        got = _cards(_get(LIST_URL.format(page=page)))
        if not got:
            if page == 1:
                raise RuntimeError("Innovate UK Business Connect 列表第 1 頁 0 張卡片（被擋或改版？）")
            break
        for c in got:
            if c["url"] not in seen_urls:
                seen_urls.add(c["url"])
                cards.append(c)
    if len(cards) < 10:
        raise RuntimeError(f"Innovate UK Business Connect 只解析到 {len(cards)} 筆（改版？）")

    cand = [c for c in cards if is_ai_related(c["title"], c["intro"])
            and (not c["closes"] or c["closes"] >= day)]
    cand.sort(key=lambda c: (c["closes"] or "9999-12-31", c["url"]))
    cand = cand[:MAX_DETAIL]

    rows = []
    for c in cand:
        page = _get(c["url"])
        d = parse_detail(page)
        rows.append((c, d))
    if rows and not any(d["closes_raw"] or d["award"] for _, d in rows):
        raise RuntimeError("Innovate UK 詳情頁全部解析不到截止日與金額（格式有變？）")
    ifs_count = {}
    for c, d in rows:
        if d["ifs"]:
            ifs_count[d["ifs"]] = ifs_count.get(d["ifs"], 0) + 1

    out = []
    for c, d in rows:
        # 詳情頁的截止日（含時刻）為準；列表頁的日期當備援
        deadline = dmy(d["closes_raw"]) or c["closes"]
        if deadline and deadline < day:
            continue
        if closed_already(deadline, d["closes_raw"], day):      # 今天截止、英國當地時刻已過
            continue
        value, amount, cur = parse_amount(d["award"])
        if not value:
            value, amount, cur = parse_amount(c["intro"])
        if not deadline and not (d["award"] and "£" in d["award"]):
            continue                                   # 沒截止日又沒金額 = 文章／資源，不是申請機會
        org = d["org"] if d["org"] and len(d["org"]) <= 80 else None
        provider = "Innovate UK" if not org or re.search(r"innovate uk", org, re.I) else org
        ref = d["ifs"] if d["ifs"] and ifs_count[d["ifs"]] == 1 else "bc-" + _slug(c["url"])
        europe = bool(org and re.search(r"horizon europe|\beit\b|european", org, re.I)) or cur == "EUR"
        extra = {"kind": "grant", "license": "unknown", "region_raw": "europe" if europe else "uk", "ai_specific": bool(is_ai_related(c["title"])),
                 "deadline_local": d["closes_raw"], "amount": amount, "currency": cur if amount else None,
                 "funder": org, "opportunity_type": clean(d["type"], 120), "platform": "Innovate UK Business Connect", "ifs_competition_id": d["ifs"],
                 "apply_url": d["apply_url"], "award_text": clean(d["award"], 300)}
        out.append(make_item(
            source=NAME, ref=ref, category="grant", title=c["title"], provider=provider, url=c["url"],
            value=value, description=clean(c["intro"], 200), claim_deadline=deadline,
            starts_at=c["opens"], region=["other"] if europe else ["uk"], tags=["uk-grant", "innovate-uk"],
            eligibility=clean(re.sub(r"\s*You must:?\s*$", "", d["who"] or ""), 300), src_status="open",
            extra={k: v for k, v in extra.items() if v is not None}, fetched_at=fetched_at))
    out.sort(key=lambda i: (i["claim_deadline"] or "9999-12-31", i["sources"][0]["ref"]))
    return out
