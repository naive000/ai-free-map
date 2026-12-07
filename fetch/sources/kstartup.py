"""韓國 K-Startup（창업지원포털，韓國中小風險企業部／創業振興院）事業公告「모집중」：
列表 bizpbanc-ongoing.do（伺服器端渲染 HTML，免登入）以關鍵字搜尋（schStr）找 AI 相關公告，再開每則公告頁讀
접수기간／신청대상／지원내용。claim_deadline＝접수기간 結束日（韓國當地日期）；沒寫結束日（常時受理）→ None。
行事／網絡活動（행사ㆍ네트워크）、創業教育（창업교육）、諮詢教育（멘토링ㆍ컨설팅ㆍ교육）不是補助或資源，不收。
抓不到、格式不對 raise RuntimeError；正常但 0 筆回 []。
請求額度（MAX_REQUESTS）用完時不 raise：停止讀詳情頁，剩下的候選（依截止日、公告號的穩定順序）沿用上一份快照同 ref 的項目，
沒有就只用列表資訊建立（標題要含 AI 字樣才收）；這件事記進模組層級 ERRORS，fetch.py 會標 partial 並讓 status.json 升為 warn。"""
import html
import re
import time
import urllib.parse

from ..common import BROWSER_UA, OFFLINE, clean, http_get, item_ref, make_item, previous_items, today

NAME = "kstartup"
BASE = "https://www.k-startup.go.kr"
LIST_URL = BASE + "/web/contents/bizpbanc-ongoing.do?schStr={q}&pbancEndYn=N&page={page}"
VIEW_URL = BASE + "/web/contents/bizpbanc-ongoing.do?schM=view&pbancSn={sn}"
PROVIDER = "K-Startup（韓國中小風險企業部）"
KEYWORDS = ["AI", "인공지능", "생성형", "딥러닝", "머신러닝", "GPU"]
MAX_ITEMS = 40
MAX_REQUESTS = 25
PAGE_SIZE = 15
SKIP_TITLE = re.compile(r"세미나|특강|설명회|교육|데모데이|참관|포럼|컨퍼런스|네트워킹|간담회|워크숍|워크샵|밋업|콘서트")
SKIP_FIELDS = ("행사ㆍ네트워크", "창업교육", "멘토링ㆍ컨설팅ㆍ교육")
ERRORS = []                # 每次 fetch() 重置：部分失敗的訊息（「項目：原因」）
LICENSE = "unknown"        # 版權頁（/web/contents/webCOPYRIGHT.do）研究時未見明確的轉載／再利用條文

# 韓文／英文 AI 關鍵字（common.is_ai_related 只認中英文）
AI_KO = re.compile(
    r"(?<![A-Za-z])(AI|A\.I\.|LLM|GPT|ML|GPU)(?![A-Za-z])|인공지능|생성형|생성\s?AI|머신러닝|딥러닝|기계학습|초거대|거대언어모델|"
    r"피지컬\s?AI|artificial intelligence|machine learning|generative|deep learning", re.I)

_BLOCK = re.compile(r'<li class="notice">(.*?)</li>', re.S)
_KEYS = ["지원분야", "대상연령", "기관구분", "담당부서", "지역", "접수기간", "주관기관명", "대상", "창업업력", "연락처"]
_SECTIONS = ["신청방법", "신청대상", "제출서류", "선정절차 및 평가방법", "지원내용", "문의처"]
_KRW = re.compile(r"(?:(\d[\d,]*(?:\.\d+)?)\s*조)?\s*(?:(\d[\d,]*(?:\.\d+)?)\s*억)?\s*(?:(\d[\d,]*(?:\.\d+)?)\s*(천만|백만|만)?)?\s*원")
_LIMIT = re.compile(r"(최대|한도|up to|이내|상한)", re.I)


class _Client:
    def __init__(self):
        self.n = 0

    def left(self):
        return MAX_REQUESTS - self.n

    def get(self, url):
        if self.n >= MAX_REQUESTS:
            raise RuntimeError(f"K-Startup 單次請求數超過上限 {MAX_REQUESTS}")
        if self.n and not OFFLINE:
            time.sleep(0.4)
        self.n += 1
        return http_get(url, headers={"User-Agent": BROWSER_UA})


