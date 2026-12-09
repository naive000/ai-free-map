"""獎金獵人 bhuntr（台灣競賽平台）：sitemap 挑出近期、AI 相關的競賽 → 逐頁讀 JSON-LD／簡章 meta → 只收還沒截止的。

流程：
1. `sitemap_v2_contest_<年>.xml`（今年與明年；年初時加去年）取 `<news:title>`、`<news:publication_date>`、`<lastmod>`。
   不用 `contest_latest`（2026-09 起停更）。明年的檔案可能不存在或是空的，略過不算錯；今年的檔案抓不到或沒有任何 <url> 才算壞掉。
2. 標題帶 AI 字樣，或標題是黑客松類（黑客松標題常不寫 AI，例如 TSMC CareerHack，主題在簡章裡）→ 發布／更新在 150 天內
   → 依 lastmod 新到舊取最多 MAX_PAGES 筆。黑客松類的第二層另外要求簡章前段提到 AI 才收。
3. 逐頁 `https://bhuntr.com/tw/competitions/<id>`（伺服器端渲染）：
   - JSON-LD Event：organizer、offers（總獎金／各獎項金額，TWD）、subEvents（各階段起迄）。時間是 UTC 但沒帶時區，要加 8 小時。
     注意 Event.endDate 對還在收件的競賽是「頁面產生當下」的佔位值，不是截止日，只能拿來判斷「已經結束」。
   - `<meta id="description">` 是簡章全文前約 3000 字：JSON-LD 沒給截止日時，用正則抓「截止／報名至／收件至」附近的日期。
某幾個競賽頁載入或解析失敗不讓整次失敗：沿用上一份快照裡同 ref 的項目、失敗記進模組層級 ERRORS（fetch.py 會標 partial 並讓
status.json 升為 warn）；失敗頁超過要開頁數的一半就 raise（被擋或改版，fetch.py 會整份沿用上一份）。
robots.txt：`Content-Signal: search=yes, ai-input=yes, ai-train=no`；條款沒查到轉載規定，所以 description 只放自己擷取的短摘要。
"""
import datetime as dt
import html as htmllib
import json
import re
import time
import unicodedata

from ..common import (BROWSER_UA, OFFLINE, TZ, clean, http_get, is_ai_related, item_ref, make_item, previous_items,
                      today)

NAME = "bhuntr"
SITE = "https://bhuntr.com"
SITEMAP = SITE + "/sitemap_v2_contest_{year}.xml"
PAGE = SITE + "/tw/competitions/{id}"
HDR = {"User-Agent": BROWSER_UA}
WINDOW_DAYS = 150
MAX_PAGES = 80                 # 單次執行對 bhuntr 的請求上限（sitemap 與競賽頁合計）
SLEEP = 0.4
HACK_TITLE = re.compile(r"黑客松|hackathon|datathon|careerhack|黑客", re.I)
ERRORS = []                    # 每次 fetch() 重置：部分失敗的訊息（「項目：原因」）；非空代表這次是部分失敗

_URL_BLOCK = re.compile(r"<url>(.*?)</url>", re.S)


# ---------- sitemap ----------
def _sitemap_rows(xml):
    rows = []
    for blk in _URL_BLOCK.findall(xml):
        loc = re.search(r"<loc>\s*([^<\s]+)\s*</loc>", blk)
        m = re.search(r"/competitions/([^/<?#\s]+)", loc.group(1)) if loc else None
        if not m:
            continue
        lm = re.search(r"<lastmod>\s*([\d-]{10})", blk)
        pd = re.search(r"<news:publication_date>\s*([\d-]{10})", blk)
        t = re.search(r"<news:title>\s*(?:<!\[CDATA\[(.*?)\]\]>|([^<]*))\s*</news:title>", blk, re.S)
        title = htmllib.unescape((t.group(1) or t.group(2) or "").strip()) if t else ""
        rows.append({"id": m.group(1), "lastmod": lm.group(1) if lm else "", "pub": pd.group(1) if pd else "",
                     "title": title})
    return rows


