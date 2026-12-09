#!/usr/bin/env python3
"""今日精選自動打分：替每筆 active item 算 `featured_score`（0–100），並選出 `meta.featured`（12 個 id，高分在前）。

獨立於 fetch.py：讀 <data-dir>/data.json，只多寫 item 的 `featured_score` 與 meta.featured，其他內容一個位元都不動。
只用資料裡已有的欄位（含 enrich.py 的 `ai`、linkcheck.py 的 `link`），不連網、不呼叫 API，結果可重現。
所以每日流程要排在 enrich、linkcheck 之後。

用法：python3 featured.py [--data-dir data] [--explain]
  --explain  印出精選 12 筆與各項分數拆解

環境變數：AIINTEL_TODAY 假裝今天（fetch.common.today）
"""
import argparse
import collections
import datetime as dt
import json
import os
import sys
from pathlib import Path

from fetch.common import today

ROOT = Path(__file__).resolve().parent

# ============ 規則表（要調整就改這裡）============
FEATURED_N = 12              # 精選筆數
MAX_PER_PROVIDER = 1         # 同一 provider_key 最多幾筆
MAX_PER_CATEGORY = 4         # 同一分類最多幾筆
TW_MIN = 3                   # 有台灣項目時至少放幾筆（台灣項目 = region 含 taiwan）

# 排除（分數 None、不進精選）：student_only、link.dead、ai.tw == "no"、extra.kind in EXCLUDE_KINDS、
# 單一來源項目的來源是 tos_restricted（meta.attribution 標的：服務條款禁止自動抓取、使用者知情後決定只列名稱日期連結；不主動推薦）、
# extra.status in EXCLUDE_EXTRA_STATUS、分類在 NEED_DEADLINE_CATEGORIES 而沒有截止日
EXCLUDE_KINDS = {"job"}                  # 職缺不進精選
EXCLUDE_EXTRA_STATUS = {"予告"}           # NEDO 預告：還不能申請
NEED_DEADLINE_CATEGORIES = {"deal"}      # 折扣沒有截止日＝不知道還有沒有效
# 分數照算（featured_score 仍會寫），但不入選 meta.featured：付費折扣不是「白拿」的資源
NOT_FEATURED_CATEGORIES = {"deal"}

# 新（最多 25）：(first_seen_at 距今天數 <= N 天, 分數)，由小到大取第一個符合的
NEW_TIERS = [(2, 25), (7, 12)]
BULK_DAY_MIN = 150           # 同一天首次出現的項目超過這個數＝整批匯入／首次建立，那一天的項目不算新

# 快截止（最多 25）：(距截止日 <= N 天, 分數)；已過期或沒有截止日 0
DEADLINE_TIERS = [(3, 25), (7, 20), (14, 12), (30, 6)]

# 金額高（最多 25）：換成美元等值後分級：(美元 < N, 分數)，都不符合給 AMOUNT_TOP
AMOUNT_TIERS = [(1_000, 5), (10_000, 10), (100_000, 17)]
AMOUNT_TOP = 25
# 沒有金額、但有 `score`（0–100 的綜合分，credit 類只有這個）：(score >= N, 分數)
SCORE_TIERS = [(80, 17), (60, 10), (40, 5)]
# 匯率是寫死的約略值，只用來排序，不顯示：extra 的金額欄位 → (欄位, 換成美元的乘數)
FX = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "JPY": 1 / 150, "KRW": 1 / 1400}
FIXED_FX_FIELDS = [("prize_twd", 1 / 32), ("grant_twd", 1 / 32), ("prize_cny", 1 / 7.2), ("amount_cny", 1 / 7.2)]

# 台灣能拿（最多 25）
TW_YES = 25                  # ai.tw == "yes"
TW_REGION_NO_AI = 20         # region 含 taiwan 但還沒有 ai 判讀
TW_OTHER = 5                 # ai.tw == "unknown"，或沒有 ai
# ============ 規則表結束 ============


