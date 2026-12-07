"""數位發展部數位產業署（moda.gov.tw/ADI）：首頁、活動報報、電子公布欄裡的補助／徵案／徵選公告。
頁尾 CC0 → 可放摘要（≤600 字），extra.license = "CC0"。"""
import datetime as dt
import html
import re
import time

from ..common import BROWSER_UA, OFFLINE, http_get, is_ai_related, make_item, parse_tw_date, today, clean

NAME = "moda_adi"
SITE = "https://moda.gov.tw"
HOME = SITE + "/ADI/"
EVENTS_LIST = SITE + "/ADI/news/events/772"                 # 活動報報（手風琴式列表，第 1 頁 15 筆）
BULLETIN_LIST = SITE + "/ADI/news/bulletin-board/953"       # 電子公布欄（第 1 頁 15 筆）
PROVIDER = "數位發展部數位產業署"
MAX_REQUESTS = 40
MAX_AGE_DAYS = 120
DROPPED = []                   # 診斷用：每次 fetch() 重置

POSITIVE = re.compile(r"補助|徵案|徵件|徵選|受理|申請須知|申請事項|公告事項|公開徵求|獎勵|輔導")
NEGATIVE = re.compile(r"核定|名單|結果|說明會|研討|論壇|講堂|交流會|工作坊|嘉年華|報名參加|停止|修正|修訂|能量登錄|"
                      r"得獎|獲獎|頒獎|成果|花絮|回顧|徵才|招標|採購|歡迎踴躍")
CALL_WORDS = re.compile(r"受理|徵選|徵件|徵案|申請")     # 內文確認真的是在收件（「公告事項」這種弱標題靠它把關）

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
            raise RuntimeError(f"moda_adi 單次請求數超過上限 {MAX_REQUESTS}")
        if self.n and not OFFLINE:
            time.sleep(0.4)
        self.n += 1
        return http_get(url, headers={"User-Agent": BROWSER_UA})


def _text(frag):
    frag = re.sub(r"<(script|style).*?</\1>", "", frag, flags=re.S | re.I)
    frag = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</tr>|</h\d>", "\n", frag, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "", frag)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t　]+", " ", ln).strip() for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _first_end(win):
    cands = [m for m in (_RANGE_END.search(win), _BEFORE.search(win)) if m]
    if not cands:
        return None
    return parse_tw_date(min(cands, key=lambda x: x.start()).group(1))


def extract_deadline(text):
    for m in _LABEL.finditer(text or ""):
        d = _first_end(text[m.end(): m.end() + 160].split("。")[0])
        if d:
            return d
    return None


def _amount(text):
    m = _AMT_A.search(text) or _AMT_B.search(text)
    if not m:
        return None, None
    num, unit = m.group(1), m.group(2)
    try:
        n = float(num.replace(",", ""))
    except ValueError:
        return None, None
    twd = int(n * {"萬": 10_000, "億": 100_000_000}.get(unit, 1))
    return f"補助上限 {f'NT${num} {unit}' if unit else f'NT${twd:,}'}", twd


def _age_days(published, day):
    try:
        return (dt.date.fromisoformat(day) - dt.date.fromisoformat(published)).days
    except (TypeError, ValueError):
        return None


def _norm_title(t):
    t = re.sub(r"[\s「」『』【】（）()。，、：:]", "", t or "")
    return re.sub(r"^公告", "", t)


