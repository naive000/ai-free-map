"""中國 AI 比賽：魔搭 ModelScope（www.modelscope.cn/api/v1/competitions，免登入、免 key）。
只收 EventType=competition、Status=1、報名截止（北京時間）≥ 今天的比賽；線下活動／測試／學習賽／征文不收。
注意：大小寫敏感，要用 `PageSize`（小寫會被忽略只回 10 筆）；一次 200 筆回應約 12MB（含富文字內容）。
抓不到、格式不對一律 raise RuntimeError，不回空 list 假裝成功；「正常但 0 筆符合」才回 []。"""
import ast
import collections
import datetime as dt
import re
import time

from ..common import BROWSER_UA, OFFLINE, TZ, clean, get_json, make_item, today

NAME = "modelscope"
PLATFORM = "魔搭社區"
API = "https://www.modelscope.cn/api/v1/competitions?PageSize={size}&PageNumber={page}"
PAGE_SIZE = 200
MAX_PAGES = 4
STATS = collections.Counter()      # 最近一次 fetch() 的原始筆數與各過濾原因筆數（probe 用）
HDR = {"User-Agent": BROWSER_UA}
DETAIL = "https://www.modelscope.cn/events/{id}"      # /competition/<id> 會 302 到這裡

# 過濾依據：先看平台欄位（EventType、Status、Category），再看標題關鍵字
TEST_RX = re.compile(r"测试|測試|\btest\b", re.I)
PRACTICE_RX = re.compile(r"学习赛|學習賽|入门赛|入門賽|新人赛|新人賽|练习赛|練習賽|积分赛|積分賽|长期赛|長期賽|常设|常設|体验赛|體驗賽")
SKIP_CATEGORY = {"Essay-Contest"}       # 征文：不是 AI 競賽


def _sleep():
    if not OFFLINE:
        time.sleep(0.4)


def _date(ts):
    """epoch 秒 → 北京時間日期；0／None／不合理 → None。"""
    if not isinstance(ts, (int, float)) or ts <= 0:
        return None
    return dt.datetime.fromtimestamp(ts, TZ).date().isoformat()


def _organizers(v):
    """OrganizerInfo 通常是 list[dict]；少數筆被存成 python repr 字串，兩種都吃。"""
    if isinstance(v, str):
        try:
            v = ast.literal_eval(v)
        except (ValueError, SyntaxError):
            return [clean(m, 60) for m in re.findall(r"'Name':\s*'([^']*)'", v)]
    names = []
    for o in v if isinstance(v, list) else []:
        n = clean(o.get("Name"), 60) if isinstance(o, dict) else None
        if n and n not in names:
            names.append(n)
    return names


_STRIP = re.compile(r"总奖金池|總獎金池|总奖池|總獎池|奖金池|獎金池|奖池|獎池|总奖金|總獎金|现金|現金|奖金|獎金|共")
_AMT = re.compile(r"^(?:[¥￥]|rmb|cny)?\s*(\d[\d,]*(?:\.\d+)?)\s*(万|萬|w)?\s*(元|块|rmb|cny)?$", re.I)


def parse_cny(text):
    """BonusDesc → 整數人民幣；只有帶明確人民幣記號（¥／￥／元／RMB）且整句只是一個金額才算，其餘 None。
    '4,000 元奖金池' → 4000；'总奖池¥200,000' → 200000；'100万元' → 1000000；'200w'（無幣別）→ None。"""
    s = _STRIP.sub("", clean(text) or "").strip()
    m = _AMT.match(s)
    if not m:
        return None
    if not (re.search(r"[¥￥]|rmb|cny|元|块", s, re.I)):
        return None
    n = float(m.group(1).replace(",", "")) * (10000 if m.group(2) else 1)
    return int(n) if n > 0 else None


def _selftest():
    assert parse_cny("4,000 元奖金池") == 4000 and parse_cny("总奖池¥200,000") == 200000
    assert parse_cny("¥280000") == 280000 and parse_cny("100万元") == 1000000 and parse_cny("9万元") == 90000
    assert parse_cny("¥200W") == 2000000 and parse_cny("120,000 元总奖金池") == 120000
    assert parse_cny("200w") is None and parse_cny("0") is None and parse_cny("") is None and parse_cny(None) is None
    assert parse_cny("最高单项奖金50万") is None and parse_cny("万元奖金+硬件大奖") is None
    assert parse_cny("10万奖金") is None      # 只有「万」沒有元／¥：不猜幣別