def parse_date(s):
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def tos_restricted_item(it, restricted):
    """項目的來源全都是 tos_restricted（同一筆還有別的正常來源就不算）。restricted：來源名稱集合。"""
    names = {s.get("name") for s in it.get("sources") or [] if isinstance(s, dict)}
    return bool(restricted) and bool(names) and names <= set(restricted)


def restricted_sources(data):
    """data.meta.attribution 裡標 tos_restricted 的來源名稱集合。"""
    return {a.get("source") for a in (data.get("meta") or {}).get("attribution") or [] if a.get("tos_restricted")}


def excluded(it, restricted=()):
    """回傳排除原因（字串）或 None。restricted：tos_restricted 來源名稱集合（run() 從 meta.attribution 帶進來）。"""
    if it.get("student_only"):
        return "student_only"
    if tos_restricted_item(it, restricted):
        return "tos_restricted"
    if (it.get("link") or {}).get("dead"):
        return "link_dead"
    if (it.get("ai") or {}).get("tw") == "no":
        return "tw_no"
    ex = it.get("extra") or {}
    if ex.get("kind") in EXCLUDE_KINDS:
        return "kind_" + str(ex.get("kind"))
    if ex.get("status") in EXCLUDE_EXTRA_STATUS:
        return "extra_status"
    if it.get("category") in NEED_DEADLINE_CATEGORIES and not parse_date(it.get("claim_deadline")):
        return "no_deadline"
    return None


def bulk_days(items):
    """first_seen_at 同一天的項目超過 BULK_DAY_MIN 筆的日期集合（全部項目都算，含過期與消失）。"""
    c = collections.Counter(str(it.get("first_seen_at") or "")[:10] for it in items)
    return {d for d, n in c.items() if d and n > BULK_DAY_MIN}


def usd_equivalent(it):
    """項目金額換成美元等值（約略）；沒有金額回 None。優先序：prize_usd → extra 台幣／人民幣 → extra.amount＋currency。"""
    ex = it.get("extra") or {}
    v = it.get("prize_usd")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
        return float(v)
    for field, mult in FIXED_FX_FIELDS:
        x = ex.get(field)
        if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0:
            return float(x) * mult
    x, cur = ex.get("amount"), str(ex.get("currency") or "").upper()
    if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0 and cur in FX:
        return float(x) * FX[cur]
    return None


def amount_points(it):
    usd = usd_equivalent(it)
    if usd is not None:
        for limit, pts in AMOUNT_TIERS:
            if usd < limit:
                return pts
        return AMOUNT_TOP
    sc = it.get("score")
    if isinstance(sc, (int, float)) and not isinstance(sc, bool):
        for lo, pts in SCORE_TIERS:
            if sc >= lo:
                return pts
    return 0


def new_points(it, t0, bulk):
    fs = str(it.get("first_seen_at") or "")[:10]
    d = parse_date(fs)
    if d is None or fs in bulk:
        return 0
    age = (t0 - d).days
    if age < 0:
        return 0
    for limit, pts in NEW_TIERS:
        if age <= limit:
            return pts
    return 0


def deadline_points(it, t0):
    d = parse_date(it.get("claim_deadline"))
    if d is None:
        return 0
    left = (d - t0).days
    if left < 0:
        return 0
    for limit, pts in DEADLINE_TIERS:
        if left <= limit:
            return pts
    return 0


def taiwan_points(it):
    ai = it.get("ai")
    if ai:
        if ai.get("tw") == "yes":
            return TW_YES
        return TW_OTHER
    if "taiwan" in (it.get("region") or []):
        return TW_REGION_NO_AI
    return TW_OTHER


def score_parts(it, t0, bulk, restricted=()):
    """回傳 {"new","deadline","amount","taiwan"} 各項分數；被排除回 None。"""
    if excluded(it, restricted):
        return None
    return {"new": new_points(it, t0, bulk), "deadline": deadline_points(it, t0),
            "amount": amount_points(it), "taiwan": taiwan_points(it)}


def sort_key(it):
    """分數高在前；同分截止日近的在前（沒有截止日排最後）；再來 id 字典序。"""
    return (-it["featured_score"], it.get("claim_deadline") or "9999-99-99", it["id"])