def _candidates(cli):
    """回傳 {path: title}，path 例如 'events/21748'、'bulletin-board/21168'。三個來源缺一個頁面解析不到就 raise。"""
    cands = {}
    home = cli.get(HOME)
    n_home = 0
    for m in re.finditer(r'<a [^>]*href="/ADI/news/events/(\d{4,})"[^>]*>(.*?)</a>', home, re.S):
        title = clean(m.group(2))
        if title:
            cands.setdefault(f"events/{m.group(1)}", html.unescape(title))
            n_home += 1
    if not n_home:
        raise RuntimeError("moda_adi 首頁找不到任何 /ADI/news/events/<id> 連結（頁面格式可能改了）")

    ev = cli.get(EVENTS_LIST)
    n_ev = 0
    for blk in re.split(r'<div class="accordion-item">', ev)[1:]:
        mid = re.search(r'id="qaH(\d+)"', blk)
        mt = re.search(r'accordion-button[^>]*>\s*<span>(.*?)</span>', blk, re.S)
        if mid and mt and clean(mt.group(1)):
            cands.setdefault(f"events/{mid.group(1)}", html.unescape(clean(mt.group(1))))
            n_ev += 1
    if not n_ev:
        raise RuntimeError("moda_adi 活動報報列表解析不到任何項目（頁面格式可能改了）")

    bb = cli.get(BULLETIN_LIST)
    n_bb = 0
    for blk in re.findall(r'<li class="list-group-item.*?</li>', bb, re.S):
        mh = re.search(r'href="/ADI/news/bulletin-board/(\d{4,})"', blk)
        mt = re.search(r'<b class="title5[^>]*>(.*?)</b>', blk, re.S)
        n_bb += 1 if mt else 0
        if mh and mt and clean(mt.group(1)):
            cands.setdefault(f"bulletin-board/{mh.group(1)}", html.unescape(clean(mt.group(1))))
    if not n_bb:
        raise RuntimeError("moda_adi 電子公布欄列表解析不到任何項目（頁面格式可能改了）")
    return cands


def _detail_item(path, title, cli, day, fetched_at):
    url = f"{SITE}/ADI/news/{path}"
    page = cli.get(url)
    m = re.search(r'<div class="article1 cpArticle">(.*?)(?=<div class="articleOther"|<div class="articleInfo")', page, re.S)
    if not m:
        raise RuntimeError(f"moda_adi 內頁找不到內文區塊（{path}，格式可能改了）")
    body = _text(m.group(1))
    mdate = re.search(r'<b>建立日期：</b><span>([^<]+)</span>', page)
    published = parse_tw_date(mdate.group(1)) if mdate else None
    if not CALL_WORDS.search(body):
        DROPPED.append(("內文不像在收件", title))
        return None
    deadline = extract_deadline(body)
    if deadline and deadline < day:
        DROPPED.append((f"已截止 {deadline}", title))
        return None
    if not deadline:
        age = _age_days(published, day)
        if age is not None and age > MAX_AGE_DAYS:
            DROPPED.append((f"無截止日且公告已 {age} 天", title))
            return None
    value, twd = _amount(body)
    el = re.search(r"申請資格[：:]\s*(.*?)(?=\n[一二三四五六七八九十]+、|\Z)", body, re.S)
    if el:
        eligibility = clean(el.group(1), 300)
    else:
        sm = re.search(r"[^。：\n]*(?:主要提案單位|提案單位|申請對象)[^。：\n]*", body)
        eligibility = clean(sm.group(0), 300) if sm else None
    desc = clean(body, 600)
    extra = {"kind": "grant", "ai_specific": is_ai_related(title, body), "license": "CC0",
             "published": published, "grant_twd": twd}
    return make_item(
        source=NAME, ref=path, category="grant", title=title, provider=PROVIDER, url=url,
        description=desc, value=value, claim_deadline=deadline, eligibility=eligibility,
        region=["taiwan"], tags=["moda-adi", "tw-gov"],
        extra={k: v for k, v in extra.items() if v is not None}, fetched_at=fetched_at)


def fetch(fetched_at):
    DROPPED.clear()
    cli, day = _Client(), today()
    cands = _candidates(cli)
    out, seen_titles = [], set()
    for path, title in cands.items():
        if NEGATIVE.search(title) or not POSITIVE.search(title):
            DROPPED.append(("標題不符可申請公告", title))
            continue
        key = _norm_title(title)
        if key in seen_titles:                      # 同一則公告同時貼在活動報報與電子公布欄
            DROPPED.append(("與已收公告同名", title))
            continue
        it = _detail_item(path, title, cli, day, fetched_at)
        if it:
            seen_titles.add(key)
            out.append(it)
    return out
