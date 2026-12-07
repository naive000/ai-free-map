"""青年職訓資源網（ttms.etraining.gov.tw）：產業新尖兵課程＝勞動部培訓補助。只收課名 AI 相關、報名未截止的班。

做法（2026-12-08 實測）：
- GET 預設列表只含「今天起 10 天內開訓」的班，會漏掉較晚開訓的 AI 班 → 改用 POST，帶完整表單欄位
  （開訓日期窗放寬、只勾「目前可錄訓課程」＝報名中），不帶關鍵字（伺服端關鍵字只比對子字串、會漏掉「生成式」「人工智慧」），
  課名再用 is_ai_related 在本機過濾。只帶 Form.Keyword 而不帶其他欄位會讓狀態過濾失效、回一堆 109 年舊班。
- 換頁：POST p=N（頁面底部分頁表單的欄位；每頁 10 筆，PageSize 參數無效）。
- 詳頁（/YipClassApply/Detail?UUID=…）只讀白名單欄位：報名日期、訓練費用、訓練時數、分署別。
  聯絡人／電話／電子郵件欄位一律不讀（解析時只取白名單 dt）。
- value／eligibility 來自站內計畫簡介頁（/ePlaninfo/Index16?type=7）的原文，抓不到對應文字就留 None。
  勞動部新聞稿提到的每月 8,000 學習獎勵金，站內頁面找不到對應文字，所以不寫。
抓不到、表單欄位消失、解析不出表格都 raise RuntimeError。"""
import datetime as dt
import re
import time

from ..common import (BROWSER_UA, OFFLINE, clean, http_get, is_ai_related, make_item, parse_tw_date, post_form,
                      today)

NAME = "ttms"
BASE = "https://ttms.etraining.gov.tw"
LIST_URL = BASE + "/eYVTR/YipClassApply"
DETAIL_URL = BASE + "/eYVTR/YipClassApply/Detail?UUID={uuid}"
PLAN_URL = BASE + "/eYVTR/ePlaninfo/Index16?type=7"
MAX_PAGES = 10
MAX_REQUESTS = 30           # 單次執行請求上限：列表頁 + 計畫頁 1 + 詳頁；詳頁額度用完的班不再讀詳頁（報名截止日留 None）
WINDOW_BACK_DAYS = 30       # 開訓日窗：往前 30 天（已開訓但仍可報名的班）
WINDOW_AHEAD_DAYS = 365
HDR = {"User-Agent": BROWSER_UA}
DETAIL_KEYS = ("報名日期", "訓練費用", "訓練時數", "分署別")      # 白名單；聯絡人／電話／電子郵件不在內
PAGE_FIELDS_NEEDED = ("Form.STDATE", "Form.FTDATE", "Form.Keyword", "Form.ClassStatus")

_ROW = re.compile(r'<tr>\s*<td data-label="序號">.*?</tr>', re.S)
_DL = re.compile(r"<dt>\s*(.*?)\s*</dt>\s*<dd[^>]*>(.*?)</dd>", re.S)


def _pause():
    if not OFFLINE:
        time.sleep(0.4)


def _slash(d):
    return d.strftime("%Y/%m/%d")


def _tw_slash(d):
    return f"{d.year - 1911}/{d.month:02d}/{d.day:02d}"


def _window(day):
    d = dt.date.fromisoformat(day)
    return d - dt.timedelta(days=WINDOW_BACK_DAYS), d + dt.timedelta(days=WINDOW_AHEAD_DAYS)


def _form_fields(day):
    s, e = _window(day)
    return {"Form.STDATE_TW": _tw_slash(s), "Form.STDATE": _slash(s),
            "Form.FTDATE_TW": _tw_slash(e), "Form.FTDATE": _slash(e),
            "Form.Keyword": "", "Form.CourseCategory": "", "Form.Region": "",
            "Form.ClassStatus": "1"}                      # 1＝目前可錄訓課程（報名中）


def _pager(day):
    s, e = _window(day)
    return {"PagingInfo.PageSize": "10", "ClassStatus": "1", "STDATE": _slash(s), "FTDATE": _slash(e),
            "IsContainsOverEnter": "N"}