def _years(day):
    d = dt.date.fromisoformat(day)
    first = (d - dt.timedelta(days=WINDOW_DAYS)).year
    return list(range(first, d.year + 2))          # 含明年


# ---------- 時間／金額 ----------
def _utc_naive_to_tw_date(s):
    """JSON-LD 的 '2027-01-06T09:00:00'（UTC、無時區）→ 台灣日期 '2027-01-06'；壞格式回 None。"""
    try:
        d = dt.datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(TZ).date().isoformat()


def _twd(n):
    n = int(n)
    if n >= 10000:
        w = n / 10000
        return f"NT${w:.2f}".rstrip("0").rstrip(".") + " 萬"
    return f"NT${n:,}"


_PFX = r"(?:新台幣|新臺幣|NT\$?|NTD|US\$|USD|美金|美元)?\s*"
_NUM = r"(\d[\d,]*(?:\.\d+)?)\s*(萬|万)?\s*(美元|美金|USD|元|塊)?"
_TOTAL_PRIZE = re.compile(r"(?:總獎金|獎金總額|獎金總計|總獎勵)[^0-9]{0,12}?" + _PFX + _NUM)
_FIRST_PRIZE = re.compile(r"(?:首獎|冠軍|第一名|特優)[^0-9]{0,14}?(?:獎金)?[^0-9]{0,6}?" + _PFX + _NUM)


def _amount(m):
    """regex 比對（_NUM 的三個群組在 group(1..3)）→ (金額, 幣別)。"""
    v = float(m.group(1).replace(",", ""))
    cur = "USD" if m.group(3) in ("美元", "美金", "USD") or re.search(r"US\$|USD|美金|美元", m.group(0)[:12]) else "TWD"
    return (int(round(v * 10000)) if m.group(2) else int(round(v))), cur


def _money(n, cur):
    return f"US${n:,}" if cur == "USD" else _twd(n)


def _prize(offers, text):
    """→ (value 短句 or None, 金額 int or None, 幣別 'TWD'／'USD' or None)。優先 JSON-LD offers，沒有再從簡章文字抓。"""
    if isinstance(offers, dict):
        offers = [offers]
    named, cur = [], "TWD"
    for o in offers or []:
        try:
            price = int(float(o.get("price") or 0))
        except (TypeError, ValueError):
            continue
        if price > 0:
            named.append((clean(o.get("name")) or "", price))
            cur = str(o.get("priceCurrency") or "TWD").upper()
    total = top = None
    for name, price in named:
        if re.search(r"總獎金|總額|總計", name):
            total = price
        elif re.search(r"首獎|冠軍|第一名|特優|金獎|第1名", name) and top is None:
            top = price
    label_max = False
    if total is None and top is None and named:
        top, label_max = max(p for _, p in named), True      # 沒有「總獎金」也沒有首獎：取最高單項
    if total is None and top is None:                          # JSON-LD 沒有金額：從文字找
        for rx, name in ((_TOTAL_PRIZE, "total"), (_FIRST_PRIZE, "top")):
            m = rx.search(text or "")
            if m:
                amt, c = _amount(m)
                if amt >= 1000:
                    cur = c
                    if name == "total":
                        total = amt
                    else:
                        top = amt
    if total and top and top < total:
        return f"總獎金 {_money(total, cur)}，首獎 {_money(top, cur)}", total, cur
    if total:
        return f"總獎金 {_money(total, cur)}", total, cur
    if top:
        return (f"最高獎項 {_money(top, cur)}" if label_max else f"首獎 {_money(top, cur)}"), top, cur
    return None, None, None


# ---------- 簡章文字：截止日 ----------
_D = re.compile(r"(?:(\d{4}|\d{3})\s*[年/.\-]\s*)?(\d{1,2})\s*[月/.\-]\s*(\d{1,2})\s*日?")
_DASH = re.compile(r"[\u2010-\u2015\u2212\uff0d]")


def _norm(text):
    """比對用：全形轉半形（NFKC）、各種連字號統一成 ASCII '-'（簡章常見 U+2011，例如 2027‑03‑11）。"""
    return _DASH.sub("-", unicodedata.normalize("NFKC", text or ""))