def is_taiwan(it):
    return "taiwan" in (it.get("region") or [])


def _greedy(cands, reserved):
    """cands 已排序。先放 reserved，再依序補到 FEATURED_N；同 provider／同分類上限照算。"""
    picked, prov, cat = [], collections.Counter(), collections.Counter()

    def ok(it):
        return prov[it.get("provider_key")] < MAX_PER_PROVIDER and cat[it["category"]] < MAX_PER_CATEGORY

    def add(it):
        picked.append(it)
        prov[it.get("provider_key")] += 1
        cat[it["category"]] += 1

    for it in reserved:
        if ok(it):
            add(it)
    for it in cands:
        if len(picked) >= FEATURED_N:
            break
        if all(it is not x for x in picked) and ok(it):
            add(it)
    return picked


def select(cands):
    """cands：有 featured_score 的 active 項目（run() 已濾掉 NOT_FEATURED_CATEGORIES）。回傳精選清單（高分在前）。
    先純依分數＋多樣性上限挑；台灣項目不足 TW_MIN 筆（而且還有台灣候選）時，保留最高分的台灣項目再重挑。"""
    cands = sorted(cands, key=sort_key)
    picked = _greedy(cands, [])
    tw_pool = [it for it in cands if is_taiwan(it)]
    if tw_pool and sum(1 for it in picked if is_taiwan(it)) < min(TW_MIN, len(tw_pool)):
        picked = _greedy(cands, _greedy(tw_pool, [])[:TW_MIN])
    return sorted(picked, key=sort_key)


def run(data, t0):
    """就地更新 data：item.featured_score 與 meta.featured。回傳 (精選 item 清單, {id: parts})。"""
    items = data["items"]
    bulk = bulk_days(items)
    restricted = restricted_sources(data)
    parts, cands = {}, []
    for it in items:
        if it.get("status") != "active":
            it.pop("featured_score", None)
            continue
        p = score_parts(it, t0, bulk, restricted)
        if p is None:
            it["featured_score"] = None
            continue
        parts[it["id"]] = p
        it["featured_score"] = sum(p.values())
        if it.get("category") not in NOT_FEATURED_CATEGORIES:
            cands.append(it)
    chosen = select(cands)
    data.setdefault("meta", {})["featured"] = [it["id"] for it in chosen]
    return chosen, parts


def atomic_write(path, obj):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n")
    os.replace(tmp, path)


def explain(chosen, parts):
    for n, it in enumerate(chosen, 1):
        p = parts[it["id"]]
        title = (it.get("ai") or {}).get("title_zh") or it["title"]
        print("%2d. %3d  新%2d 截止%2d 金額%2d 台灣%2d  %s｜%s｜%s" % (
            n, it["featured_score"], p["new"], p["deadline"], p["amount"], p["taiwan"],
            it["category"], it.get("provider_key"), title[:40]))


def main(argv=None):
    ap = argparse.ArgumentParser(description="今日精選自動打分")
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--explain", action="store_true", help="印出精選與分數拆解")
    args = ap.parse_args(argv)
    path = Path(args.data_dir) / "data.json"
    try:
        data = json.loads(path.read_text())
        data["items"]
    except Exception as e:  # noqa: BLE001
        print("讀不到 %s：%s" % (path, e), file=sys.stderr)
        return 1
    before = json.dumps(data, ensure_ascii=False, sort_keys=True)
    chosen, parts = run(data, dt.date.fromisoformat(today()))
    if json.dumps(data, ensure_ascii=False, sort_keys=True) != before:
        atomic_write(path, data)
    scored = sum(1 for it in data["items"] if isinstance(it.get("featured_score"), (int, float)))
    act = sum(1 for it in data["items"] if it.get("status") == "active")
    cats = collections.Counter(it["category"] for it in chosen)
    print("精選：active %d 筆中 %d 筆有分數（%d 筆排除）｜選出 %d 筆（分類 %s）｜台灣 %d 筆" % (
        act, scored, act - scored, len(chosen), dict(cats), sum(1 for it in chosen if is_taiwan(it))))
    if args.explain:
        explain(chosen, parts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
