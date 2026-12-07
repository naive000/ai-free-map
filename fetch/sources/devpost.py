"""黑客松：Devpost 官方站內 JSON（devpost.com/api/hackathons，免 key）。只收 open／upcoming、非 invite-only。
抓不到、格式不對一律 raise RuntimeError，不回空 list 假裝成功。"""
import datetime as dt
import re

from ..common import get_json, make_item, clean, TITLE_BLACKLIST

NAME = "devpost"
URL = "https://devpost.com/api/hackathons?status[]=open&status[]=upcoming&page={page}"
MAX_PAGES = 30

# ---- 地區：地點字串 → schema 詞彙（global/china/india/us/canada/uk/europe/asia/taiwan/multi/other/unknown）----
_US_STATES = ("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
              "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC").replace(" ", "|")
_LOC_REGION = [
    ("india", re.compile(r"\bindia\b|\b(mumbai|delhi|bengaluru|bangalore|chennai|hyderabad|pune|kolkata|gurugram|noida)\b", re.I)),
    ("us", re.compile(r"(?i:\busa\b|\bunited states\b|\bu\.s\.a?\b)|,\s*(?:%s)\b" % _US_STATES)),
    ("canada", re.compile(r"\bcanada\b|\b(toronto|vancouver|montreal|ottawa|calgary|oakville)\b", re.I)),
    ("uk", re.compile(r"\b(uk|united kingdom|england|scotland|wales|london)\b", re.I)),
    ("taiwan", re.compile(r"taiwan|台灣|臺灣|\b(taipei|taichung|kaohsiung|hsinchu)\b", re.I)),
    ("china", re.compile(r"\bchina\b|中國|中国|\b(beijing|shanghai|shenzhen)\b", re.I)),
    # 亞洲（日韓星、東南亞、香港等；印度、台灣、中國各自獨立）
    ("asia", re.compile(r"\b(singapore|japan|tokyo|osaka|korea|seoul|hong kong|malaysia|kuala lumpur|thailand|bangkok|"
                        r"vietnam|hanoi|ho chi minh|indonesia|jakarta|bali|philippines|manila|pakistan|karachi|lahore|"
                        r"bangladesh|dhaka|sri lanka|colombo|nepal|kathmandu)\b", re.I)),
    # 歐洲（英國另有 uk 詞彙）
    ("europe", re.compile(r"\b(germany|berlin|munich|hamburg|france|paris|spain|madrid|barcelona|italy|milan|rome|"
                          r"netherlands|amsterdam|poland|warsaw|krakow|sweden|stockholm|switzerland|zurich|geneva|"
                          r"austria|vienna|belgium|brussels|ireland|dublin|portugal|lisbon|denmark|copenhagen|norway|oslo|"
                          r"finland|helsinki|czech(?:ia| republic)?|prague|hungary|budapest|romania|bucharest|greece|athens|"
                          r"ukraine|estonia|tallinn|lithuania|latvia|croatia|serbia|bulgaria|slovenia|slovakia|luxembourg)\b", re.I)),
    # 下面這些沒有專屬詞彙，統一歸 other；列出來只是明確表示「認得、但沒有專屬分類」
    ("other", re.compile(r"\b(australia|brazil|nigeria|kenya|uae|dubai|israel)\b", re.I)),
]
# 地點字串認不出來時，用獎金幣別當弱線索（只對實體活動用）
_CUR_REGION = {"CAD": "canada", "INR": "india", "GBP": "uk"}


def _loc_region(loc, currency=None):
    """地點文字 → 國家；認不出來回 other。"""
    for name, rx in _LOC_REGION:
        if rx.search(loc or ""):
            return name
    return _CUR_REGION.get(currency, "other")


def _skip_title(title):
    return bool(TITLE_BLACKLIST.search(title or ""))


# ---- 日期區間：Devpost 只給文字 ----
_MON = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_L = re.compile(r"^([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})(?:,\s*(\d{4}))?$")      # "Nov 10" / "Nov 10, 2026"
_R = re.compile(r"^(?:([A-Za-z]{3})[a-z]*\.?\s+)?(\d{1,2}),\s*(\d{4})$")      # "Dec 22, 2026" / "22, 2026"


