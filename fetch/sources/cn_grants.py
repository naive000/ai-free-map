"""中國 AI 補助與扶持：自動抓政府公告頁（北京為主）＋人工清單 curated/cn_grants.yaml。

自動來源（2026-12-08 實測 200、免登入、有列表或 JSON）：
  ncsti     中國科技網 通知公告（JSONP 列表 API，北京市科委／經信局／各區轉載）
  kfqgw     北京經開區（亦莊）政策文件列表
  jxj       北京市經信局 通知公告＋政策文件列表
  cqjxw     重慶市經信委 政策文件列表
2026-12-08 實測連不上、逾時、TLS 錯誤或只回 JS 殼的站（深圳、上海、廣州、工信部列表、開源之夏等）不試。
單一自動來源（或人工清單）失敗不讓 fetch() 失敗：改沿用上一份快照（data/sources/cn_grants.json）裡屬於該來源的項目
（ref 前綴 auto-<來源>-；人工清單是 extra.curated），失敗原因記到模組層級 ERRORS（格式「來源：原因」）並 print 警告，
fetch.py 會在該來源的 status 加 partial 並把 data/status.json 升為 warn。
全部自動來源失敗且人工清單讀不到才 raise（fetch.py 會整份沿用上一份）。
description 一律自己寫的短摘要（≤200 字），不轉貼公告原文；extra.license = "unknown"。
"""
import datetime as dt
import html
import json
import re
import time
import urllib.parse
from pathlib import Path

from ..common import BROWSER_UA, OFFLINE, ROOT, http_get, item_ref, make_item, previous_items, today, clean

NAME = "cn_grants"
CURATED_PATH = ROOT / "curated" / "cn_grants.yaml"
STALE_DAYS = 21                 # 人工清單 as_of 超過這麼久就警告
MAX_REQUESTS = 10               # 每站請求上限（含列表與內頁）
TIMEOUT = 20
RETRIES = 1
MAX_AGE_NO_DEADLINE = 45        # 解析不出截止日時，公告超過這麼久就不收

ERRORS = []                     # 每次 fetch() 重置：各來源的失敗訊息（「來源：原因」）；非空代表這次是部分失敗
DROPPED = []                    # 每次 fetch() 重置：被丟掉的公告與原因（probe 腳本會印）

# ---- 標題篩選：要是 AI 相關、是徵集／申報類，且不是名單／結果／規劃／政策解讀 ----
AI_RX = re.compile(r"人工智能|(?<![A-Za-z])AI(?![a-z])|算力|大模型|模型券|语料|數據券|数据券|智能体|词元|具身智能|智能算力|生成式")
CALL_RX = re.compile(r"申报|征集|申请|奖励|补贴|补助|扶持|支持|揭榜|券")
NOT_CALL_RX = re.compile(r"公示|名单|拟|结果|立项|印发|规划|办法|解读|宣讲|成功举办|标准|征求意见|复核|通报|总结|培训|会议")


class _Client:
    """每站一個：請求數上限、請求間隔 0.4 秒（離線不 sleep）、timeout 20 秒、retries=1。"""

    def __init__(self, label):
        self.label, self.n = label, 0

    def left(self):
        return MAX_REQUESTS - self.n

    def get(self, url):
        if self.n >= MAX_REQUESTS:
            raise RuntimeError(f"{self.label} 單次請求數超過上限 {MAX_REQUESTS}")
        if self.n and not OFFLINE:
            time.sleep(0.4)
        self.n += 1
        return http_get(url, timeout=TIMEOUT, retries=RETRIES, headers={"User-Agent": BROWSER_UA})


# ---- 日期與金額解析 ----
_DATE = re.compile(r"(?:(\d{4})\s*[年.\-/]\s*)?(\d{1,2})\s*[月.\-/]\s*(\d{1,2})\s*[日号]?")
_LABEL = re.compile(r"申报(?:时间|期限|期间|日期)|(?:截止|报送|征集|受理|报名|申请|提交)(?:时间|期限)|截止日期(?!间)|截止日(?!期间)")
_RANGE_CTX = re.compile(r"申报|报名|申请|提交|受理|征集|登录|填报|报送")
_RANGE = re.compile(r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?\s*(?:至|到|—|－|~|～)\s*"
                    r"(?:(\d{4})\s*年\s*)?(?:(\d{1,2})\s*月\s*)?(\d{1,2})(?![\d年])\s*[日号]?")
_BY = re.compile(r"[于在]\s*(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?(?:\s*\d{1,2}[:：时]\d{0,2})?\s*(?:前|之前|止)")
_EXPIRE = re.compile(r"失效日期\]?\s*(\d{4})-(\d{2})-(\d{2})")
_BEFORE = re.compile(r"[^。，,；;\n]{0,6}?(?:前|止|截止)")
_AMT = re.compile(r"(?:最高|不超过|上限(?:为)?)[^，。；;\d]{0,10}?([\d,]+(?:\.\d+)?)\s*(亿|万)?\s*元")


