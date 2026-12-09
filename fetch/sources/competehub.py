"""CompeteHub 賽事通（competehub.dev）列表頁：只存名稱、截止日、主辦平台、地點、連結。
條款禁止未授權複製、robots.txt 的 Content-Signal 為 search=yes,ai-train=no,use=reference；使用者知情後決定收錄
（ATTRIBUTION 標 tos_restricted、usage link-only），邊界與禮貌規則見 fetch/restricted.py：
robots.txt 1 個請求＋列表頁最多 PAGES 頁，合計 <= 3、間隔 >= 3 秒；不打詳情頁，所以沒有發布日。
資料來源是列表頁 SSR 內嵌的 Next.js 資料（self.__next_f.push）裡的 "competition" 物件，只讀 id、title、timeLeft、
displayCategory、source、displayCity、tags；description／prize／participants 一律不讀不存。
截止日：站方只給相對字串。「N 天後截止」「明天截止」「今天截止」換成日期（extra.deadline_kind="approx"，日誌精度）；
「N 小時後截止」算今天或明天（保守取較晚者：未滿 24 小時算明天）；「已結束」的賽事不收；
其他解析不了的字串（N 個月／週後、「剩余时间…」等）沿用上一份快照同 ref 的截止日，沒有就不填。
approx 截止日穩定性：上一份快照同 ref 已有 approx 截止日、新算出的值與它相差 <= 1 天就沿用舊值（避免每天抖動出假差異）。
篩選：只用標題（common.is_ai_related(title)，不看站方分類與標籤）；標題是聚會、晚餐、之夜、meetup 之類（NOT_CONTEST_MARKERS）的不是比賽，略過；
同一場黑客松的多個 Luma 版本（平台、截止日、線上／城市、標題冒號後主題都相同）在來源內只留一筆（dedupe_series）；DEVPOST、ZINDI 來源的賽事我們已有原生轉接器，這裡略過避免重複。
排序：預設排序（不帶 sort 參數）順序不固定，所以用 common.carry_window 讓掉出前 N 頁的賽事沿用最多 14 天，不標成消失；
但這次在頁面看到、被篩掉（已結束、非 AI、略過的平台）的 ref 不沿用（exclude_refs）。
分頁：只有第 1 頁 0 筆算格式變了（RuntimeError）；第 2 頁起 0 筆就停止翻頁。
抓不到、格式不對 raise RuntimeError；robots／401／403／429／挑戰頁 raise Blocked（fetch.py 沿用上一份）。"""
import datetime as dt
import json
import re

from ..common import carry_window, clean, is_ai_related, item_ref, make_item, previous_items, today
from ..restricted import MAX_ITEMS, Blocked, Site  # noqa: F401  （Blocked 讓呼叫端能 except）

NAME = "competehub"
BASE = "https://www.competehub.dev"
LIST = BASE + "/zh/competitions"
PAGES = 2                         # robots.txt 1 個請求＋2 頁 = 3，不超過上限
SKIP_ORIGINS = {"DEVPOST", "ZINDI"}         # 已有原生轉接器的平台
ORIGIN_NAME = {"LUMA": "Luma", "DEVFOLIO": "Devfolio", "UNSTOP": "Unstop", "KAGGLE": "Kaggle", "DORAHACKS": "DoraHacks",
               "HACKEREARTH": "HackerEarth", "MLH": "MLH", "TAIKAI": "TAIKAI"}

# 明顯不是比賽的活動（Luma 上的聚會、晚餐、交流會）：標題含這些字樣就略過，除非標題同時有比賽字樣（「黑客松」「hackathon」…）
NOT_CONTEST_MARKERS = (
    "之夜", "晚餐", "晚宴", "午餐", "早午餐", "聚會", "聚会", "酒會", "酒会", "交流會", "交流会", "見面會", "见面会", "茶會", "茶会",
    "聯誼", "联谊", "派對", "派对", "demo night", "meetup", "meet-up", "dinner", "lunch", "brunch", "mixer", "happy hour",
    "networking", "mingle", "cocktail", "social night", "fireside",
)
CONTEST_WORDS = ("黑客松", "hackathon", "大賽", "大赛", "比賽", "比赛", "競賽", "竞赛", "挑戰賽", "挑战赛", "competition", "contest",
                 "challenge", "hack ")


def is_not_contest(title):
    t = (title or "").lower()
    return any(m in t for m in NOT_CONTEST_MARKERS) and not any(w in t for w in CONTEST_WORDS)


_QUOTES = re.compile(r"[《》「」『』“”\"'\s]")


def series_key(it):
    """同一場活動的多個版本（Luma 上同一場黑客松有好幾個網址、標題只差書名號或幾個譯名）：
    (平台, 截止日, 線上／實體, 城市, 標題冒號後面的主題或整個標題去掉引號)。實體場地不同（例如倫敦場）就不是同一場。"""
    t = _QUOTES.sub("", it["title"])
    tail = re.split(r"[：:]", t)[-1]
    topic = tail if len(tail) >= 6 else t
    ex = it.get("extra") or {}
    return (ex.get("platform"), it.get("claim_deadline"), it.get("mode"), it.get("location"), topic.lower())