def parse_period(s):
    """'Nov 10 - Dec 22, 2026' → ('2026-11-10', '2026-12-22')；單日 'Dec 09, 2026' → (同日, 同日)。
    解析不出來 → (None, None)；只有結束日可確定時 → (None, end)。不猜。"""
    s = re.sub(r"\s+", " ", (s or "").replace("–", "-").replace("—", "-")).strip()
    if not s:
        return None, None
    parts = [p.strip() for p in s.split(" - ")]
    try:
        if len(parts) == 1:
            m = _R.match(parts[0])
            if not (m and m.group(1)):
                return None, None
            d = dt.date(int(m.group(3)), _MON[m.group(1).lower()], int(m.group(2)))
            return d.isoformat(), d.isoformat()
        if len(parts) != 2:
            return None, None
        r = _R.match(parts[1])
        l = _L.match(parts[0])
        if not r or not l or l.group(1).lower() not in _MON:
            return None, None
        ey, ed = int(r.group(3)), int(r.group(2))
        em = _MON[r.group(1).lower()] if r.group(1) else _MON[l.group(1).lower()]
        if r.group(1) and r.group(1).lower() not in _MON:
            return None, None
        end = dt.date(ey, em, ed)
        sm = _MON[l.group(1).lower()]
        sy = int(l.group(3)) if l.group(3) else (ey - 1 if sm > em else ey)   # 沒寫年：跨年（開始月 > 結束月）才減一
        start = dt.date(sy, sm, int(l.group(2)))
        return (start.isoformat() if start <= end else None), end.isoformat()
    except (ValueError, KeyError):
        return None, None


# ---- 獎金：'$<span ...>120,000</span>'、'$CAD <span>1,050</span>'、'€…'、'₹ …' ----
_SYMBOL_CUR = {"$": "USD", "€": "EUR", "₹": "INR", "£": "GBP", "¥": "JPY"}
_PRIZE = re.compile(r"^\s*(\$\s*[A-Za-z]{2,3}|[$€₹£¥]|[A-Za-z]{3})\s*([\d,]+(?:\.\d+)?)\s*$")


def parse_prize(raw):
    """→ (currency, amount) 或 (None, None)。'$' 才是 USD；'$CAD' 等是其他幣別。金額 0 視為沒獎金。"""
    txt = re.sub(r"<[^>]+>", "", raw or "").strip()
    m = _PRIZE.match(txt)
    if not m:
        return None, None
    sym = re.sub(r"\s+", "", m.group(1))
    cur = _SYMBOL_CUR.get(sym) if sym in _SYMBOL_CUR else (sym[1:].upper() if sym.startswith("$") else sym.upper())
    try:
        amt = float(m.group(2).replace(",", ""))
    except ValueError:
        return None, None
    amt = int(amt) if amt == int(amt) else amt
    return (cur, amt) if amt > 0 else (None, None)


def _selftest():
    assert parse_period("Nov 10 - Dec 22, 2026") == ("2026-11-10", "2026-12-22")
    assert parse_period("Dec 15, 2026 - Jan 12, 2027") == ("2026-12-15", "2027-01-12")
    assert parse_period("Dec 01 - 15, 2026") == ("2026-12-01", "2026-12-15")
    assert parse_period("Dec 20 - Jan 03, 2027") == ("2026-12-20", "2027-01-03")      # 跨年且開始沒寫年
    assert parse_period("Dec 09, 2026") == ("2026-12-09", "2026-12-09")
    assert parse_period("Feb 29 - Mar 01, 2027") == (None, None)                      # 2027 無 2/29
    assert parse_period("Jan 01 - Mar 31, 2028") == ("2028-01-01", "2028-03-31")
    assert parse_period("") == (None, None) and parse_period(None) == (None, None)
    assert parse_period("TBD") == (None, None) and parse_period("Soon - Later, 2026") == (None, None)
    assert parse_prize("$<span data-currency-value>120,000</span>") == ("USD", 120000)
    assert parse_prize("$CAD <span data-currency-value>1,050</span>") == ("CAD", 1050)
    assert parse_prize("€<span data-currency-value>1,000</span>") == ("EUR", 1000)
    assert parse_prize("₹ <span data-currency-value>35,000</span>") == ("INR", 35000)
    assert parse_prize("$<span data-currency-value>0</span>") == (None, None)
    assert parse_prize("Other stuff") == (None, None) and parse_prize(None) == (None, None)
    assert _loc_region("San Francisco, California, USA") == "us" and _loc_region("Austin, TX, USA") == "us"
    assert _loc_region("Singapore") == "asia" and _loc_region("Tokyo, Japan") == "asia" and _loc_region("Hong Kong") == "asia"
    assert _loc_region("Berlin, Germany") == "europe" and _loc_region("Paris, France") == "europe" and _loc_region("London, UK") == "uk"
    assert _loc_region("Paris, TX, USA") == "us" and _loc_region("Beijing") == "china" and _loc_region("Dubai") == "other"
    assert _loc_region("Gurugram, Delhi NCR") == "india"
    assert _loc_region("Rice Hall") == "other" and _loc_region("Rice Hall", "CAD") == "canada"