def _mkdate(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


def extract_deadline(text, pub_year):
    """公告內文 → 申報截止日（YYYY-MM-DD）；找不到回 None（不猜）。
    兩種線索，取最晚的：(1) 申報時間／截止時間等標籤後面的日期區間或「X 前」；(2) 申報、登錄等字樣前導的「A 至 B」區間。"""
    cands = []
    for m in _LABEL.finditer(text):
        win = text[m.end(): m.end() + 120].split("。")[0]
        rm = _RANGE.search(win)
        if rm:
            sy, sm, sd, ey, em, ed = rm.groups()
            y = ey or sy or pub_year
            d = _mkdate(y, em or sm, ed)
            if d:
                cands.append(d)
                continue
        dm = _DATE.search(win)
        if dm and _BEFORE.match(win[dm.end():]):
            d = _mkdate(dm.group(1) or pub_year, dm.group(2), dm.group(3))
            if d:
                cands.append(d)
    for rm in _RANGE.finditer(text):
        if not _RANGE_CTX.search(text[max(0, rm.start() - 40): rm.end() + 20]):
            continue
        sy, sm, sd, ey, em, ed = rm.groups()
        d = _mkdate(ey or sy or pub_year, em or sm, ed)
        if d:
            cands.append(d)
    for bm in _BY.finditer(text):
        d = _mkdate(bm.group(1) or pub_year, bm.group(2), bm.group(3))
        if d:
            cands.append(d)
    em = _EXPIRE.search(text)            # 經信局政策文件頁的 [失效日期] 欄
    if em and _mkdate(*em.groups()):
        cands.append(_mkdate(*em.groups()))
    return max(cands).isoformat() if cands else None


def extract_amount(text):
    """內文中「最高／不超過／上限 … N 萬元」取最大值 → (顯示字串, 整數人民幣)；找不到 (None, None)。"""
    best = 0
    for m in _AMT.finditer(text):
        try:
            n = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        best = max(best, int(n * {"万": 10_000, "亿": 100_000_000}.get(m.group(2), 1)))
    if not best:
        return None, None
    return f"最高 ¥{best:,}", best


def _text(frag):
    frag = re.sub(r"<(script|style).*?</\1>", "", frag, flags=re.S | re.I)
    frag = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</tr>|</h\d>", "\n", frag, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "", frag)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t　]+", " ", ln).strip() for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _body(page_html):
    """內頁 → 純文字，截掉頁尾（附件腳本、網站聲明之後）。"""
    t = _text(page_html)
    for marker in ("相关人物", "网站声明", "网站地图", "主办单位", "版权所有"):
        i = t.find(marker)
        if i > 200:
            t = t[:i]
    return t


def _age_days(published, day):
    try:
        return (dt.date.fromisoformat(day) - dt.date.fromisoformat(published)).days
    except (TypeError, ValueError):
        return None


def _provider_from(title, body, default):
    m = re.search(r"信息来源[：:]\s*([^\n]{2,40})", body)
    if m:
        return clean(m.group(1), 80)
    m = re.match(r"^((?:北京|重庆|[^关于]{2,12}?)[^关于《]{0,30}?(?:局|委员会|办公室|管理委员会|委|办|中心|部))\s*(?:关于|印发)", clean(title) or "")
    return m.group(1) if m else default


def _title_ok(title):
    return bool(AI_RX.search(title) and CALL_RX.search(title) and not NOT_CALL_RX.search(title))


def _build(cli, ref, title, url, pub, site, site_tag, day, fetched_at):
    """一筆候選公告 → item；已截止或過舊回 None（記到 DROPPED）。內頁讀不到會 raise。"""
    body = _body(cli.get(url))
    pub_year = (pub or day)[:4]
    deadline = extract_deadline(body, pub_year)
    if deadline and deadline < day:
        DROPPED.append((f"已截止 {deadline}", title))
        return None
    if not deadline:
        age = _age_days(pub, day)
        if age is None or age > MAX_AGE_NO_DEADLINE:
            DROPPED.append((f"無截止日且公告已 {age} 天", title))
            return None
    value, cny = extract_amount(body)
    provider = _provider_from(title, body, site)
    desc = f"{site}上的官方公告，公告日 {pub}，" + (f"申報截止 {deadline}。" if deadline else "公告內文未寫明截止日。") \
        + "資格、金額與申報方式以公告及附件為準。"
    extra = {"kind": "grant", "license": "unknown", "published": pub, "amount_cny": cny,
             "deadline_unknown": None if deadline else True}
    return make_item(
        source=NAME, ref=ref, category="grant", title=title, provider=provider, url=url, description=desc,
        value=value, claim_deadline=deadline, region=["china"], tags=["cn-grants", "china-gov", site_tag],
        extra={k: v for k, v in extra.items() if v is not None}, fetched_at=fetched_at)