def parse_list(page_html):
    """列表頁 → [{sn, title, fields, deadline, start}]。沒有公告時頁面仍有列表容器（空）；完全不像列表頁就 raise。"""
    if "bizpbanc-ongoing" not in page_html or 'name="schStr"' not in page_html:
        raise RuntimeError("K-Startup 列表頁格式不對（沒有預期的結構）")
    rows = []
    for b in _BLOCK.findall(page_html):
        m = re.search(r"go_view\((\d+)\)", b)
        t = re.search(r'<p class="tit">(.*?)</p>', b, re.S)
        if not m or not t:
            continue
        dl = re.search(r"마감일자\s*(\d{4}-\d{2}-\d{2})", b)
        st = re.search(r"시작일자\s*(\d{4}-\d{2}-\d{2})", b)
        flags = [clean(html.unescape(x)) for x in re.findall(r'<span class="flag[^"]*">\s*(.*?)\s*</span>', b, re.S)]
        rows.append({"sn": m.group(1), "title": clean(html.unescape(t.group(1))), "flags": flags,
                     "deadline": dl.group(1) if dl else None, "start": st.group(1) if st else None})
    return rows


def _lines(h):
    h = re.sub(r"<(script|style).*?</\1>", "", h, flags=re.S | re.I)
    h = re.sub(r"<(br|/p|/tr|/li|/h\d|/dt|/dd|/div|/span|/th|/td)[^>]*>", "\n", h, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "", h)).replace("\xa0", " ")
    ls = [re.sub(r"[ \t　]+", " ", ln).strip() for ln in t.splitlines()]
    return [ln for ln in ls if ln]


def _kv(lines):
    """公告頁上半部的『지원분야 / 값』鍵值（鍵獨立一行，值在後面幾行）。"""
    out, cur = {}, None
    start = next((i for i, ln in enumerate(lines) if ln == "지원분야"), None)
    if start is None:
        return out
    for ln in lines[start:]:
        if ln in _KEYS and ln not in out:
            cur = ln
            out[cur] = []
        elif cur == "연락처" and ln not in _KEYS:
            break
        elif cur:
            out[cur].append(ln)
    return {k: " ".join(v) for k, v in out.items()}


def _section(lines, name):
    """『신청대상』『지원내용』這類獨立標題行底下，到下一個標題前的內容。"""
    for i, ln in enumerate(lines):
        if ln == name:
            out = []
            for nxt in lines[i + 1:]:
                if nxt in _SECTIONS or nxt.startswith("K-Startup에 공고되는"):
                    break
                if nxt.startswith("신청 시 요청하는 정보"):
                    continue                                 # 固定的個資提醒句，不是資格
                out.append(nxt)
            return out
    return []


def _intro(lines, title):
    """『연락처』欄之後、『신청방법 및 대상』之前的簡介段（略過重複的標題、公告號、日期、結尾的機關名）。"""
    try:
        i = lines.index("연락처")
    except ValueError:
        return None
    out = []
    for nxt in lines[i + 2:]:
        if nxt == "신청방법 및 대상":
            break
        out.append(nxt)
    t = re.sub(r"\s+", "", title or "")
    out = [x for x in out if not re.match(r"^사업공고 제\d+호", x) and not re.match(r"^\d{4}년 \d{1,2}월 \d{1,2}일$", x)
           and re.sub(r"\s+", "", x) != t]
    while out and len(out[-1]) < 30 and not re.search(r"[.다요]$", out[-1]):
        out.pop()                                           # 結尾的機關名
    return " ".join(out) or None


def parse_krw(m):
    """'최대 1억원' 的比對結果 → 整數韓元。"""
    jo, eok, num, unit = m.groups()
    if not (jo or eok or num):
        return None
    f = lambda s: float(s.replace(",", ""))
    mult = {"천만": 10**7, "백만": 10**6, "만": 10**4, None: 1}[unit]
    return int(round(f(jo or "0") * 10**12 + f(eok or "0") * 10**8 + f(num or "0") * mult))


def _amount(texts):
    """支援內容裡含『최대／한도／이내』的句子 → (原文片段, 整數韓元)；找不到 (None, None)。"""
    for t in texts:
        for sent in re.split(r"(?<=[.)])\s+|\n|[;·ㆍ]|\s-\s", t):
            for m in _KRW.finditer(sent):
                n = parse_krw(m)
                if n and n >= 10000 and _LIMIT.search(sent[max(0, m.start() - 12): m.end() + 4]):
                    raw = clean(m.group(0).strip())
                    lead = "최대 " if re.search(r"최대|up to", sent[max(0, m.start() - 12):m.start()], re.I) else ""
                    return f"{lead}{raw}".strip(), n
    return None, None


