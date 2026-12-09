"""歐盟徵件資料庫 EU Funding & Tenders Portal（SEDIA 搜尋 API，公開 apiKey=SEDIA，免登入）。
收 Open／Forthcoming 的 grant topic（type 1）與第三方資金補助 open call（type 8，各計畫對外轉發的小額補助），
只留 AI 相關、截止日 ≥ 今天，依截止日近到遠最多 60 筆。內容為 EC 網域，CC BY 4.0。
搜尋 API 要 multipart/form-data，且每個 part 要帶 Content-Type: application/json（否則 HTTP 500），
現有 common.post_json 做不到，所以這裡自備請求函式（同樣的 .cache 與 AIINTEL_OFFLINE=1 行為）。
抓不到、格式不對一律 raise RuntimeError。"""
import datetime as dt
import gzip
import hashlib
import html
import json
import re
import time
import urllib.request

from ..common import AI_RX, CACHE, OFFLINE, UA, cache_write, clean, is_ai_related, make_item, today

NAME = "eu_ft"
API = "https://api.tech.ec.europa.eu/search-api/prod/rest/search?apiKey=SEDIA&text={text}&pageSize=100&pageNumber={page}"
PORTAL = "https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities/topic-details/{ident}"
KEYWORDS = ["artificial intelligence", "machine learning", "generative AI"]
MAX_PAGES = 3            # 每個關鍵字最多 3 頁（每頁 100）；整體請求 ≤ 9
MAX_ITEMS = 60
ST_OPEN, ST_FORTHCOMING = "31094502", "31094501"
SLEEP = 0.4
_sleep_state = {"last": False}


# ---- 日期：API 的 deadlineDate 形如 '2027-01-27T17:00:00.000+0000'，但其實是「布魯塞爾牆上時間」被標成 +0000
# （實測：AMALTEA 計畫官網寫 Apply before 27 Jan 2027, 17:00 CET，API 是 T17:00:00+0000），所以日期直接取字串的日期部分，不做時區轉換。
def local_date(s):
    """'2027-01-14T17:00:00.000+0000' → ('2027-01-14', '2027-01-14 17:00 (Brussels local)')；
    午夜 00:00 是 portal 只存日期的寫法，時間字串回 None。解析不出來回 (None, None)。"""
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?", s or "")
    if not m:
        return None, None
    try:
        d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None, None
    if m.group(4) is None or (m.group(4), m.group(5)) == ("00", "00"):
        return d.isoformat(), None
    return d.isoformat(), f"{d.isoformat()} {m.group(4)}:{m.group(5)} (Brussels local)"


# ---- multipart 請求（自備快取）----
def _search_raw(text, page):
    url = API.format(text=urllib.request.quote(text), page=page)
    boundary = "----aiintelEU" + hashlib.sha1(f"{text}{page}".encode()).hexdigest()[:16]
    parts = {
        "query": {"bool": {"must": [{"terms": {"type": ["1", "8"]}},
                                    {"terms": {"status": [ST_FORTHCOMING, ST_OPEN]}},
                                    {"range": {"deadlineDate": {"gte": today() + "T00:00:00.000+0000"}}}]}},
        "languages": ["en"],
        "sort": {"order": "ASC", "field": "deadlineDate"},
    }
    body = b""
    for name, val in parts.items():
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="blob"\r\n'
                 f'Content-Type: application/json\r\n\r\n').encode() + json.dumps(val, sort_keys=True).encode() + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    CACHE.mkdir(exist_ok=True)
    key = CACHE / hashlib.sha1(b"MULTIPART " + url.encode() + b"\n" + body.replace(boundary.encode(), b"B")).hexdigest()
    if OFFLINE:
        if not key.exists():
            raise RuntimeError(f"離線模式但沒有快取：POST {url}")
        return json.loads(key.read_bytes().decode("utf-8"))
    if _sleep_state["last"]:
        time.sleep(SLEEP)
    _sleep_state["last"] = True
    hdr = {"User-Agent": UA, "Content-Type": f"multipart/form-data; boundary={boundary}",
           "Accept": "application/json", "Accept-Encoding": "gzip"}
    last = None
    for i in range(3):
        try:
            req = urllib.request.Request(url, data=body, headers=hdr, method="POST")
            with urllib.request.urlopen(req, timeout=90) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            obj = json.loads(raw.decode("utf-8"))
            cache_write(key, raw)
            return obj
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"EU F&T 搜尋 API 失敗（{text} 第 {page} 頁）：{last}")


def _search(text):
    out = []
    for page in range(1, MAX_PAGES + 1):
        d = _search_raw(text, page)
        if not isinstance(d, dict) or not isinstance(d.get("results"), list) or "totalResults" not in d:
            raise RuntimeError(f"EU F&T 回應格式不認得（{text} 第 {page} 頁）：{str(d)[:120]}")
        out += d["results"]
        if len(out) >= int(d["totalResults"] or 0) or not d["results"]:
            break
    return out


