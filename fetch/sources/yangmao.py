"""yangmao.ai 羊毛追蹤器（站方公開的 JSON Feed：/zh/deals/feed.json）：只存名稱、發布日、截止日、官方連結。
條款禁止自動抓取／轉載；使用者知情後決定收錄（ATTRIBUTION 標 tos_restricted、usage link-only），
邊界與禮貌規則見 fetch/restricted.py：robots.txt 1 個請求＋feed 1 個請求，間隔 >= 3 秒。
robots.txt 對 * 只擋 /api/auth/、/account/、?ref=、?utm_；feed 是站方自己 <link rel="alternate"> 公告的訂閱端點。
一律不讀不存 content_text（說明原文）、value_amount（額度說明）、tags、站方的 affiliate／來源欄位。
連結：優先用站方標的官方申請連結（_yangmao.signup_url）；沒有就用站方該筆頁面（feed 的 url）。sources[].url 永遠是站方頁面。
新鮮度：站方標「最後更新」若很舊，資料就不可靠（2026-12-09 實測 feed 最新一筆是 2026-06-24，已停更 5 個月）。
所以只收 date_modified／date_published 在 FRESH_DAYS 天內、或截止日還沒到的項目；站方停更時回 0 筆（ALLOW_EMPTY），
站方恢復更新後自動出現。要放寬就調 FRESH_DAYS。
站方整站都是 AI 主題，所以不再用 common.is_ai_related 篩標題（標題多半是產品名，例如「Gemini 2.5 Flash」，會被誤殺）。
這個 feed 只給最新 80 筆（只取最新 MAX_ITEMS 筆）：用 common.carry_window 讓掉出視窗的項目沿用最多 14 天，不標成消失；
但這次在 feed 裡看到、被篩掉（過期、超過 FRESH_DAYS）的 ref 不沿用（exclude_refs）。
官方申請連結去掉 utm_*、ref 查詢參數（站方 robots.txt 對這類網址 Disallow，我們也不輸出帶追蹤參數的連結）。
抓不到、格式不對 raise RuntimeError；robots／401／403／429／挑戰頁 raise Blocked（fetch.py 沿用上一份）。"""
import datetime as dt
import json
import urllib.parse

from ..common import carry_window, clean, make_item, parse_domain, to_date, today
from ..restricted import MAX_ITEMS, Blocked, Site  # noqa: F401

NAME = "yangmao"
BASE = "https://yangmao.ai"
FEED_PATH = "/zh/deals/feed.json"
FEED = BASE + FEED_PATH
FRESH_DAYS = 45


def parse_feed(text):
    d = json.loads(text)
    if not isinstance(d, dict) or not isinstance(d.get("items"), list):
        raise RuntimeError("yangmao feed 格式變了：缺 items")
    return d["items"]


def _provider(url):
    """官方連結的網域主名（openai.com → Openai），沒有就用站名。只是一行事實：這筆是誰家的。"""
    host = urllib.parse.urlsplit(url or "").netloc.lower().split(":")[0]
    dom = parse_domain(host)
    return (dom[0].title() if dom else None) or "yangmao.ai 收錄"


def strip_tracking(url):
    """去掉 utm_*、ref 查詢參數（其餘查詢參數與順序不動）。"""
    p = urllib.parse.urlsplit(url)
    keep = [kv for kv in p.query.split("&") if kv and not (
        kv.split("=", 1)[0].lower() == "ref" or kv.split("=", 1)[0].lower().startswith("utm_"))]
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, "&".join(keep), p.fragment))


def _ref(page):
    """站方頁面網址最後一段（slug）：跨天穩定、來源內唯一。"""
    return urllib.parse.urlsplit(page).path.rstrip("/").rsplit("/", 1)[-1]


def to_item(j, fetched_at, day=None):
    """feed 的一筆 → item；過期或不夠新鮮回 None。只用 url、title、date_published／date_modified、_yangmao.signup_url／ends_at。"""
    day = day or today()
    page, title = clean(j.get("url")), clean(j.get("title"))
    page = strip_tracking(page) if page else page
    if not page or not title or not _ref(page):
        raise RuntimeError(f"yangmao 項目缺少 url／title：{str(j)[:120]}")
    y = j.get("_yangmao") if isinstance(j.get("_yangmao"), dict) else {}
    published = to_date(j.get("date_published"))
    modified = to_date(j.get("date_modified")) or published
    ends = to_date(y.get("ends_at"))
    if ends and ends < day:
        return None
    t0 = dt.date.fromisoformat(day)
    newest = max(d for d in (published, modified) if d) if (published or modified) else None
    if not ends and (not newest or (t0 - dt.date.fromisoformat(newest)).days > FRESH_DAYS):
        return None
    official = clean(y.get("signup_url"))
    if official and not official.startswith(("http://", "https://")):
        official = None
    official = strip_tracking(official) if official else None
    return make_item(
        source=NAME, ref=_ref(page), category="credit", title=title, provider=_provider(official),
        url=official or page, src_url=page, fetched_at=fetched_at, claim_deadline=ends,
        region=["unknown"], tags=["free-tier"],
        extra={k: v for k, v in {"published": published, "deadline_kind": "end" if ends else None}.items() if v})


def fetch(fetched_at):
    site = Site(BASE)
    site.check_robots(FEED_PATH)
    items = parse_feed(site.get(FEED))
    if not items:
        raise RuntimeError("yangmao feed 0 筆：異常")
    out, seen, seen_refs = [], set(), set()
    for j in items:
        it = to_item(j, fetched_at)
        if isinstance(j, dict):
            seen_refs.add(_ref(clean(j.get("url")) or ""))
        if it and it["sources"][0]["ref"] not in seen:
            seen.add(it["sources"][0]["ref"])
            out.append(it)
    out.sort(key=lambda it: (it["extra"].get("published") or "", it["sources"][0]["ref"]), reverse=True)
    return carry_window(NAME, out[:MAX_ITEMS], max_total=MAX_ITEMS, exclude_refs=seen_refs)