_DEADLINE_KW = re.compile(
    r"截止|截稿|報名至|收件至|徵件至|投稿至|繳交至|(?:報名|徵件|收件|投稿|徵稿)自|報名期間|報名時間|報名日期|收件期間|收件時間|徵件期間|徵件時間|徵稿期間|"
    r"投稿期間|繳件期限|繳交期限|報名期限|收件日期|活動期間|競賽期間")
_SKIP_CTX = re.compile(r"早鳥|說明會|決賽|頒獎|公布|公佈|發表|培訓|成果|展示|入圍|複賽|決選|補件|領獎|票選|投票")
_RANGE_SEP = re.compile(r"[\s ]*(?:[（(][^）)]{0,8}[）)])?[\s ]*(?:\d{1,2}[:：]\d{2})?[\s ]*(?:[~～〜\-–—－]|至|到)[\s ]*")


def _mkdate(y, mo, d):
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


_DATE_BEFORE = re.compile(
    r"(?:(\d{4}|\d{3})\s*[年/.\-]\s*)?(\d{1,2})\s*[月/.\-]\s*(\d{1,2})\s*日?\s*(?:[（(][^）)]{0,4}[）)])?\s*(?:\d{1,2}[:：]\d{2})?\s*(?:報名|投稿|收件|徵件|徵稿|繳交|繳件|作品|資料|線上|上傳)*\s*$")


def _year_for(m, floor):
    """日期比對 m（group 1=年、2=月、3=日）→ date。沒寫年份時：取刊登日（floor）附近、不早於刊登日前 30 天的那一年；不知道刊登日就不猜。"""
    if m.group(1) is not None:
        y = int(m.group(1))
        return _mkdate(y + 1911 if y < 1911 else y, int(m.group(2)), int(m.group(3)))
    if not floor:
        return None
    f = dt.date.fromisoformat(floor)
    cur = _mkdate(f.year, int(m.group(2)), int(m.group(3)))
    if cur and cur < f - dt.timedelta(days=30):
        cur = _mkdate(f.year + 1, int(m.group(2)), int(m.group(3)))
    return cur


def _date_near(text, kw_start, kw_end, floor, limit=70):
    """關鍵字附近的截止日。
    - 關鍵字緊接在「日期（時間）」後面（時程表「2027-01-20 17:00 投稿截止」）→ 取前面那個日期。
    - 否則取關鍵字後第一個日期；若緊接「~ / 至」又一個日期就取範圍終點（沒寫年份的終點沿用起點年份，月份倒退則加一年）。"""
    label_form = re.match(r"\s*[:：為是於]", text[kw_end:kw_end + 3])     # 「截稿：2月15日」→ 日期在後面
    mb = None if label_form else _DATE_BEFORE.search(text[max(0, kw_start - 24):kw_start])
    if mb:
        return _year_for(mb, floor)
    seg = re.split(r"[。；;｜]", text[kw_end:kw_end + limit], 1)[0]
    m = _D.search(seg)
    if not m:
        return None
    cur = _year_for(m, floor)
    if not cur:
        return None
    end = m.end()
    for _ in range(3):
        sep = _RANGE_SEP.match(seg, end)
        if not sep or sep.end() == end:
            break
        n = _D.match(seg, sep.end())
        if not n:
            break
        if n.group(1) is not None:
            nd = _year_for(n, floor)
        else:
            nd = _mkdate(cur.year, int(n.group(2)), int(n.group(3)))
            if nd and nd < cur:
                nd = _mkdate(cur.year + 1, int(n.group(2)), int(n.group(3)))
        if not nd:
            break
        cur, end = nd, n.end()
    return cur


