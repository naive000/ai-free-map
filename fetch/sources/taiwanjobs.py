"""台灣就業通職缺（勞動部勞動力發展署，政府開放資料；授權「政府資料開放授權條款-第1版」，可商用、需標示來源）。
API：free.taiwanjobs.gov.tw/webservice_taipei/Webservice.ashx（XML，單次最多 1000 筆；沒有關鍵字參數）。
實測（2026-12-08）：
- 這個端點是台北市為主的職缺（約 2.7k 筆）；`zipno` 是郵遞區號（只能切地區，不能拿到「更多」全國職缺）。
- `jobno` 是職務大類別代碼的前綴（08＝資訊／軟體／系統、07＝工程／研發／生技、21＝行銷／企劃／專案、14＝教育／學術／研究…）。
  不帶參數只回 1000 筆（約 1/3，且偏餐飲），所以改成依與 AI 相關的幾個大類別各查一次，合併去重後再用職務名稱過濾。
- 標籤名稱含全形括號（例如 `<OCCU_DESC（職務名稱）>`），不是合法 XML 名稱，所以用 regex 解析，不用 ElementTree。
- 只讀職務名稱、公司、地點、截止日、薪資、連結、更新日；工作內容（JOB_DETAIL）是雇主自由文字、可能夾帶聯絡方式，不讀。
滑動視窗：上一份快照有、這次掉出前 60 筆的職缺沿用最多 14 天（common.carry_window，輸出總數上限 120）。
抓不到或格式不對一律 raise RuntimeError。"""
import re
import time

from ..common import BROWSER_UA, OFFLINE, carry_window, clean, http_get, is_ai_related, make_item, today

NAME = "taiwanjobs"
URL = "https://free.taiwanjobs.gov.tw/webservice_taipei/Webservice.ashx"
CATEGORIES = ["08", "07", "21", "14", "17", "01"]      # 最多 6 次請求
COUNT = 1000
LIMIT = 60
HDR = {"User-Agent": BROWSER_UA}

_DATA = re.compile(r"<Data>(.*?)</Data>", re.S)


def _pause():
    if not OFFLINE:
        time.sleep(0.4)


def _field(rec, name):
    m = re.search(r"<%s（[^>]*）><!\[CDATA\[(.*?)\]\]>" % name, rec, re.S)
    return clean(m.group(1)) if m else None


def _ymd(s):
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", s or "")
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def _num(s):
    return int(s) if s and s.isdigit() else None


def _salary(rec):
    """核薪方式＋薪資範圍 → 「月薪 NT$40,000–60,000」；面議／依學經歷核薪沒有數字就回 None。"""
    kind = _field(rec, "SALARYCD") or ""
    lo, hi = _num(_field(rec, "NT_L")), _num(_field(rec, "NT_U"))
    if not lo and not hi:
        return None
    label = {"部分工時(月薪)": "部分工時月薪"}.get(kind, kind) if kind else "薪資"
    if "核薪" in label or "面議" in label:
        label = "薪資"
    if lo and hi and lo != hi:
        return f"{label} NT${lo:,}–{hi:,}"
    if lo and hi:
        return f"{label} NT${lo:,}"
    return f"{label} NT${lo:,} 起" if lo else f"{label} NT${hi:,} 以下"


def _ref(url):
    m = re.search(r"HIRE_ID=(\d+)", url or "")
    return m.group(1) if m else None


def _load(jobno):
    xml = http_get(f"{URL}?jobno={jobno}&count={COUNT}", headers=HDR)
    if "<DataList" not in xml:
        raise RuntimeError(f"台灣就業通回應不是預期的 XML（jobno={jobno}）")
    recs = _DATA.findall(xml)
    if recs and not _field(recs[0], "OCCU_DESC"):
        raise RuntimeError("台灣就業通欄位名稱變了：找不到 OCCU_DESC（職務名稱）")
    return recs


def fetch(fetched_at):
    day, seen, cands, total = today(), set(), [], 0
    for i, cat in enumerate(CATEGORIES):
        if i:
            _pause()
        recs = _load(cat)
        total += len(recs)
        for rec in recs:
            url = _field(rec, "URL_QUERY")
            ref = _ref(url)
            title = _field(rec, "OCCU_DESC")
            if not ref or not title:
                continue
            if ref in seen:
                continue
            seen.add(ref)
            if not is_ai_related(title):
                continue
            stop = _ymd(_field(rec, "STOP_DATE"))
            if stop and stop < day:
                continue                                   # 已過應徵截止日
            cands.append((_ymd(_field(rec, "TRANDATE")) or "", ref, stop, title, rec, url))
    if total == 0:
        raise RuntimeError("台灣就業通所有類別都回 0 筆：API 異常")
    cands.sort(key=lambda c: (c[0], c[1]), reverse=True)   # 更新日新到舊
    out = []
    for published, ref, stop, title, rec, url in cands[:LIMIT]:
        out.append(make_item(
            source=NAME, ref=ref, category="grant", title=title, provider=_field(rec, "COMPNAME"),
            url=url, fetched_at=fetched_at, value=_salary(rec), claim_deadline=stop,
            region=["taiwan"], location=_field(rec, "CITYNAME"), tags=["job", "taiwan-gov"],
            extra={k: v for k, v in {"kind": "job", "published": published or None,
                                     "license": "OGDL-TW-1.0"}.items() if v}))
    return carry_window(NAME, out)      # 只是排序掉出前 60 筆的職缺沿用最多 14 天，不標成消失