def parse_detail(h, title=None):
    lines = _lines(h)
    kv = _kv(lines)
    period = kv.get("접수기간") or ""
    dates = re.findall(r"\d{4}-\d{2}-\d{2}", period)
    target = " ".join(_section(lines, "신청대상"))
    support = _section(lines, "지원내용")
    value, amount = _amount(support)
    elig_parts = []
    if target:
        elig_parts.append("신청대상: " + target)
    if kv.get("대상"):
        elig_parts.append("대상: " + kv["대상"])
    if kv.get("창업업력") and kv["창업업력"] != "전체":
        elig_parts.append("창업업력: " + kv["창업업력"])
    if kv.get("지역") and kv["지역"] != "전국":
        elig_parts.append("지역: " + kv["지역"])
    return {"field": kv.get("지원분야"), "agency": kv.get("주관기관명"), "region": kv.get("지역"), "period": period,
            "start": dates[0] if dates else None, "end": dates[1] if len(dates) > 1 else None,
            "eligibility": clean("; ".join(elig_parts), 300), "value": value, "amount": amount,
            "intro": clean(_intro(lines, title), 300), "support": clean(" ".join(support), 300), "has_body": bool(kv)}


NO_DETAIL = {"field": None, "agency": None, "region": None, "period": "", "start": None, "end": None,
             "eligibility": None, "value": None, "amount": None, "intro": None, "support": None}


def _item(r, d, fetched_at, deadline):
    """列表列 r＋詳情 d（沒讀詳情就傳 NO_DETAIL）→ item。"""
    return make_item(
        source=NAME, ref=r["sn"], category="grant", title=r["title"], provider=PROVIDER,
        url=VIEW_URL.format(sn=r["sn"]), fetched_at=fetched_at, value=d["value"],
        description=d["intro"] or d["support"] or r["title"], claim_deadline=deadline,
        starts_at=d["start"] or r["start"], region=["other"], eligibility=d["eligibility"],
        tags=["k-startup", "korea", "grant"], src_status="모집중",
        extra={k: v for k, v in {
            "kind": "grant", "region_raw": "korea", "lang": "ko", "license": LICENSE,
            "support_field": d["field"], "agency": d["agency"], "area": d["region"],
            "amount": d["amount"], "currency": "KRW" if d["amount"] else None,
            "deadline_local": d["period"] or None, "open_ended": None if deadline else True,
            "list_only": True if d is NO_DETAIL else None,
        }.items() if v})


def fetch(fetched_at):
    ERRORS.clear()
    cli = _Client()
    day = today()
    found = {}
    for kw in KEYWORDS:
        for page in (1, 2):
            rows = parse_list(cli.get(LIST_URL.format(q=urllib.parse.quote(kw), page=page)))
            for r in rows:
                found.setdefault(r["sn"], r)
            if len(rows) < PAGE_SIZE:
                break
    cands = []
    for r in found.values():
        if r["deadline"] and r["deadline"] < day:
            continue
        if any(f in SKIP_FIELDS for f in r["flags"]) or SKIP_TITLE.search(r["title"] or ""):
            continue                                        # 行事、教育、說明會類
        cands.append(r)
    cands.sort(key=lambda r: (r["deadline"] or "9999-99-99", r["sn"]))
    out, cut = [], []
    for r in cands:
        if cli.left() <= 0:                                 # 額度用完：不 raise，剩下的不讀詳情
            cut.append(r)
            continue
        d = parse_detail(cli.get(VIEW_URL.format(sn=r["sn"])), r["title"])
        if not d["has_body"]:
            raise RuntimeError(f"K-Startup 公告 {r['sn']}：頁面解析不到內容（版面可能改了）")
        if not AI_KO.search(r["title"] or "") and not AI_KO.search(d["intro"] or "") and not AI_KO.search(d["support"] or ""):
            continue                                        # 搜尋命中但實質與 AI 無關
        deadline = d["end"] or r["deadline"]
        if deadline and deadline < day:
            continue
        out.append(_item(r, d, fetched_at, deadline))
    for r in cut:
        prev = previous_items(NAME, lambda it, sn=r["sn"]: item_ref(it) == sn)
        if prev:
            out.append(prev[0])                             # 沿用上一份同 ref 的項目
        elif AI_KO.search(r["title"] or ""):
            out.append(_item(r, NO_DETAIL, fetched_at, r["deadline"]))   # 只用列表資訊
    if cut:
        ERRORS.append(f"詳情頁：請求額度 {MAX_REQUESTS} 用完，{len(cut)} 筆候選沒讀詳情（沿用上一份或只用列表資訊）")
    out.sort(key=lambda it: (it["claim_deadline"] or "9999-99-99", it["refs"][0]))
    return out[:MAX_ITEMS]