def _text_deadline(text, pub, day):
    """簡章文字 → 報名／收件截止日（YYYY-MM-DD）或 None。
    候選＝關鍵字（截止、報名至…）後的日期；排除早鳥／決賽／頒獎等語境，也排除早於刊登日的日期（常是年份筆誤，例如把 2027 寫成 2026）。
    有候選 ≥ 今天就取其中最早的；全部都過期則取最晚的（代表已截止）。"""
    cands = set()
    floor = (dt.date.fromisoformat(pub) - dt.timedelta(days=2)).isoformat() if pub else ""
    for m in _DEADLINE_KW.finditer(text):
        ctx = text[max(0, m.start() - 12):m.end()]
        if _SKIP_CTX.search(ctx):
            continue
        d = _date_near(text, m.start(), m.end(), floor)
        if d and d.isoformat() >= floor:
            cands.add(d.isoformat())
    if not cands:
        return None
    future = sorted(c for c in cands if c >= day)
    return future[0] if future else max(cands)


_REG_SUB = re.compile(r"報名|徵件|繳件|收件|投稿|提案|初賽|初稿|初選|申請|徵稿|繳交")
_SKIP_SUB = re.compile(r"說明會|抽獎|活動期間|成果|決賽|複賽|決選|頒獎|直播|培訓|工作坊|票選|早鳥")


def _sub_deadline(subs):
    """subEvents 裡「報名／徵件」階段的最晚結束日（台灣日期）；沒有就 None。多階段賽事只看第一階段的報名截止（後面階段是晉級者的）。"""
    regs = []
    for s in subs or []:
        name = clean(s.get("name")) or ""
        if not _REG_SUB.search(name) or _SKIP_SUB.search(name):
            continue
        end, start = _utc_naive_to_tw_date(s.get("endDate")), _utc_naive_to_tw_date(s.get("startDate"))
        if end:
            regs.append((start or "", end))
    if not regs:
        return None
    first_start = min(s for s, _ in regs)
    return max(e for s, e in regs if s == first_start)


# ---------- 頁面解析 ----------
def _page_data(html):
    """→ dict(ld=Event JSON-LD, desc=簡章 meta 文字)；兩者都沒有回 None（頁面格式變了或被擋）。"""
    ld = None
    for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            j = json.loads(m.group(1))
        except ValueError:
            continue
        for g in (j.get("@graph") if isinstance(j, dict) else j) or []:
            if isinstance(g, dict) and g.get("@type") == "Event":
                ld = g
                break
        if ld:
            break
    m = re.search(r'<meta id="description" name="description" content="([^"]*)"', html) or \
        re.search(r'<meta name="description" content="([^"]*)"', html)
    desc = clean(htmllib.unescape(m.group(1))) if m else None
    if not ld and not desc:
        return None
    return {"ld": ld or {}, "desc": desc or ""}


_ELIG_HEAD = re.compile(r"(?:參賽資格|參加資格|報名資格|參賽對象|參加對象|活動對象|競賽對象|參賽者資格|資格說明|徵件對象|徵稿對象|參賽組別)\s*[｜|:：]?")
_URL_RX = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
_SKIP_HOST = re.compile(r"bhuntr\.com|bountyhunter|facebook\.com|instagram\.com|line\.me|youtube\.com|youtu\.be|forms\.gle|"
                        r"docs\.google|drive\.google|google\.com|lin\.ee|t\.me|discord", re.I)


def _eligibility(desc):
    m = _ELIG_HEAD.search(desc)
    if not m:
        return None
    seg = desc[m.end():m.end() + 600]
    seg = re.split(r"[｜|]|活動時程|競賽時程|報名方式|獎項說明|評分標準|評審標準|獎勵辦法|作品規格|繳交規格", seg, 1)[0]   # 到下一個章節為止
    return clean(seg, 300) if len(clean(seg) or "") >= 6 else None


def _official_url(desc):
    for u in _URL_RX.findall(desc):
        u = u.rstrip(".,;")
        if not _SKIP_HOST.search(u):
            return u
    return None


def _provider(ld, title):
    org = clean((ld.get("organizer") or {}).get("name")) if isinstance(ld.get("organizer"), dict) else None
    if not org or org == "獎金獵人":
        return "獎金獵人"
    for suf in ("賽務小組", "活動小組", "工作小組", "賽務組"):
        if org.endswith(suf) and (title or "").startswith(org[:-len(suf)].strip()):
            return "獎金獵人"                           # 主辦欄只是競賽名＋小組，不是真的單位名稱
    return org


