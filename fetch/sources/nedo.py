"""日本 NEDO（新エネルギー・産業技術総合開発機構）公募：官方公募一覧 nedo.go.jp/form/event.php?f=koubo.html（伺服器端渲染 HTML）。
抓法：分野=AI 的「公募」「予告」各取前幾頁；另外全分野「公募」「予告」最新幾頁，標題含 AI 關鍵字者也收。
每筆再開一次個別公募頁（/koubo/<id>.html）讀「公募期間」「対象者」「応募要件」「上限」。
claim_deadline＝公募期間的結束日（日本當地日期）；予告（尚未開始公募）沒有截止日 → None，extra.status="予告"。
轉載條款（https://www.nedo.go.jp/qinf/copyright.html）：須明示出處；商業目的轉載須先聯絡 NEDO → extra.license 照寫。
抓不到、格式不對 raise RuntimeError；正常但 0 筆回 []。
請求額度（MAX_REQUESTS）用完時不 raise：停止讀個別公募頁，剩下的候選（依截止日、公募 id 的穩定順序）沿用上一份快照同 ref 的項目，
沒有就只用列表資訊建立（公募中但列表沒有截止日的略過）；記進模組層級 ERRORS，fetch.py 會標 partial 並讓 status.json 升為 warn。"""
import datetime as dt
import html
import re
import time

from ..common import BROWSER_UA, OFFLINE, clean, http_get, item_ref, make_item, previous_items, today

NAME = "nedo"
BASE = "https://www.nedo.go.jp"
LIST_URL = BASE + "/form/event.php?f=koubo.html&p={page}&o=-date,pagetitle&state={state}{extra}"
STATE_OPEN, STATE_NOTICE = "10000174", "10000173"        # 公募、予告
CAT_AI = "&category=AI"
PROVIDER = "NEDO（日本新能源產業技術總合開發機構）"
MAX_ITEMS = 40
MAX_REQUESTS = 25
ERRORS = []                                                # 每次 fetch() 重置：部分失敗的訊息（「項目：原因」）
NOTICE_MAX_AGE_DAYS = 120                                  # 予告超過這麼久沒轉成公募就不收
LICENSE = "unknown"                                        # 官網：須明示出處、商業轉載須先聯絡 NEDO（未訂明確開放授權）

# 日文／英文 AI 關鍵字（common.is_ai_related 只認中英文）
AI_JA = re.compile(
    r"(?<![A-Za-z])(AI|A\.I\.|LLM|GPT|ML|GENIAC)(?![A-Za-z])|人工知能|生成AI|機械学習|深層学習|ディープラーニング|基盤モデル|"
    r"大規模言語モデル|フィジカルAI|マルチモーダル|artificial intelligence|machine learning|generative", re.I)

# (state, extra query, 頁數)：AI 分野取較多頁、全分野只看最新幾頁（再用標題關鍵字篩）
LIST_PLAN = [(STATE_OPEN, CAT_AI, 3), (STATE_NOTICE, CAT_AI, 1), (STATE_OPEN, "", 2), (STATE_NOTICE, "", 1)]

_ROW = re.compile(r"<tr>\s*(<td>.*?)</tr>", re.S)
_TD = re.compile(r"<td>(.*?)</td>", re.S)
_DATE_RANGE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*[～~〜]\s*(\d{4})年(\d{1,2})月(\d{1,2})日")
_DEADLINE_LINE = re.compile(r"応募期限[：:]\s*\n?\s*(\d{4}年\d{1,2}月\d{1,2}日[^\n]*)")
_MONEY = re.compile(r"((?:\d[\d,]*(?:\.\d+)?億)?(?:\d[\d,]*(?:\.\d+)?万)?(?:\d[\d,]*)?)円")


class _Client:
    def __init__(self):
        self.n = 0

    def left(self):
        return MAX_REQUESTS - self.n

    def get(self, url):
        if self.n >= MAX_REQUESTS:
            raise RuntimeError(f"NEDO 單次請求數超過上限 {MAX_REQUESTS}")
        if self.n and not OFFLINE:
            time.sleep(0.4)
        self.n += 1
        return http_get(url, headers={"User-Agent": BROWSER_UA})


def _txt(frag):
    return clean(html.unescape(re.sub(r"<[^>]+>", "", frag or "")).replace("​", ""))


