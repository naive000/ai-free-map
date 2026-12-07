"""中國 AI 比賽：阿里天池（tianchi.aliyun.com/v3/proxy/competition/api/race/page，免登入）。
`isActive=1` 只回進行中的賽事（`isActive=true` 會回 TST-SYS-ILL_ARGS；空值回全部歷史 600+ 筆）。每頁 10 筆。
時間欄位是北京時間字串 'YYYY-MM-DD HH:MM:SS'，直接取日期部分，不做時區轉換。
報名截止 signupEndTime 部分賽是 null（餘震預測、Qoder、系列賽），這時用 raceEndTime 當保守截止（extra.deadline_kind="end"）。
抓不到、格式不對一律 raise RuntimeError，不回空 list 假裝成功；「正常但 0 筆符合」才回 []。"""
import collections
import datetime as dt
import math
import re
import time

from ..common import BROWSER_UA, OFFLINE, clean, get_json, make_item, today

NAME = "tianchi"
PLATFORM = "阿里天池"
API = "https://tianchi.aliyun.com/v3/proxy/competition/api/race/page?visualTab=&raceName=&pageNum={page}&isActive=1"
DETAIL = "https://tianchi.aliyun.com/competition/entrance/{id}/introduction"
HDR = {"User-Agent": BROWSER_UA}
MAX_PAGES = 12
STATS = collections.Counter()      # 最近一次 fetch() 的原始筆數與各過濾原因筆數（probe 用）

# 過濾依據（平台欄位優先，其次標題關鍵字）：
# - visualTab=4 是「日常學習賽」賽道
# - 標題關鍵字：學習賽／入門／新人／練習／積分／Baseline／賽後評測／長期賽
# - 比賽期間（raceStartTime→raceEndTime）超過 18 個月（540 天）視為長期常設題目（例：2016 年開賽到 2027 年的 Baseline 題、2025 年開賽到 2027 年的打榜系列）
# - 沒有獎金（bonus 0）而且沒有報名截止日＝只有積分／證書的常設題目
PRACTICE_TAB = {4}
PRACTICE_RX = re.compile(r"学习赛|學習賽|入门|入門|新人|练习|練習|积分|積分|baseline|赛后评测|賽後評測|长期赛|長期賽|教学|教學", re.I)
LONG_DAYS = 540


def _sleep():
    if not OFFLINE:
        time.sleep(0.4)


def _date(s):
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s or "")
    return m.group(1) if m else None


def _days(a, b):
    try:
        return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days
    except (TypeError, ValueError):
        return None


def _page(n):
    d = get_json(API.format(page=n), headers=HDR)
    data = d.get("data") if isinstance(d, dict) else None
    if not isinstance(d, dict) or d.get("success") is not True or not isinstance(data, dict) \
            or not isinstance(data.get("list"), list) or not isinstance(data.get("total"), int):
        raise RuntimeError(f"天池回應格式不認得（第 {n} 頁）：{str(d)[:120]}")
    return data


def _fetch_all():
    rows, total, size = [], None, 10
    for n in range(1, MAX_PAGES + 1):
        data = _page(n)
        total = data["total"]
        size = data.get("pageSize") or size
        rows += data["list"]
        if not data["list"] or n >= math.ceil(total / size):
            break
        _sleep()
    if total and not rows:
        raise RuntimeError(f"天池 total={total} 但沒有任何列表資料（API 改版？）")
    if len(rows) < total:
        raise RuntimeError(f"天池只抓到 {len(rows)}/{total} 筆")
    for r in rows:
        if not isinstance(r, dict) or r.get("raceId") is None or not r.get("name"):
            raise RuntimeError("天池項目缺少 raceId／name，格式有變")
    return rows


def fetch(fetched_at):
    day = today()
    out, seen = [], set()
    rows = _fetch_all()
    STATS.clear()
    STATS["raw"] = len(rows)
    for r in rows:
        title = clean(r["name"])
        ref = str(r["raceId"])
        start, reg_end, end = _date(r.get("raceStartTime")), _date(r.get("signupEndTime")), _date(r.get("raceEndTime"))
        bonus = r.get("bonus") if isinstance(r.get("bonus"), (int, float)) else 0
        if ref in seen:
            STATS["重複"] += 1
            continue
        if r.get("visualTab") in PRACTICE_TAB or PRACTICE_RX.search(title or ""):
            STATS["學習賽（visualTab=4 或標題關鍵字）"] += 1
            continue
        span = _days(start, end)
        if span is not None and span > LONG_DAYS:
            STATS["長期賽（期間 > 18 個月）"] += 1
            continue
        if bonus <= 0 and not reg_end:
            STATS["無獎金且無報名截止（常設題目）"] += 1
            continue
        deadline, kind = (reg_end, "registration") if reg_end else (end, "end")
        if deadline and deadline < day:
            STATS["已過期"] += 1
            continue
        seen.add(ref)
        # currency 0／null 視為人民幣（官方無說明，推測）；1 不明（可能美元），不換算也不標人民幣
        cny_ok = r.get("currency") in (0, None)
        if bonus > 0 and cny_ok:
            value, prize_cny = f"獎金池 ¥{int(bonus):,}", int(bonus)
        elif bonus > 0:
            value, prize_cny = f"獎金池 {int(bonus):,} 幣別未確認", None
        else:
            value, prize_cny = None, None
        extra = {"kind": "contest", "platform": PLATFORM, "deadline_kind": kind, "prize_cny": prize_cny,
                 "prize_amount_raw": int(bonus) if bonus > 0 and not cny_ok else None,
                 "currency_code": r.get("currency") if not cny_ok else None,
                 "teams": r.get("teamCount") or None, "is_series": True if r.get("isSeries") else None,
                 "highlight": clean(r.get("highlight"), 80), "visual_tab": r.get("visualTab")}
        tags = ["tianchi", "china"] + [t.get("tagNameCn") for t in (r.get("tagsList") or []) if isinstance(t, dict)]
        out.append(make_item(
            source=NAME, ref=ref, category="hackathon",
            title=title, provider=PLATFORM, url=DETAIL.format(id=ref),
            value=value, description=clean(r.get("introduction"), 600),
            claim_deadline=deadline, starts_at=start, ends_at=end,
            mode="online", region=["china"], prize_usd=None, eligibility=None,
            tags=[t for t in tags if t],
            src_status={0: "報名中", 2: "進行中"}.get(r.get("raceListStatus")),
            extra={k: v for k, v in extra.items() if v is not None},
            fetched_at=fetched_at,
        ))
    return out