# 地區判斷：JSON-LD 的 location 永遠是 "Taiwan"（平台預設），不能用；改看標題與簡章文字。
# 先看是不是限台灣（國籍、地區限制）→ 台灣；再看有沒有明確的國際／全球開放字樣 → 全球；都判不出來才當台灣。
# 簡章只用明確的「全球開放」說法，不用單獨的「全球」（「全球頂尖半導體」「在全球人工智慧崛起」這類不是開放對象）。
TW_ONLY_RX = re.compile(r"須具備中華民國|具備中華民國|中華民國[（(]臺灣[）)]?國籍|中華民國國籍|(?:臺灣|台灣)國籍|設籍(?:於)?(?:臺灣|台灣)|"
                        r"僅限(?:臺灣|台灣)|限(?:臺灣|台灣)(?:地區|居民|民眾|人士|公民)|僅(?:開放|限)(?:臺灣|台灣)")
GLOBAL_TITLE_RX = re.compile(r"國際|全球|international|global|worldwide|world\b", re.I)
GLOBAL_DESC_RX = re.compile(
    r"全球開放|全球(?:各地)?(?:的)?(?:創作者|建築師|設計師|參賽者|開發者|工程師|學生|青年|人才|團隊|隊伍|報名)|"
    r"不限國籍|不限地區|不限國別|世界各地|各國(?:參賽|人士|團隊)|"
    r"國際[^，。；\s]{0,6}(?:競賽|大賽|徵件|賽事)|open to (?:all|everyone|participants) (?:worldwide|globally)|"
    r"worldwide|international (?:participants|teams|competition)", re.I)


def _region(title, desc):
    """依資料內容判斷可參加的地區：['taiwan'] 或 ['global']。"""
    text = desc or ""
    if TW_ONLY_RX.search(text):
        return ["taiwan"]
    if GLOBAL_TITLE_RX.search(title or "") or GLOBAL_DESC_RX.search(text):
        return ["global"]
    return ["taiwan"]


def _is_placeholder_end(end_date, day):
    """Event.endDate 對收件中的競賽是頁面產生當下的時間（約等於今天）；今天往前 2 天內都不當真。"""
    return end_date >= (dt.date.fromisoformat(day) - dt.timedelta(days=2)).isoformat() and end_date <= day


def _parse(row, html, day, hack_tier):
    """單頁 → (item kwargs dict 或 None 代表不收, 原因)。"""
    pdta = _page_data(html)
    if pdta is None:
        raise ValueError("no ld/desc")
    ld, desc = pdta["ld"], pdta["desc"]
    title = clean(ld.get("name")) or row["title"]
    if not title:
        return None, "no_title"
    ai_text = desc[:800]
    if hack_tier:
        if not is_ai_related(title, ai_text):
            return None, "not_ai"
    elif not is_ai_related(title, row["title"]):
        return None, "not_ai"
    pub = (_utc_naive_to_tw_date(ld.get("datePublished")) or row["pub"] or "")[:10]
    end = _utc_naive_to_tw_date(ld.get("endDate"))
    norm = _norm(desc)
    deadline = _sub_deadline(ld.get("subEvents")) or _text_deadline(norm, pub, day)
    if deadline:
        if deadline < day:
            return None, "closed"
    else:
        if end and not _is_placeholder_end(end, day):
            if end < day:
                return None, "closed"
        elif row["lastmod"] < (dt.date.fromisoformat(day) - dt.timedelta(days=60)).isoformat():
            return None, "stale"                       # 沒有截止日、平台也沒收掉、但兩個月沒更新：視為舊活動
    if end and not _is_placeholder_end(end, day) and end < day:
        return None, "closed"                          # 平台已標結束
    value, prize, cur = _prize(ld.get("offers"), norm)
    extra = {"kind": "contest"}
    if end and not _is_placeholder_end(end, day):
        extra["platform_end"] = end                    # 平台標的結束日（常是決賽／頒獎日，不是報名截止）
    usd = None
    if prize and cur == "TWD":
        extra["prize_twd"] = prize
    elif prize and cur == "USD":
        usd = prize                                    # 台幣不換算；原本就是美元的獎金直接填 prize_usd
    off = _official_url(norm)
    if off:
        extra["official_url"] = off
    return {
        "title": title, "provider": _provider(ld, title), "deadline": deadline, "value": value, "region": _region(title, norm),
        "eligibility": _eligibility(norm), "description": clean(desc[len(title):] if desc.startswith(title) else desc, 500), "extra": extra, "usd": usd,
    }, "ok"


