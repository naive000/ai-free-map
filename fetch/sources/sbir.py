"""SBIR 小型企業創新研發計畫（經濟部中小及新創企業署）：最新消息前 3 頁的受理／申請須知類公告＋一筆常態受理的計畫本身。
授權條款未見 → description 只放自己擷取的一兩句（≤200 字），extra.license = "unknown"。"""
import datetime as dt
import html
import re
import time

from ..common import BROWSER_UA, OFFLINE, http_get, is_ai_related, make_item, parse_tw_date, today, clean

NAME = "sbir"
BASE = "https://sbir.sme.gov.tw"
LIST_URL = BASE + "/news/main?page={page}"
PROGRAM_URL = BASE + "/sbir/info"
PROVIDER = "經濟部中小及新創企業署"
LIST_PAGES = 3                 # 共 49 頁，只抓前 3 頁（每頁 10 筆）
MAX_REQUESTS = 40
MAX_AGE_DAYS = 120             # 解析不出截止日時，公告超過這麼久就不收
DROPPED = []                   # 診斷用：每次 fetch() 重置，記錄被丟掉的公告與原因（probe 腳本會印）

# 標題要有「可申請」字樣，且不能是名單／說明會／修訂這類
POSITIVE = re.compile(r"申請須知|受理|徵案|徵件|申請公告|開放申請")
NEGATIVE = re.compile(r"核定|名單|通過補助|說明會|工作坊|研討|座談|停機|停止|修訂|修正|得獎|獲獎|成果|花絮|回顧|徵才|招標|採購")

ROW = re.compile(
    r'<td data-title="發佈日期">(.*?)</td>\s*<td data-title="計畫類型">(.*?)</td>\s*'
    r'<td data-title="主旨"[^>]*><a href="([^"]+)"[^>]*>(.*?)</a>', re.S)

_DATE = r"\d{2,4}\s*[年/.\-]\s*\d{1,2}\s*[月/.\-]\s*\d{1,2}\s*日?"
_LABEL = re.compile(r"(?:受理申請|受理|申請|徵案|徵選|徵件|收件|報名|計畫申請)(?:期間|時間|期限|日期)|截止(?:日期|日|時間)")
_RANGE_END = re.compile(rf"(?:至|~|～|－|—|到)\s*({_DATE})")
_BEFORE = re.compile(rf"({_DATE})[^。，,;；\n]{{0,16}}?(?:前|止|截止)")
_AMT_A = re.compile(r"上限(?:為|:|：)?\s*(?:新(?:臺|台)幣)?\s*([\d,\.]+)\s*(萬|億)?\s*元")
_AMT_B = re.compile(r"新(?:臺|台)幣\s*([\d,\.]+)\s*(萬|億)?\s*元?\s*(?:為上限|以內|為限|以下)")


class _Client:
    def __init__(self):
        self.n = 0

    def get(self, url):
        if self.n >= MAX_REQUESTS:
            raise RuntimeError(f"SBIR 單次請求數超過上限 {MAX_REQUESTS}")
        if self.n and not OFFLINE:
            time.sleep(0.4)
        self.n += 1
        return http_get(url, headers={"User-Agent": BROWSER_UA})


def _text(frag):
    """HTML 片段 → 純文字，保留換行。"""
    frag = re.sub(r"<(script|style).*?</\1>", "", frag, flags=re.S | re.I)
    frag = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</tr>|</h\d>", "\n", frag, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "", frag)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t　]+", " ", ln).strip() for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _first_end(win):
    cands = [m for m in (_RANGE_END.search(win), _BEFORE.search(win)) if m]
    if not cands:
        return None
    m = min(cands, key=lambda x: x.start())
    return parse_tw_date(m.group(1))


def extract_deadline(text):
    """受理期間之類標籤後面第一段日期區間的結束日；找不到回 None（不猜）。"""
    for m in _LABEL.finditer(text or ""):
        d = _first_end(text[m.end(): m.end() + 160].split("。")[0])
        if d:
            return d
    return None


def _amount(text):
    """「補助上限新臺幣 900 萬元」→ (顯示字串, 整數)；找不到 (None, None)。"""
    m = _AMT_A.search(text) or _AMT_B.search(text)
    if not m:
        return None, None
    num, unit = m.group(1), m.group(2)
    try:
        n = float(num.replace(",", ""))
    except ValueError:
        return None, None
    twd = int(n * {"萬": 10_000, "億": 100_000_000}.get(unit, 1))
    shown = f"NT${num} {unit}" if unit else f"NT${twd:,}"
    return f"補助上限 {shown}", twd


def _age_days(published, day):
    try:
        return (dt.date.fromisoformat(day) - dt.date.fromisoformat(published)).days
    except (TypeError, ValueError):
        return None