def _ymd(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def _jp_date(s):
    m = re.search(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日", s or "")
    return _ymd(*m.groups()) if m else None


def parse_list(page_html):
    """列表頁 → [{id, path, title, field, state, posted, deadline, kind}]；表格不在或欄位對不上就 raise。"""
    i = page_html.find('id="koubo_result_table"')
    if i < 0:
        raise RuntimeError("NEDO 公募一覽：找不到結果表格（版面可能改了）")
    body = page_html[page_html.find("<tbody>", i):]
    rows = []
    for tr in _ROW.findall(body.split("</tbody>")[0]):
        tds = _TD.findall(tr)
        if len(tds) < 6:
            raise RuntimeError(f"NEDO 公募一覽：欄位數不對（{len(tds)}）")
        m = re.search(r'href="(/koubo/([A-Za-z0-9_]+)\.html)"', tds[2])
        if not m:
            continue
        rows.append({"path": m.group(1), "id": m.group(2), "title": _txt(tds[2]), "field": _txt(tds[1]),
                     "state": _txt(tds[3]), "posted": _jp_date(_txt(tds[0])),
                     "deadline": _jp_date(_txt(tds[4])), "kind": _txt(tds[5])})
    return rows


def _page_text(h):
    i = h.find("<h1")
    b = re.sub(r"<(script|style).*?</\1>", "", h[i if i >= 0 else 0:], flags=re.S | re.I)
    b = re.sub(r"<(br|/p|/tr|/li|/h\d|/dt|/dd|/div|/td|/th)[^>]*>", "\n", b, flags=re.I)
    b = html.unescape(re.sub(r"<[^>]+>", "", b)).replace("\xa0", " ").replace("​", "")
    lines = [re.sub(r"[ \t　]+", " ", ln).strip() for ln in b.splitlines()]
    return [ln for ln in lines if ln]


def _after_label(lines, label):
    """募集要項表：標籤獨立一行，值在下一行。"""
    for i, ln in enumerate(lines):
        if ln == label and i + 1 < len(lines):
            return lines[i + 1]
    return None


def parse_money(token):
    """'1億' / '3億5,000万' / '500万' / '50,000,000' → 整數日圓；解析不了 None。"""
    t = token.replace(",", "")
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)億)?(?:(\d+(?:\.\d+)?)万)?(\d+)?", t)
    if not m or not any(m.groups()):
        return None
    oku, man, rest = m.groups()
    return int(round(float(oku or 0) * 10**8 + float(man or 0) * 10**4 + float(rest or 0)))


def _amount(lines):
    """含「上限」且有「…円」的第一行 → (顯示字串, 整數日圓)。"""
    for ln in lines:
        if "上限" not in ln:
            continue
        for m in _MONEY.finditer(ln):
            n = parse_money(m.group(1))
            if n:
                per = "／件" if re.search(re.escape(m.group(0)) + r"\s*[／/]\s*件", ln) else ""
                return f"補助上限 ¥{n:,}{per}", n
    return None, None


def _requirements(lines):
    """『（2）応募要件』底下到下一個『（3）』或『【』前的幾行。"""
    for i, ln in enumerate(lines):
        if re.match(r"^[（(]\d+[）)]\s*応募要件", ln):
            out = []
            for nxt in lines[i + 1:]:
                if re.match(r"^[（(]\d+[）)]", nxt) or nxt.startswith("【"):
                    break
                out.append(nxt)
            return " ".join(out)
    return None


def _summary(lines):
    """『（1）概要』底下第一段文字。"""
    for i, ln in enumerate(lines):
        if re.match(r"^[（(]1[）)]\s*概要", ln):
            out = []
            for nxt in lines[i + 1:]:
                if re.match(r"^[（(]\d+[）)]", nxt) or nxt.startswith("【"):
                    break
                out.append(nxt)
            return " ".join(out)
    return None


def parse_detail(h):
    lines = _page_text(h)
    full = "\n".join(lines)
    period = None
    m = _DATE_RANGE.search(_after_label(lines, "公募期間") or "")
    if m:
        period = (_ymd(*m.groups()[:3]), _ymd(*m.groups()[3:]))
    dl = _DEADLINE_LINE.search(full)
    target = _after_label(lines, "対象者")
    req = _requirements(lines)
    elig = "対象者：" + target if target else None
    if req:
        elig = (elig + "。" if elig else "") + "応募要件：" + req
    if "Jグランツ" in full:
        elig = (elig + "。" if elig else "") + "応募はJグランツ経由（GビズIDが必要。NEDO公式のお知らせ）"
    value, amount = _amount(lines)
    theme = next((ln for ln in lines if re.match(r"^[（(][a-z]\d+[）)]", ln)), None)   # 例：（g14）記録レス介護…（委託）
    summary = _summary(lines)
    if theme:
        summary = f"開発テーマ：{theme}。{summary or ''}"
    return {"period": period, "deadline_text": clean(dl.group(1)) if dl else None, "target": target,
            "eligibility": clean(elig, 300), "value": value, "amount": amount, "biz_class": _after_label(lines, "事業分類"),
            "field": _after_label(lines, "技術・事業分野"), "summary": clean(summary, 300)}