def fetch(fetched_at):
    ERRORS.clear()
    day = today()
    requests = 0

    def get(url):
        nonlocal requests
        if requests and not OFFLINE:
            time.sleep(SLEEP)
        requests += 1
        return http_get(url, headers=HDR)

    rows = {}
    this_year = int(day[:4])
    for y in _years(day):
        try:
            xml = get(SITEMAP.format(year=y))
        except RuntimeError as e:
            if y == this_year:
                raise RuntimeError(f"bhuntr sitemap {y} 抓不到：{e}") from e
            continue                                   # 去年／明年的檔案不存在不算錯
        if "<urlset" not in xml:
            raise RuntimeError(f"bhuntr sitemap {y} 不是 XML（可能被擋或改版）")
        got = _sitemap_rows(xml)
        if y == this_year and not got:
            raise RuntimeError(f"bhuntr sitemap {y} 解析不到任何競賽（格式變了？）")
        for r in got:
            rows[r["id"]] = r
    cutoff = (dt.date.fromisoformat(day) - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    recent = [r for r in rows.values() if max(r["lastmod"], r["pub"]) >= cutoff]
    ai = [r for r in recent if is_ai_related(r["title"])]
    hack = [r for r in recent if r not in ai and HACK_TITLE.search(r["title"])]
    by_new = lambda r: (r["lastmod"], r["pub"])        # noqa: E731
    pick = [(r, False) for r in sorted(ai, key=by_new, reverse=True)] + \
           [(r, True) for r in sorted(hack, key=by_new, reverse=True)]
    pick = pick[:MAX_PAGES - requests]

    out, seen, bad, why, failed_ids = [], set(), 0, {}, []
    for r, hack_tier in pick:
        try:
            html = get(PAGE.format(id=r["id"]))
            parsed, reason = _parse(r, html, day, hack_tier)
        except (RuntimeError, ValueError):
            bad += 1
            failed_ids.append(r["id"])
            continue
        why[reason] = why.get(reason, 0) + 1
        if not parsed or r["id"] in seen:
            continue
        seen.add(r["id"])
        out.append(make_item(
            source=NAME, ref=r["id"], category="hackathon",
            title=parsed["title"], provider=parsed["provider"], url=PAGE.format(id=r["id"]),
            value=parsed["value"], prize_usd=parsed["usd"], claim_deadline=parsed["deadline"],
            eligibility=parsed["eligibility"], description=parsed["description"],
            mode=None, region=parsed["region"], tags=["bhuntr", "contest"], extra=parsed["extra"],
            fetched_at=fetched_at,
        ))
    if pick and bad * 2 > len(pick):
        raise RuntimeError(f"bhuntr 競賽頁 {bad}/{len(pick)} 頁抓取或解析失敗（被擋或格式變了？）")
    if failed_ids:                                     # 少數頁失敗：沿用上一份同 ref 的項目，不讓它們被誤判消失
        want = set(failed_ids)
        kept = [it for it in previous_items(NAME, lambda it: item_ref(it) in want) if item_ref(it) not in seen]
        out += kept
        ERRORS.append(f"競賽頁：{bad}/{len(pick)} 頁抓取或解析失敗（{'、'.join(failed_ids[:3])}{'…' if bad > 3 else ''}），"
                      f"沿用上一份 {len(kept)} 筆")
    fetch.last_stats = {"sitemap_rows": len(rows), "recent": len(recent), "picked": len(pick), "bad": bad,
                        "reasons": why, "requests": requests}
    return out
