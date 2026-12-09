"""CompeteHub 賽事通（competehub.dev）列表頁：只存名稱、截止日、主辦平台、地點、連結。
條款禁止未授權複製、robots.txt 的 Content-Signal 為 search=yes,ai-train=no,use=reference；使用者知情後決定收錄
（ATTRIBUTION 標 tos_restricted、usage link-only），邊界與禮貌規則見 fetch/restricted.py：
robots.txt 1 個請求＋列表頁最多 PAGES 頁，合計 <= 3、間隔 >= 3 秒；不打詳情頁，所以沒有發布日。
資料來源是列表頁 SSR 內嵌的 Next.js 資料（self.__next_f.push）裡的 "competition" 物件，只讀 id、title、timeLeft、
displayCategory、source、displayCity、tags；description／prize／participants 一律不讀不存。
截止日：站方只給相對字串。「N 天後截止」「明天截止」「今天截止」換成日期（extra.deadline_kind="approx"，日誌精度）；
「N 個月／週後」精度不夠，不填截止日。
篩選：標題＋分類標籤（common.is_ai_related）；DEVPOST、ZINDI 來源的賽事我們已有原生轉接器，這裡略過避免重複。
排序：預設排序（不帶 sort 參數）順序不固定，所以用 common.carry_window 讓掉出前 N 頁的賽事沿用最多 14 天，不標成消失。
抓不到、格式不對 raise RuntimeError；robots／401／403／429／挑戰頁 raise Blocked（fetch.py 沿用上一份）。"""
import datetime as dt
import json
import re

from ..common import carry_window, clean, is_ai_related, make_item, today
from ..restricted import MAX_ITEMS, Blocked, Site  # noqa: F401  （Blocked 讓呼叫端能 except）

NAME = "competehub"
BASE = "https://www.competehub.dev"
LIST = BASE + "/zh/competitions"
PAGES = 2                         # robots.txt 1 個請求＋2 頁 = 3，不超過上限
SKIP_ORIGINS = {"DEVPOST", "ZINDI"}         # 已有原生轉接器的平台
ORIGIN_NAME = {"LUMA": "Luma", "DEVFOLIO": "Devfolio", "UNSTOP": "Unstop", "KAGGLE": "Kaggle", "DORAHACKS": "DoraHacks",
               "HACKEREARTH": "HackerEarth", "MLH": "MLH", "TAIKAI": "TAIKAI"}

_PUSH = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
_COMP = re.compile(r'"competition":(?=\{"id":)')


def flight_text(html):
    """HTML 內所有 self.__next_f.push([1,"…"]) 的字串解開後串起來。"""
    return "".join(json.loads('"' + m + '"') for m in _PUSH.findall(html))


def parse_page(html):
    """列表頁 HTML → [competition dict]（依出現順序、id 去重）。找不到任何一筆 raise RuntimeError。"""
    text = flight_text(html)
    dec, out, seen = json.JSONDecoder(), [], set()
    for m in _COMP.finditer(text):
        try:
            obj, _ = dec.raw_decode(text, m.end())
        except ValueError as e:
            raise RuntimeError(f"CompeteHub 列表資料解析失敗：{e}") from None
        if not isinstance(obj, dict) or not obj.get("id") or not obj.get("title"):
            raise RuntimeError(f"CompeteHub 賽事缺少 id／title：{str(obj)[:120]}")
        if obj["id"] not in seen:
            seen.add(obj["id"])
            out.append(obj)
    if not out:
        raise RuntimeError("CompeteHub 列表頁找不到任何賽事：頁面格式變了")
    return out


_DAYS = re.compile(r"^\s*(\d+)\s*天[后後]截止")


def deadline_of(time_left, day=None):
    """「N 天后截止」「明天截止」「今天截止」→ YYYY-MM-DD；其他（個月、週、已截止、空）回 None。"""
    s = (time_left or "").strip()
    base = dt.date.fromisoformat(day or today())
    if s.startswith("今天截止") or s.startswith("今日截止"):
        n = 0
    elif s.startswith("明天截止"):
        n = 1
    else:
        m = _DAYS.match(s)
        if not m:
            return None
        n = int(m.group(1))
    return (base + dt.timedelta(days=n)).isoformat()


def to_item(c, fetched_at):
    """competition dict → item；不要的來源或非 AI 回 None。只用 id、title、timeLeft、displayCategory、source、displayCity、tags。"""
    origin = str(c.get("source") or "").strip().upper()
    if origin in SKIP_ORIGINS:
        return None
    title = clean(c["title"])
    tags = [clean(t) for t in (c.get("tags") or []) if isinstance(t, str)]
    cat = clean(c.get("displayCategory"))
    if not is_ai_related(title, cat, *tags):
        return None
    city = clean(c.get("displayCity"))
    online = bool(city and city in ("线上", "線上", "Online", "online"))
    deadline = deadline_of(c.get("timeLeft"))
    extra = {"kind": "contest", "platform": origin.lower() or None, "deadline_kind": "approx" if deadline else None}
    return make_item(
        source=NAME, ref=c["id"], category="hackathon", title=title,
        provider=ORIGIN_NAME.get(origin) or origin.title() or "CompeteHub",
        url=f"{LIST}/{c['id']}", fetched_at=fetched_at, claim_deadline=deadline,
        region=["global"] if online else ["unknown"], mode="online" if online else ("offline" if city else None),
        location=None if online else city, tags=["contest"],
        extra={k: v for k, v in extra.items() if v})


def fetch(fetched_at):
    site = Site(BASE)
    site.check_robots("/zh/competitions", f"/zh/competitions?page={PAGES}")
    out, seen = [], set()
    for n in range(1, PAGES + 1):
        comps = parse_page(site.get(LIST if n == 1 else f"{LIST}?page={n}"))
        for c in comps:
            it = to_item(c, fetched_at)
            if it and c["id"] not in seen:
                seen.add(c["id"])
                out.append(it)
    return carry_window(NAME, out[:MAX_ITEMS], max_total=MAX_ITEMS)