def _run(cli, cands, day, fetched_at):
    """cands: [(ref, title, url, pub)]；依剩餘請求額度逐筆讀內頁。"""
    out, cut = [], 0
    for ref, title, url, pub, site, tag in cands:
        if cli.left() <= 0:
            DROPPED.append(("本站請求額度用完", title))
            cut += 1
            kept = previous_items(NAME, lambda p, r=ref: item_ref(p) == r)   # 沒讀到內頁：沿用上一份同 ref 的項目
            out += kept[:1]
            continue
        it = _build(cli, ref, title, url, pub, site, tag, day, fetched_at)
        if it:
            out.append(it)
    if cut:
        ERRORS.append(f"{cands[0][5]}：請求額度用完，{cut} 筆沒讀內頁（有上一份的沿用）")
    return out


# ---- 自動來源 1：中國科技網（JSONP 列表）----
NCSTI_API = "https://www.ncsti.gov.cn/kw/notice/label?label=&pageIndex={page}&pageSize=10&source=&callback=cb"
NCSTI_PAGES = 4


def _auto_ncsti(fetched_at):
    cli, day = _Client("ncsti"), today()
    rows, seen = [], set()
    for p in range(1, NCSTI_PAGES + 1):
        raw = cli.get(NCSTI_API.format(page=p))
        try:
            d = json.loads(raw[raw.index("(") + 1: raw.rindex(")")])
            lst = d["resultList"]
        except (ValueError, KeyError) as e:
            raise RuntimeError(f"ncsti 列表第 {p} 頁不是預期的 JSONP（格式可能改了）：{e}")
        if not isinstance(lst, list):
            raise RuntimeError("ncsti resultList 不是清單")
        for r in lst:
            mid = str(r.get("MetaDataId") or "")
            title, url = clean(r.get("DocTitle")), r.get("DOCPUBURL")
            if not (mid and title and url) or mid in seen:
                continue
            seen.add(mid)
            pub = (r.get("DOCRELTIME") or "")[:10].replace(".", "-")
            rows.append((mid, title, url, pub))
        if not lst:
            break
    if not rows:
        raise RuntimeError("ncsti 沒有任何列（格式可能改了）")
    cands = []
    for mid, title, url, pub in rows:
        if _title_ok(title):
            cands.append((f"auto-ncsti-{mid}", title, url, pub, "中國科技網通知公告", "ncsti"))
        else:
            DROPPED.append(("標題不符", title))
    return _run(cli, cands, day, fetched_at)


# ---- 自動來源 2–4：政府網站的靜態列表頁（t{YYYYMMDD}_{id}.html）----
_ROW = re.compile(r'<a\s[^>]*?href="([^"]*?t(\d{8})_(\d+)\.html)"([^>]*)>(.*?)</a>', re.S)
_TITLE_ATTR = re.compile(r'title="([^"]+)"')


def _list_rows(page_html, base, label):
    rows = []
    for m in _ROW.finditer(page_html):
        href, ymd, rid, attrs, inner = m.groups()
        ta = _TITLE_ATTR.search(attrs)
        title = clean(html.unescape(ta.group(1))) if ta else clean(html.unescape(re.sub(r"<[^>]+>", "", inner)))
        title = re.sub(r"\s*\d{4}-\d{2}-\d{2}$", "", title or "")
        if not title or len(title) < 6:
            continue
        pub = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"
        rows.append((rid, title, urllib.parse.urljoin(base, href), pub))
    if not rows:
        raise RuntimeError(f"{label} 列表解析不到任何列（頁面格式可能改了）")
    return rows


def _gov_list_source(label, site, tag, list_urls, fetched_at):
    cli, day = _Client(label), today()
    rows, seen = [], set()
    for u in list_urls:
        for rid, title, url, pub in _list_rows(cli.get(u), u, label):
            if rid not in seen:
                seen.add(rid)
                rows.append((rid, title, url, pub))
    cands = []
    for rid, title, url, pub in rows:
        if _title_ok(title):
            cands.append((f"auto-{tag}-{rid}", title, url, pub, site, tag))
        else:
            DROPPED.append(("標題不符", title))
    return _run(cli, cands, day, fetched_at)


def _auto_kfqgw(fetched_at):
    return _gov_list_source("kfqgw", "北京經開區官網", "kfqgw",
                            ["https://kfqgw.beijing.gov.cn/zwgkkfq/2024zcwj/"], fetched_at)