def _parse_list(page_html, page):
    rows = []
    for m in ROW.finditer(page_html):
        date, typ, href, title = (clean(html.unescape(x)) for x in m.groups())
        rid = re.search(r"[?&]id=(\d+)", href or "")
        if rid and title:
            rows.append({"published": parse_tw_date(date), "type": typ, "id": rid.group(1), "title": title})
    if not rows:
        raise RuntimeError(f"SBIR 最新消息第 {page} 頁解析不到任何列（頁面格式可能改了）")
    return rows


def _news_item(row, cli, day, fetched_at):
    d_html = cli.get(f"{BASE}/news/main_content?id={row['id']}")
    m = re.search(r'<div class="content_edit">(.*?)</div>\s*<ul class="page">', d_html, re.S) \
        or re.search(r'<div class="content_edit">(.*?)</div>', d_html, re.S)
    if not m:
        raise RuntimeError(f"SBIR 公告內頁找不到內文區塊（id={row['id']}，格式可能改了）")
    body = _text(m.group(1))
    deadline = extract_deadline(body)
    if deadline and deadline < day:
        DROPPED.append((f"已截止 {deadline}", row["title"]))
        return None
    if not deadline:
        age = _age_days(row["published"], day)
        if age is not None and age > MAX_AGE_DAYS:
            DROPPED.append((f"無截止日且公告已 {age} 天", row["title"]))
            return None
    value, twd = _amount(body)
    el = re.search(r"申請資格[：:]\s*(.*?)(?=\n[一二三四五六七八九十]+、|\Z)", body, re.S)
    eligibility = clean(el.group(1), 220) if el else None
    first = re.split(r"。", re.sub(r"\s+", " ", body))[0]
    desc = clean(first + "。" if first else None, 200)
    extra = {"kind": "grant", "ai_specific": is_ai_related(row["title"], body), "license": "unknown",
             "published": row["published"], "grant_twd": twd}
    return make_item(
        source=NAME, ref=f"news/{row['id']}", category="grant", title=row["title"], provider=PROVIDER,
        url=f"{BASE}/news/main_content?id={row['id']}", description=desc, value=value,
        claim_deadline=deadline, eligibility=eligibility, region=["taiwan"], tags=["sbir", "tw-gov", "startup"],
        extra={k: v for k, v in extra.items() if v is not None}, fetched_at=fetched_at)


def _program_item(cli, fetched_at):
    """常態受理的 SBIR 本身。金額與資格從 /sbir/info 實際文字確認；確認不了的欄位留 None。"""
    page = cli.get(PROGRAM_URL)
    m = re.search(r'<main class="page_content">(.*?)</main>', page, re.S)
    if not m:
        raise RuntimeError("SBIR 計畫簡介頁找不到主內容區塊（格式可能改了）")
    flat = re.sub(r"\s+", " ", _text(m.group(1)))
    if "SBIR" not in flat or "申請" not in flat:
        raise RuntimeError("SBIR 計畫簡介頁內容不像計畫簡介（格式可能改了）")
    value = twd = eligibility = None
    ph = re.search(r"申請階段 Phase 1 Phase 2.*?補助上限 每案 ?([\d,]+) ?萬元", flat)
    if ph:
        twd = int(ph.group(1).replace(",", "")) * 10_000
        value = f"Phase 1 每案最高 NT${ph.group(1)} 萬"
    if re.search(r"1 ?億元以下", flat) and re.search(r"未滿 ?200 ?人", flat) and re.search(r"公司、有限合夥或商業登記", flat):
        eligibility = "依法登記之中小企業（公司、有限合夥或商業登記；實收資本額 1 億元以下，或經常僱用員工未滿 200 人）"
    extra = {"kind": "grant", "ai_specific": False, "license": "unknown", "rolling": True, "grant_twd": twd}
    return make_item(
        source=NAME, ref="program", category="grant", title="SBIR 小型企業創新研發計畫（常態受理）",
        provider=PROVIDER, url=PROGRAM_URL,
        description="補助中小企業創新研發的常態計畫，分先期研究 Phase 1、研發 Phase 2、加值 Phase 2+，可個別或聯盟申請；無固定截止日。",
        value=value, claim_deadline=None, eligibility=eligibility, region=["taiwan"],
        tags=["sbir", "tw-gov", "startup"], extra={k: v for k, v in extra.items() if v is not None},
        fetched_at=fetched_at)


def fetch(fetched_at):
    DROPPED.clear()
    cli, day = _Client(), today()
    rows, seen = [], set()
    for p in range(1, LIST_PAGES + 1):
        for r in _parse_list(cli.get(LIST_URL.format(page=p)), p):
            if r["id"] not in seen:
                seen.add(r["id"])
                rows.append(r)
    out = []
    for r in rows:
        t = r["title"]
        if NEGATIVE.search(t) or not POSITIVE.search(t):
            DROPPED.append(("標題不符可申請公告", t))
            continue
        it = _news_item(r, cli, day, fetched_at)
        if it:
            out.append(it)
    out.append(_program_item(cli, fetched_at))
    return out