NO_DETAIL = {"period": None, "deadline_text": None, "target": None, "eligibility": None, "value": None,
             "amount": None, "biz_class": None, "field": None, "summary": None}


def _item(r, d, deadline, fetched_at):
    """列表列 r＋個別公募頁 d（沒讀就傳 NO_DETAIL）→ item。"""
    notice = r["state"] == "予告"
    extra = {k: v for k, v in {
        "kind": "grant", "region_raw": "japan", "lang": "ja", "license": LICENSE,
        "status": r["state"], "nedo_field": d["field"] or r["field"], "business_class": d["biz_class"] or r["kind"],
        "target": d["target"], "amount": d["amount"], "currency": "JPY" if d["amount"] else None,
        "deadline_local": (f"{d['period'][0]}～{d['period'][1]}" if d["period"] else None) if not notice else None,
        "deadline_note": d["deadline_text"], "posted": r["posted"],
        "attribution": "出典：NEDO（https://www.nedo.go.jp/koubo/）",
        "list_only": True if d is NO_DETAIL else None,
    }.items() if v}
    return make_item(
        source=NAME, ref=r["id"], category="grant", title=r["title"], provider=PROVIDER,
        url=BASE + r["path"], fetched_at=fetched_at, value=d["value"],
        description=d["summary"] or r["title"], claim_deadline=None if notice else deadline,
        starts_at=d["period"][0] if d["period"] and not notice else None, region=["other"],
        tags=["nedo", "japan", "grant"] + (["upcoming"] if notice else []),
        eligibility=d["eligibility"], src_status=r["state"], extra=extra)


def fetch(fetched_at):
    ERRORS.clear()
    cli = _Client()
    day = today()
    rows, seen = [], set()
    for state, extra, pages in LIST_PLAN:
        for p in range(1, pages + 1):
            got = parse_list(cli.get(LIST_URL.format(page=p, state=state, extra=extra)))
            if not got:
                break
            for r in got:
                if r["id"] in seen:
                    continue
                seen.add(r["id"])
                rows.append(r)
            if len(got) < 10:
                break
    if not rows:
        raise RuntimeError("NEDO 公募一覽：一列都沒解析到")
    opened = {re.sub(r"^[A-Za-z]+\d?_", "", r["id"]) for r in rows if r["state"] == "公募"}   # 案號（100456）相同 = 同一案
    cutoff = (dt.date.fromisoformat(day) - dt.timedelta(days=NOTICE_MAX_AGE_DAYS)).isoformat()
    cands = []
    for r in rows:
        if not (r["field"] == "AI" or AI_JA.search(r["title"])):
            continue                                        # 不是 AI 分野、標題也沒有 AI 關鍵字
        if r["state"] == "公募":
            if r["deadline"] and r["deadline"] < day:
                continue
        elif r["state"] == "予告":
            if r["posted"] and r["posted"] < cutoff:
                continue
            if re.sub(r"^[A-Za-z]+\d?_", "", r["id"]) in opened:
                continue                                    # 已轉成正式公募，不重複收予告
        else:
            continue                                        # 決定（已選定實施者）
        cands.append(r)
    cands.sort(key=lambda r: (r["deadline"] or "9999-99-99", r["id"]))
    out, cut = [], []
    for r in cands:
        if cli.left() <= 0:                                 # 額度用完：不 raise，剩下的不讀個別公募頁
            cut.append(r)
            continue
        d = parse_detail(cli.get(BASE + r["path"]))
        deadline = d["period"][1] if d["period"] else r["deadline"]
        if r["state"] == "公募" and deadline and deadline < day:
            continue
        if r["state"] == "公募" and not deadline:
            raise RuntimeError(f"NEDO {r['id']}：公募中卻解析不出截止日")
        out.append(_item(r, d, deadline, fetched_at))
    for r in cut:
        prev = previous_items(NAME, lambda it, i=r["id"]: item_ref(it) == i)
        if prev:
            out.append(prev[0])                             # 沿用上一份同 ref 的項目
        elif r["state"] != "公募" or r["deadline"]:         # 公募沒有截止日就不建（資料不全）
            out.append(_item(r, NO_DETAIL, r["deadline"], fetched_at))
    if cut:
        ERRORS.append(f"公募頁：請求額度 {MAX_REQUESTS} 用完，{len(cut)} 筆候選沒讀個別頁（沿用上一份或只用列表資訊）")
    out.sort(key=lambda it: (it["claim_deadline"] or "9999-99-99", it["refs"][0]))
    return out[:MAX_ITEMS]