_selftest()


def _fetch_all():
    races, total = [], None
    for page in range(1, MAX_PAGES + 1):
        d = get_json(API.format(size=PAGE_SIZE, page=page), headers=HDR, timeout=180)
        data = d.get("Data") if isinstance(d, dict) else None
        if not isinstance(d, dict) or d.get("Success") is not True or not isinstance(data, dict) \
                or not isinstance(data.get("Races"), list) or not isinstance(data.get("TotalCount"), int):
            raise RuntimeError(f"魔搭回應格式不認得（第 {page} 頁）：{str(d)[:120]}")
        rows = data["Races"]
        total = data["TotalCount"]
        races += rows
        if not rows or len(races) >= total:
            break
        _sleep()
    if not races:
        raise RuntimeError("魔搭 0 筆（被擋或 API 改版？）")
    if len(races) < total * 0.9:
        raise RuntimeError(f"魔搭只抓到 {len(races)}/{total} 筆")
    for r in races:
        if not isinstance(r, dict) or r.get("Id") is None or "Status" not in r or "EventType" not in r:
            raise RuntimeError("魔搭項目缺少 Id／Status／EventType，格式有變")
    return races


def fetch(fetched_at):
    day = today()
    out, seen = [], set()
    rows = _fetch_all()
    STATS.clear()
    STATS["raw"] = len(rows)
    for r in rows:
        title = clean(r.get("Title"))
        if r.get("EventType") != "competition" or not title:
            STATS["非比賽（EventType=offline-event）"] += 1
            continue
        if r.get("Status") != 1:
            STATS["已結束（Status≠1）"] += 1
            continue
        if TEST_RX.search(title):
            STATS["測試專用"] += 1
            continue
        if r.get("Category") in SKIP_CATEGORY or PRACTICE_RX.search(title):
            STATS["學習賽／征文"] += 1
            continue
        reg_end, end = _date(r.get("RegistrationDeadline")), _date(r.get("EndTime"))
        deadline, kind = (reg_end, "registration") if reg_end else (end, "end") if end else (None, None)
        if deadline and deadline < day:           # Status=1 不保證未過期
            STATS["Status=1 但截止日已過"] += 1
            continue
        bonus_desc = clean(r.get("BonusDesc"), 120)
        has_prize = bool(bonus_desc and bonus_desc != "0")
        if not deadline and not has_prize:        # 沒截止日又沒獎金＝常設題目
            STATS["無截止日且無獎金（常設題目）"] += 1
            continue
        ref = str(r["Id"])
        if ref in seen:
            STATS["重複"] += 1
            continue
        seen.add(ref)
        prize = parse_cny(bonus_desc) if has_prize else None
        orgs = _organizers(r.get("OrganizerInfo"))
        extra = {"kind": "contest", "platform": PLATFORM, "deadline_kind": kind,
                 "prize_cny": prize, "organizers": orgs or None,
                 "registration_type": r.get("RegistrationType") or None,
                 "member_limit": r.get("MemberLimit") or None,
                 "participants": r.get("PlayerNum") or None,
                 "category": clean(r.get("CategoryCn")) or r.get("Category") or None,
                 "signup_url": r.get("SignUpUrl") or None}
        out.append(make_item(
            source=NAME, ref=ref, category="hackathon",
            title=title, provider="、".join(orgs)[:80] if orgs else PLATFORM,
            url=DETAIL.format(id=ref),
            value=(f"獎金池 ¥{prize:,}" if prize else (bonus_desc if re.search(r"[¥￥$元万萬奖獎]|RMB|USD", bonus_desc or "") else None)) if has_prize else None,  # 「200w」這種沒幣別的不顯示
            description=clean(r.get("Brief"), 600),
            claim_deadline=deadline, starts_at=_date(r.get("SignUpStart")),
            ends_at=end, region=["china"], prize_usd=None, eligibility=None,
            tags=["modelscope", "china", extra["category"]] if extra["category"] else ["modelscope", "china"],
            src_status="進行中" if r.get("Status") == 1 else None,
            extra={k: v for k, v in extra.items() if v is not None},
            fetched_at=fetched_at,
        ))
    return out