# ---- 欄位解析 ----
def _first(m, k):
    v = m.get(k)
    return v[0] if isinstance(v, list) and v else (v if isinstance(v, str) else None)


def _jlist(m, k):
    """metadata 欄位（list，第一個元素是 JSON 字串）→ 解析後物件；壞掉回 None。"""
    s = _first(m, k)
    try:
        return json.loads(s) if s else None
    except ValueError:
        return None


def _text(s):
    return clean(html.unescape(re.sub(r"<[^>]+>", " ", s or "")))


def _topic_action(m):
    """budgetTopicActionMap 裡屬於這個 topic 的那一筆（action 字串以識別碼開頭）。"""
    ident = _first(m, "identifier") or ""
    b = (_jlist(m, "budgetOverview") or {}).get("budgetTopicActionMap") or {}
    ents = [e for v in b.values() for e in v if isinstance(e, dict) and str(e.get("action", "")).startswith(ident + " ")]
    return ents[0] if ents else None


def _eur(n):
    if n >= 1_000_000 and n % 100_000 == 0:
        s = f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".")
        return f"€{s}M"
    return f"€{n:,}"


def _money(m):
    """→ (value 字串, 整數金額, 說明)；抓不到回 (None, None)。優先每案金額，其次總預算。"""
    t = int(_first(m, "type") or 0)
    if t == 8:
        try:
            tot = int(float(_first(m, "budget")))
        except (TypeError, ValueError):
            return None, None
        return (f"總預算 {_eur(tot)}", tot) if tot > 0 else (None, None)
    e = _topic_action(m)
    if not e:
        return None, None
    lo, hi = e.get("minContribution"), e.get("maxContribution")
    try:
        total = sum(int(float(v)) for v in (e.get("budgetYearMap") or {}).values())
    except (TypeError, ValueError):
        total = 0
    parts = []
    if hi:
        parts.append(f"每案 {_eur(hi)}" if not lo or lo == hi else f"每案 {_eur(lo)}–{_eur(hi)}")
    if total:
        parts.append(f"總預算 {_eur(total)}")
    if not parts:
        return None, None
    return "，".join(parts), (hi or total)


_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9“\"(])")
_ELIG_LIMIT = re.compile(r"participation (?:\w+ )?is limited to|limited to legal entit|only legal entit", re.I)
_ELIG_T8 = re.compile(
    r"(?:applicants?|beneficiar\w+|participants?|candidates?|students?|recipients?)\s+(?:must|should|need to|have to)\s+be\b|"
    r"eligible (?:applicants|beneficiaries|candidates|to apply|entities)|\bopen to\b|who can apply|\bcan apply\b|"
    r"(?:SMEs?|start-?ups?|companies|entities|organi[sz]ations|individuals|citizens)\b[^.]{0,60}(?:established|registered|based|located) in", re.I)
_HEAD = re.compile(r"^(?:\d\.\s*)?(?:Other )?Eligib\w* (?:Conditions?|Criteria)\s*:?\s*", re.I)
_ELIG_COUNTRIES = re.compile(r"\d\.\s*Eligible countr(?:y|ies).*?(?=\s\d\.\s|$)", re.I)


def _eligibility(m):
    """官方原文裡的資格句。topic：先找具體限制句（『participation is limited to legal entities established in…』），
    沒有才用 topicConditions 的『Eligible countries described in …』段；type 8（第三方補助）從申請說明欄位挑講資格的句子。
    都沒有回 None。"""
    t = int(_first(m, "type") or 0)
    if t == 8:
        for k in ("beneficiaryAdministration", "destinationDetails", "description"):
            sents = [x for x in _SENT_SPLIT.split(_text(_first(m, k)) or "") if _ELIG_T8.search(x)]
            if sents:
                return clean(" ".join(sents[:2]), 300)
        return None
    cond = _text(_first(m, "topicConditions")) or ""
    desc = _text(_first(m, "descriptionByte")) or ""
    for blob in (cond, desc):
        sents = [x for x in _SENT_SPLIT.split(blob) if _ELIG_LIMIT.search(x)]
        if sents:
            return clean(" ".join(sents[:2]), 300)
    mm = _ELIG_COUNTRIES.search(cond)
    return clean(re.sub(r"^Eligible Countries (?=Eligible|As )", "", re.sub(r"^\d\.\s*", "", mm.group(0))), 300) if mm else None