def dedupe_series(items):
    """series_key 相同的只留一筆（穩定，不受列表頁順序影響）；回傳 (留下的, 被略過的 ref 集合)。
    優先留這次真的抓到的（沒有 extra.dropped_on），其次才是 carry_window 沿用的舊項目；同類再取 ref 排序最前的。"""
    best = {}
    for it in sorted(items, key=lambda i: (bool((i.get("extra") or {}).get("dropped_on")), item_ref(i))):
        best.setdefault(series_key(it), it)
    keep = {id(v) for v in best.values()}
    return [it for it in items if id(it) in keep], {item_ref(it) for it in items if id(it) not in keep}


_PUSH = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
_COMP = re.compile(r'"competition":(?=\{"id":)')


def flight_text(html):
    """HTML 內所有 self.__next_f.push([1,"…"]) 的字串解開後串起來。"""
    return "".join(json.loads('"' + m + '"') for m in _PUSH.findall(html))


def parse_page(html, allow_empty=False):
    """列表頁 HTML → [competition dict]（依出現順序、id 去重）。找不到任何一筆 raise RuntimeError（allow_empty 時回 []）。"""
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
    if not out and not allow_empty:
        raise RuntimeError("CompeteHub 列表頁找不到任何賽事：頁面格式變了")
    return out


_DAYS = re.compile(r"^\s*(\d+)\s*天[后後]截止")
_HOURS = re.compile(r"^\s*(\d+)\s*小[时時][后後]截止")
_ENDED = re.compile(r"^\s*已[结結]束|^\s*已截止")


def is_ended(time_left):
    """「已結束」「已结束」「已截止」。"""
    return bool(_ENDED.match(time_left or ""))


def deadline_of(time_left, day=None):
    """「N 天后截止」「明天截止」「今天截止」→ YYYY-MM-DD；「N 小時後截止」→ 今天或明天（保守取較晚者）；
    其他（個月、週、已結束、剩余时间…、空）回 None。"""
    s = (time_left or "").strip()
    base = dt.date.fromisoformat(day or today())
    if s.startswith("今天截止") or s.startswith("今日截止"):
        n = 0
    elif s.startswith("明天截止"):
        n = 1
    elif _HOURS.match(s):
        n = int(_HOURS.match(s).group(1)) // 24 + 1       # 未滿 24 小時 → 明天；日誌精度下取較晚的
    else:
        m = _DAYS.match(s)
        if not m:
            return None
        n = int(m.group(1))
    return (base + dt.timedelta(days=n)).isoformat()


def resolve_deadline(time_left, old=None, day=None):
    """新算出的截止日與上一份快照（old：同 ref 的舊 item）合併，回傳 (截止日或 None, 是否 approx)。
    解析不了 → 沿用舊的（沒有就 None）；舊的是 approx 且與新算出的相差 <= 1 天 → 沿用舊值（穩定）。"""
    new = deadline_of(time_left, day)
    old_dl = (old or {}).get("claim_deadline")
    old_approx = bool(old_dl) and ((old or {}).get("extra") or {}).get("deadline_kind") == "approx"
    if new is None:
        return (old_dl, True) if old_approx else (None, False)
    if old_approx:
        try:
            if abs((dt.date.fromisoformat(new) - dt.date.fromisoformat(old_dl)).days) <= 1:
                return old_dl, True
        except ValueError:
            pass
    return new, True


def to_item(c, fetched_at, prev=None, day=None):
    """competition dict → item；不要的來源、已結束、非 AI 回 None。只用 id、title、timeLeft、source、displayCity。
    prev：上一份快照 {ref: item}，截止日穩定與沿用用。"""
    origin = str(c.get("source") or "").strip().upper()
    if origin in SKIP_ORIGINS or is_ended(c.get("timeLeft")):
        return None
    title = clean(c["title"])
    if not is_ai_related(title) or is_not_contest(title):
        return None
    city = clean(c.get("displayCity"))
    online = bool(city and city in ("线上", "線上", "Online", "online"))
    deadline, approx = resolve_deadline(c.get("timeLeft"), (prev or {}).get(str(c["id"])), day)
    extra = {"kind": "contest", "platform": origin.lower() or None, "deadline_kind": "approx" if deadline and approx else None}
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
    prev = {item_ref(i): i for i in previous_items(NAME)}
    out, seen, seen_refs = [], set(), set()
    for n in range(1, PAGES + 1):
        comps = parse_page(site.get(LIST if n == 1 else f"{LIST}?page={n}"), allow_empty=n > 1)
        if not comps:
            break                     # 第 2 頁起 0 筆：沒有更多了
        for c in comps:
            seen_refs.add(str(c["id"]))
            it = to_item(c, fetched_at, prev)
            if it and c["id"] not in seen:
                seen.add(c["id"])
                out.append(it)
    out, _dups = dedupe_series(out)          # 同一場的多個版本只留一筆；被略過的 ref 已在 seen_refs，不會被 carry_window 沿用
    merged = carry_window(NAME, out[:MAX_ITEMS], max_total=MAX_ITEMS, exclude_refs=seen_refs)
    return dedupe_series(merged)[0]          # 沿用進來的舊項目也要去重（舊快照裡同一場的多個版本）
