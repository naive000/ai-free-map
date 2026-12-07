"""Zindi（資料科學／AI 競賽平台，非洲為主、多數全球開放）：官方 JSON API api.zindi.world（免 key）。
只收進行中、kind=competition、reward_type=prize 的正式比賽；points 類（積分、練習賽）、封閉賽（is_access_restricted／
secret_code_required／sealed）、cohort 課程一律不收。claim_deadline 用 API 的 end_time（Zindi 以 UTC 計，不換算台灣時區）。
抓不到、格式不對 raise RuntimeError；正常但 0 筆回 []。
請求額度（MAX_REQUESTS）用完時不 raise：停止讀詳細頁，剩下的比賽（依截止日、id 的穩定順序）沿用上一份快照同 ref 的項目，
沒有就只用列表資訊建立；記進模組層級 ERRORS，fetch.py 會標 partial 並讓 status.json 升為 warn。"""
import re
import time

from ..common import BROWSER_UA, OFFLINE, clean, get_json, item_ref, make_item, previous_items, today

NAME = "zindi"
API = "https://api.zindi.world/v1/competitions"
LIST_URL = API + "?per_page=30"
SITE = "https://zindi.world/competitions/"
PROVIDER = "Zindi"
MAX_ITEMS = 40
MAX_REQUESTS = 25                       # 1 次列表 + 每場一次詳細頁
ERRORS = []                             # 每次 fetch() 重置：部分失敗的訊息（「項目：原因」）

_AMT = re.compile(r"(\d[\d\s,.  ]*\d|\d)\s*(USD|EUR|GBP|CHF|ZAR|XOF|KES|NGN)\b")
_SYMBOL = {"USD": "US$", "EUR": "€", "GBP": "£"}
_WHO = re.compile(r"^\s*Who can compete\s*:\s*(.+)$", re.I | re.M)


class _Client:
    def __init__(self):
        self.n = 0

    def left(self):
        return MAX_REQUESTS - self.n

    def get_json(self, url):
        if self.n >= MAX_REQUESTS:
            raise RuntimeError(f"Zindi 單次請求數超過上限 {MAX_REQUESTS}")
        if self.n and not OFFLINE:
            time.sleep(0.4)
        self.n += 1
        return get_json(url, headers={"User-Agent": BROWSER_UA})


def _end_date(ts):
    """'2026-12-13T23:59:00.000Z' → '2026-12-13'（Zindi 的 UTC 日期，不換算時區）。"""
    m = re.match(r"(\d{4}-\d{2}-\d{2})", ts or "")
    return m.group(1) if m else None


def _reward(raw):
    """'$10 000 USD' → (顯示字串, 整數金額, 幣別)；認不出幣別但有文字時回 (原文, None, None)。"""
    raw = clean(raw)
    if not raw or re.match(r"^(to be awarded|tbd|n/?a|none)\b", raw, re.I):
        return None, None, None
    m = _AMT.search(raw)
    if not m:
        return "獎勵 " + raw, None, None
    amount = int(re.sub(r"[^\d]", "", m.group(1)))
    cur = m.group(2)
    sym = _SYMBOL.get(cur)
    text = f"獎金 {sym}{amount:,}" if sym else f"獎金 {cur} {amount:,}"
    return text, amount, cur


def _page_text(detail, url_title="description"):
    for p in detail.get("pages") or []:
        if p.get("url_title") == url_title:
            h = re.sub(r"<(script|style).*?</\1>", "", p.get("content_html") or "", flags=re.S | re.I)
            h = re.sub(r"<[^>]+>", " ", h)
            h = re.sub(r"&nbsp;|&#160;", " ", h)
            return clean(h)
    return None


def _eligibility(detail):
    rules = detail.get("rules") or {}
    m = _WHO.search(rules.get("content_text") or "")
    return clean(m.group(1), 300) if m else None


def _item(c, d, deadline, fetched_at):
    """列表列 c＋詳細頁 d（沒讀就傳 None，只用列表資訊）→ item。"""
    d = d or {}
    value, amount, cur = _reward(c.get("reward"))
    subtitle = clean(d.get("subtitle"))
    body = _page_text(d) if d else None
    desc = clean(" ".join(x for x in (subtitle, body) if x), 300)
    industry = d.get("industry") or []
    url = SITE + c["id"]
    return make_item(
        source=NAME, ref=c["id"], category="hackathon", title=c["title"], provider=PROVIDER, url=url,
        fetched_at=fetched_at, value=value, description=desc, claim_deadline=deadline,
        starts_at=_end_date(c.get("start_time")), ends_at=_end_date(c.get("end_time")),
        region=["global"], mode="online", signup=True,
        tags=["zindi"] + [t.lower() for t in industry],
        prize_usd=amount if cur == "USD" else None,
        eligibility=_eligibility(d) if d else None,
        extra={k: v for k, v in {
            "kind": "contest", "region_raw": "global", "lang": "en", "license": "unknown",
            "amount": amount, "currency": cur, "reward_raw": c.get("reward"),
            "deadline_local": c.get("entries_close_at") or c.get("end_time"),
            "deadline_tz": "UTC", "organization": c.get("organization"),
            "participants": c.get("participations_count"),
            "list_only": True if not d else None,
        }.items() if v is not None},
    )


def fetch(fetched_at):
    ERRORS.clear()
    cli = _Client()
    lst = cli.get_json(LIST_URL)
    rows = lst.get("data") if isinstance(lst, dict) else None
    if not isinstance(rows, list) or not isinstance(lst.get("meta"), dict):
        raise RuntimeError("Zindi API 回應不是預期格式（缺 data／meta）")
    if lst["meta"].get("open_count", 0) > len(rows):
        raise RuntimeError(f"Zindi 進行中比賽 {lst['meta'].get('open_count')} 場，超過單頁 {len(rows)}；請調高 per_page")
    day = today()
    cands = []
    for c in rows:
        if not c.get("id") or not c.get("title"):
            raise RuntimeError(f"Zindi 列表項目缺 id／title：{str(c)[:120]}")
        if not c.get("open") or c.get("kind") != "competition" or c.get("reward_type") != "prize":
            continue                                        # 已結束、非正式比賽、積分／練習賽
        if c.get("is_access_restricted") or c.get("secret_code_required") or c.get("sealed") or c.get("cohort"):
            continue                                        # 限定對象、需邀請碼、封閉賽、課程梯次
        cands.append(c)
    cands.sort(key=lambda c: (_end_date(c.get("entries_close_at") or c.get("end_time")) or "9999", c["id"]))
    out, cut = [], []
    for c in cands:
        deadline = _end_date(c.get("entries_close_at") or c.get("end_time"))
        if deadline and deadline < day:
            continue
        if cli.left() <= 0:                                 # 額度用完：不 raise，剩下的不讀詳細頁
            cut.append((c, deadline))
            continue
        d = cli.get_json(f"{API}/{c['id']}").get("data")
        if not isinstance(d, dict):
            raise RuntimeError(f"Zindi 詳細頁格式不對：{c['id']}")
        out.append(_item(c, d, deadline, fetched_at))
    for c, deadline in cut:
        prev = previous_items(NAME, lambda it, i=c["id"]: item_ref(it) == i)
        out.append(prev[0] if prev else _item(c, None, deadline, fetched_at))
    if cut:
        ERRORS.append(f"詳細頁：請求額度 {MAX_REQUESTS} 用完，{len(cut)} 場比賽沒讀詳細頁（沿用上一份或只用列表資訊）")
    out.sort(key=lambda it: (it["claim_deadline"] or "9999", it["refs"][0]))
    return out[:MAX_ITEMS]