def _auto_jxj(fetched_at):
    return _gov_list_source("jxj", "北京市經信局官網", "jxj",
                            ["https://jxj.beijing.gov.cn/jxdt/tzgg/", "https://jxj.beijing.gov.cn/zwgk/2024zcwj/"],
                            fetched_at)


def _auto_cqjxw(fetched_at):
    return _gov_list_source("cqjxw", "重慶市經信委官網", "cqjxw",
                            ["https://jjxxw.cq.gov.cn/zwgk_213/zcwj/qtwj/"], fetched_at)


AUTO_SOURCES = [("ncsti", _auto_ncsti), ("kfqgw", _auto_kfqgw), ("jxj", _auto_jxj), ("cqjxw", _auto_cqjxw)]


# ---- 人工清單 ----
def _warn(msg):
    print(f"[{NAME}] 警告：{msg}")


def _curated(fetched_at):
    """讀 curated/cn_grants.yaml → items。檔案讀不到或格式錯會 raise；單筆壞掉只略過並記 ERRORS。"""
    import yaml
    doc = yaml.safe_load(CURATED_PATH.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        raise RuntimeError("人工清單格式不對：頂層要有 as_of 與 items 清單")
    as_of = str(doc.get("as_of") or "")
    try:
        age = (dt.date.fromisoformat(today()) - dt.date.fromisoformat(as_of)).days
    except ValueError:
        raise RuntimeError(f"人工清單 as_of 不是 YYYY-MM-DD：{as_of!r}")
    if age > STALE_DAYS:
        _warn(f"人工清單已 {age} 天沒更新（as_of {as_of}）")
    day, out, seen = today(), [], set()
    for i, e in enumerate(doc["items"]):
        ref, title, url = (str(e.get(k) or "").strip() for k in ("ref", "title", "url")) if isinstance(e, dict) else ("", "", "")
        if not (ref and title and url):
            ERRORS.append(f"curated 第 {i + 1} 筆缺 ref／title／url，已略過")
            _warn(ERRORS[-1])
            continue
        if ref in seen:
            ERRORS.append(f"curated ref 重複：{ref}，已略過後者")
            _warn(ERRORS[-1])
            continue
        seen.add(ref)
        deadline = str(e["claim_deadline"]) if e.get("claim_deadline") else None
        if deadline and deadline < day:
            DROPPED.append((f"人工清單已截止 {deadline}", title))
            continue
        cny = e.get("amount_cny")
        extra = {"kind": "grant", "license": "unknown", "curated": True, "data_date": as_of,
                 "amount_cny": int(cny) if cny is not None else None, "confirmed": e.get("confirmed"),
                 "rolling": True if e.get("rolling") else None}
        out.append(make_item(
            source=NAME, ref=ref, category="grant", title=title, provider=e.get("provider"), url=url,
            description=clean(e.get("summary"), 200), value=e.get("value"), claim_deadline=deadline,
            eligibility=e.get("eligibility"), region=["china"], tags=["cn-grants", "curated"],
            extra={k: v for k, v in extra.items() if v is not None}, fetched_at=fetched_at))
    return out


def fetch(fetched_at):
    ERRORS.clear()
    DROPPED.clear()
    auto, auto_ok = [], 0
    for name, fn in AUTO_SOURCES:
        try:
            auto += fn(fetched_at)
            auto_ok += 1
        except Exception as e:  # noqa: BLE001  單一來源失敗不拖垮整體：沿用上一份屬於它的項目
            pfx = f"auto-{name}-"
            kept = previous_items(NAME, lambda it, p=pfx: item_ref(it).startswith(p))
            auto += kept
            ERRORS.append(f"{name}：{e}（沿用上一份 {len(kept)} 筆）")
            _warn(f"自動來源 {name} 失敗，沿用上一份 {len(kept)} 筆：{e}")
    curated, curated_ok = [], True
    try:
        curated = _curated(fetched_at)
    except Exception as e:  # noqa: BLE001
        curated_ok = False
        curated = previous_items(NAME, lambda it: bool((it.get("extra") or {}).get("curated")))
        ERRORS.append(f"curated：{e}（沿用上一份 {len(curated)} 筆）")
        _warn(f"人工清單讀取失敗，沿用上一份 {len(curated)} 筆：{e}")
    if not auto_ok and not curated_ok:
        raise RuntimeError("cn_grants：自動來源全部失敗且人工清單讀不到：" + "；".join(ERRORS))
    seen, out = set(), []
    for it in curated + auto:
        r = it["refs"][0]
        if r in seen:
            continue
        seen.add(r)
        out.append(it)
    return out
