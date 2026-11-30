"""Grants.gov：美國聯邦補助（免 key 的 search2）。三個關鍵字各查一次，合併去重。"""
import datetime as dt
import re

from ..common import post_json, make_item, today, clean

NAME = "grants_gov"
URL = "https://api.grants.gov/v1/api/search2"
KEYWORDS = ["artificial intelligence", "machine learning", "AI"]
ROWS = 100
MAX_PAGES = 3          # 每個關鍵字最多 300 筆
VALUE_FALLBACK = "美國聯邦補助（金額見公告）"
# 全文搜尋「AI」會命中大量無關公告（實測 274 筆只有 8 筆相關），所以標題必須含 AI 相關詞
TITLE_RX = re.compile(r"\b(artificial intelligence|machine learning|deep learning|AI|AI-\w+|LLMs?|large language|"
                      r"neural|data science|informatics|computing|computer vision|autonomy|autonomous|robotics?)\b")


def _date(s):
    """MM/DD/YYYY → YYYY-MM-DD；空字串或格式不對回 None。"""
    try:
        return dt.datetime.strptime((s or "").strip(), "%m/%d/%Y").date().isoformat()
    except ValueError:
        return None


def _search(keyword):
    hits, start = [], 0
    for _ in range(MAX_PAGES):
        d = post_json(URL, {"keyword": keyword, "oppStatuses": "forecasted|posted", "rows": ROWS,
                            "startRecordNum": start})
        if d.get("errorcode") not in (0, None):
            raise RuntimeError(f"Grants.gov 回報錯誤：{d.get('msg')}")
        data = d.get("data") or {}
        page = data.get("oppHits") or []
        hits += page
        start += len(page)
        if not page or start >= (data.get("hitCount") or 0):
            break
    return hits


def fetch(fetched_at):
    seen, day, out = set(), today(), []
    for kw in KEYWORDS:
        for h in _search(kw):
            oid = str(h.get("id") or "")
            if not oid or oid in seen:
                continue
            seen.add(oid)
            if not TITLE_RX.search(h.get("title") or ""):
                continue
            close = _date(h.get("closeDate"))
            if close and close < day:
                continue                                   # 已截止
            forecast = h.get("oppStatus") == "forecasted"
            it = make_item(
                source=NAME, ref=oid, category="grant",
                title=h.get("title"), provider=clean(h.get("agency")) or h.get("agencyCode") or "US Federal",
                url=f"https://www.grants.gov/search-results-detail/{oid}",
                value=VALUE_FALLBACK, claim_deadline=close, starts_at=_date(h.get("openDate")),
                region=["us"], mode=None,
                tags=["grants.gov", "us-federal"] + (["forecasted"] if forecast else []),
                src_status=h.get("oppStatus"),
                extra={k: v for k, v in {"agency_code": h.get("agencyCode"), "number": h.get("number"),
                                          "doc_type": h.get("docType"), "cfda": h.get("cfdaList"),
                                          "opp_status": h.get("oppStatus")}.items() if v},
                fetched_at=fetched_at,
            )
            it["value"] = VALUE_FALLBACK        # make_item 的 short_value 會砍掉全形括號後面的字，這裡直接覆寫
            out.append(it)
    return out