def _parse_list(html):
    """列表頁 → (rows, 總筆數, 總頁數)。rows 欄位：uuid、title、provider、location、period。"""
    m_total = re.search(r"共(\d+)筆", html)
    m_pages = re.search(r'data-total-pages="(\d+)"', html)
    if not (m_total and m_pages) or "course-table" not in html:
        raise RuntimeError("ttms 列表頁格式變了：找不到結果表格或筆數／頁數")
    rows = []
    for r in _ROW.findall(html):
        cells = dict(re.findall(r'<td data-label="([^"]*)">(.*?)</td>', r, re.S))
        a = re.search(r'UUID=([0-9A-Fa-f]{32})"[^>]*>([^<]*)', r)
        if not a:
            raise RuntimeError("ttms 列表列沒有課程 UUID：格式變了")
        rows.append({"uuid": a.group(1).upper(), "title": clean(a.group(2)),
                     "provider": clean(cells.get("訓練單位")), "location": clean(cells.get("上課地點")),
                     "period": clean(cells.get("訓練起迄日"))})
    return rows, int(m_total.group(1)), int(m_pages.group(1))


def _list_all(day):
    html = post_form(LIST_URL, _form_fields(day), headers=HDR)
    for f in PAGE_FIELDS_NEEDED:
        if f"name=\"{f}\"" not in html:
            raise RuntimeError(f"ttms 表單欄位消失：{f}（網站改版？）")
    rows, total, pages = _parse_list(html)
    for p in range(2, min(pages, MAX_PAGES) + 1):
        _pause()
        more, _, _ = _parse_list(post_form(LIST_URL, {**_pager(day), "p": str(p)}, headers=HDR))
        rows += more
    seen, out = set(), []
    for r in rows:                                         # 列表偶爾同一班出現兩列
        if r["uuid"] not in seen:
            seen.add(r["uuid"])
            out.append(r)
    return out, total, pages


def _detail(uuid):
    """詳頁白名單欄位 → dict；格式不對 raise。"""
    html = http_get(DETAIL_URL.format(uuid=uuid), headers=HDR)
    got = {}
    for k, v in _DL.findall(html):
        k = clean(k)
        if k in DETAIL_KEYS:
            got[k] = clean(v)
    if "報名日期" not in got:
        raise RuntimeError(f"ttms 詳頁沒有「報名日期」欄位：{uuid}")
    return got


def _signup_deadline(text):
    """「115/07/01 ～ 115/12/16 （…）」→ 迄日 YYYY-MM-DD；沒有第二個日期回 None。"""
    parts = re.split(r"[～~]", text or "", maxsplit=1)
    return parse_tw_date(parts[1]) if len(parts) == 2 else None


def _period(text):
    parts = re.split(r"[～~]", text or "", maxsplit=1)
    if len(parts) == 2:
        return parse_tw_date(parts[0]), parse_tw_date(parts[1])
    return parse_tw_date(text), None


def _plan_terms():
    """從計畫簡介頁取 value／eligibility 原文依據；對應文字不存在就回 None。"""
    try:
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style).*?</\1>", "", http_get(PLAN_URL, headers=HDR),
                                                              flags=re.S)))
    except RuntimeError:
        return None, None
    value = eligibility = None
    if re.search(r"每人最高新臺幣\s*10\s*萬元", t) and re.search(r"自付額\s*1\s*萬元", t):
        value = "訓練費最高補助 NT$10 萬，學員先自付 NT$1 萬"
    if re.search(r"年滿\s*15\s*歲至\s*29\s*歲之本國籍失業或待業青年", t):
        eligibility = "15–29 歲本國籍失業或待業青年"
        if "參加本計畫以一次為限" in t:
            eligibility += "；每人限參加一次"
    return value, eligibility


def fetch(fetched_at):
    day = today()
    rows, total, pages = _list_all(day)
    ai_rows = [r for r in rows if is_ai_related(r["title"])]
    detail_budget = max(0, MAX_REQUESTS - min(pages, MAX_PAGES) - 1)
    value, eligibility = (None, None) if not ai_rows else _plan_terms()
    out = []
    for i, r in enumerate(ai_rows):
        d = {}
        if i < detail_budget:
            _pause()
            d = _detail(r["uuid"])
        deadline = _signup_deadline(d.get("報名日期"))
        if deadline and deadline < day:
            continue                                       # 報名已截止（列表仍標「可錄訓」）
        starts, ends = _period(r["period"])
        extra = {"kind": "training", "license": "gov-open", "class_starts": starts,
                 "fee": d.get("訓練費用"), "hours": d.get("訓練時數"), "branch": d.get("分署別"),
                 "signup_window": d.get("報名日期")}
        out.append(make_item(
            source=NAME, ref=r["uuid"], category="grant", title=r["title"], provider=r["provider"],
            url=DETAIL_URL.format(uuid=r["uuid"]), fetched_at=fetched_at,
            value=value, eligibility=eligibility, claim_deadline=deadline, starts_at=starts, ends_at=ends,
            region=["taiwan"], location=r["location"], tags=["training", "taiwan-gov"],
            extra={k: v for k, v in extra.items() if v}))
    return out