_selftest()


def _page(n):
    d = get_json(URL.format(page=n))
    if not isinstance(d, dict) or not isinstance(d.get("hackathons"), list) or not isinstance(d.get("meta"), dict):
        raise RuntimeError(f"Devpost 回應格式不認得（第 {n} 頁）")
    return d


def _fmt_value(cur, amt):
    return f"獎金 ${amt:,}" if cur == "USD" else f"獎金 {cur} {amt:,}"


def fetch(fetched_at):
    raw, seen, total = [], set(), None
    for n in range(1, MAX_PAGES + 1):
        d = _page(n)
        rows = d["hackathons"]
        total = d["meta"].get("total_count", total)
        if not rows:
            break
        for h in rows:
            if not isinstance(h, dict) or h.get("id") is None:
                raise RuntimeError("Devpost 項目缺少 id，格式有變")
            if h["id"] not in seen:              # 翻頁期間資料位移可能重複
                seen.add(h["id"])
                raw.append(h)
        if isinstance(total, int) and len(seen) >= total:
            break
    if not raw:
        raise RuntimeError("Devpost 0 筆（被擋或 API 改版？）")
    if isinstance(total, int) and len(raw) < total * 0.5:
        raise RuntimeError(f"Devpost 只抓到 {len(raw)}/{total} 筆")

    out = []
    for h in raw:
        title = clean(h.get("title"))
        if h.get("invite_only") or _skip_title(title) or not title or not h.get("url"):
            continue
        cur, amt = parse_prize(h.get("prize_amount"))
        loc = clean((h.get("displayed_location") or {}).get("location")) or ""
        low = loc.lower()
        if not loc:
            mode, region = None, ["unknown"]
        elif low == "online":
            mode, region = "online", ["global"]
        else:
            mode = "hybrid" if re.search(r"\bonline\b", low) else "offline"
            region = [_loc_region(loc, cur)]
        period = clean(h.get("submission_period_dates"))
        start, end = parse_period(period)
        thumb = h.get("thumbnail_url") or ""
        if thumb.startswith("//"):
            thumb = "https:" + thumb
        extra = {"participants": h.get("registrations_count"), "period": period, "image": thumb or None,
                 "organizer": clean(h.get("organization_name"), 120),
                 "time_left": clean(h.get("time_left_to_submission")),
                 "winners_announced": True if h.get("winners_announced") else None,
                 "prize_currency": cur if cur and cur != "USD" else None}
        out.append(make_item(
            source=NAME, ref=str(h["id"]), category="hackathon",
            title=title, provider="Devpost", url=h["url"],
            value=_fmt_value(cur, amt) if cur else None,
            prize_usd=amt if cur == "USD" else None,
            claim_deadline=end, starts_at=start,
            mode=mode, location=loc, region=region,
            tags=[t["name"] for t in (h.get("themes") or []) if isinstance(t, dict) and t.get("name")] + ["devpost"],
            eligibility=h.get("eligibility_requirement_invite_only_description"),
            src_status=h.get("open_state"),
            extra={k: v for k, v in extra.items() if v},
            fetched_at=fetched_at,
        ))
    return out