def _next_deadline(m, day):
    """多階段取下一個 ≥ 今天的截止日。type 1 用 actions[].deadlineDates（官方當地日期字串），
    沒有就用 deadlineDate（UTC 轉布魯塞爾）。→ (日期, deadline_local 原始字串, 全部日期)。"""
    cands = []
    for a in _jlist(m, "actions") or []:
        for ds in (a.get("deadlineDates") or []) if isinstance(a, dict) else []:
            if re.match(r"^\d{4}-\d{2}-\d{2}$", str(ds)):
                cands.append((ds, str(ds)))
    if not cands:
        for s in m.get("deadlineDate") or []:
            d, loc = local_date(s)
            if d:
                cands.append((d, loc or d))
    cands = sorted(set(cands))
    future = [c for c in cands if c[0] >= day]
    return (future[0][0], future[0][1], [c[0] for c in cands]) if future else (None, None, [c[0] for c in cands])


_PROG = [("HORIZON", "horizon-europe"), ("DIGITAL", "digital-europe"), ("EU4H", "eu4health"), ("CREA", "creative-europe"),
         ("ERASMUS", "erasmus"), ("EIC", "eic"), ("EDF", "european-defence-fund"), ("LIFE", "life"), ("CEF", "cef")]


def _item(r, fetched_at, day):
    m = r.get("metadata") or {}
    ident = _first(m, "identifier")
    title = _text(_first(m, "title")) or _text(r.get("summary"))
    if not ident or not title:
        return None
    t = int(_first(m, "type") or 0)
    if re.search(r"cancel", ident + " " + title, re.I):
        return None
    status = _first(m, "status")
    deadline, dl_raw, all_dl = _next_deadline(m, day)
    if all_dl and not deadline:
        return None                                    # 所有截止日都過了
    desc = _text(_first(m, "descriptionByte") or _first(m, "description"))
    kw = " ".join(x for x in (m.get("tags") or []) + (m.get("keywords") or []) if isinstance(x, str))
    call_title = _text(_first(m, "callTitle")) or ""
    hits = len(AI_RX.findall(desc or ""))
    # AI 相關：標題（type 8 看 call 標題）有 AI 詞；或內文提到 ≥5 次；或官方關鍵字有 AI 且內文 ≥3 次。
    # 只靠 crossCuttingPriorities=AI 或內文提一兩次的（幾乎所有 Horizon topic 都有）不算。
    if not (is_ai_related(title, call_title if t == 8 else "") or hits >= 5 or (is_ai_related(kw) and hits >= 3)):
        return None
    if t == 8:
        ref = f"{ident}/{_first(m, 'callccm2Id') or hashlib.sha1(r.get('url', '').encode()).hexdigest()[:8]}"
        url = (_first(m, "url") or r.get("url") or "")
        title = call_title if call_title and call_title.lower() != title.lower() and len(call_title) > 8 else title
    else:
        ref = ident
        url = PORTAL.format(ident=ident)
    value, amount = _money(m)
    prog = next((p for pre, p in _PROG if ident.upper().startswith(pre)), ident.split("-")[0].lower())
    forthcoming = status == ST_FORTHCOMING
    start, _ = local_date(_first(m, "startDate"))
    extra = {"kind": "grant", "license": "CC BY 4.0", "region_raw": "eu", "ai_specific": bool(is_ai_related(title, call_title if t == 8 else "")),
             "deadline_local": dl_raw, "all_deadlines": all_dl if len(all_dl) > 1 else None,
             "amount": amount, "currency": "EUR" if amount else None, "identifier": ident, "call_id": _first(m, "callIdentifier"),
             "call_title": call_title or None, "programme": prog, "deadline_model": _first(m, "deadlineModel"),
             "third_party_funding": True if t == 8 else None,
             "project": _text(_first(m, "projectName")) if t == 8 else None}
    return make_item(
        source=NAME, ref=ref, category="grant", title=title, provider="European Commission", url=url,
        value=value, description=clean(desc, 600), claim_deadline=deadline,
        starts_at=start if forthcoming else None, region=["other"],
        tags=["eu-funding", prog] + (["forthcoming"] if forthcoming else []) + (["third-party-funding"] if t == 8 else []),
        eligibility=_eligibility(m), src_status="forthcoming" if forthcoming else "open",
        extra={k: v for k, v in extra.items() if v is not None}, fetched_at=fetched_at)


def fetch(fetched_at):
    day = today()
    seen, out, raw_total = set(), [], 0
    for kw in KEYWORDS:
        rows = _search(kw)
        raw_total += len(rows)
        for r in rows:
            it = _item(r, fetched_at, day)
            if not it:
                continue
            ref = it["sources"][0]["ref"]
            if ref in seen:
                continue
            seen.add(ref)
            out.append(it)
    if raw_total == 0:
        raise RuntimeError("EU F&T 搜尋 0 筆原始結果（被擋或 API 改版？）")
    out.sort(key=lambda i: (i["claim_deadline"] or "9999-12-31", i["sources"][0]["ref"]))
    return out[:MAX_ITEMS]
