"""中國 AI 比賽：百度飛槳 AI Studio（aistudio.baidu.com/studio/match/search，免登入）。
這個接口只回「未結束」的賽事（status 參數實測被忽略），欄位 processCode：3＝報名中、2＝報名截止（仍在進行）。
時間是北京時間字串 'YYYY-MM-DD HH:MM:SS'，直接取日期部分。平台沒有「報名截止」欄位，只有 endTime，
所以 claim_deadline＝endTime 的日期，extra.deadline_kind="end"。
目前 35 筆裡 32～34 筆是「飛槳學習賽」（matchType=2、獎勵只有積分、到 2030 年），全部濾掉；
合法的結果可能只有 1～3 筆，也可能哪天變 0 筆（學習賽以外的賽事都結束時），所以 0 筆要允許。
抓不到、格式不對一律 raise RuntimeError，不回空 list 假裝成功。"""
import collections
import math
import re
import time

from ..common import BROWSER_UA, OFFLINE, clean, get_json, make_item, today

NAME = "aistudio"
PLATFORM = "飛槳 AI Studio"
API = "https://aistudio.baidu.com/studio/match/search?pageNo={page}&pageSize=50&status=1"
DETAIL = "https://aistudio.baidu.com/competition/detail/{id}/0/introduction"
HDR = {"User-Agent": BROWSER_UA}
MAX_PAGES = 6
STATS = collections.Counter()      # 最近一次 fetch() 的原始筆數與各過濾原因筆數（probe 用）

# 過濾依據：matchType=2 是學習賽（平台類型欄位）；獎勵只有「獎勵積分」；標題含學習／入門／新人／練習／積分賽
PRACTICE_TYPES = {2}
POINTS_RX = re.compile(r"^\W*(奖励积分|獎勵積分|积分|積分|证书|證書)\W*$")
PRACTICE_RX = re.compile(r"学习赛|學習賽|入门|入門|新人|练习|練習|积分赛|積分賽|长期赛|長期賽")


def _sleep():
    if not OFFLINE:
        time.sleep(0.4)


def _date(s):
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s or "")
    return m.group(1) if m else None


def _fetch_all():
    rows, total = [], None
    for n in range(1, MAX_PAGES + 1):
        d = get_json(API.format(page=n), headers=HDR)
        res = d.get("result") if isinstance(d, dict) else None
        if not isinstance(d, dict) or d.get("errorCode") != 0 or not isinstance(res, dict) \
                or not isinstance(res.get("data"), list) or not isinstance(res.get("totalCount"), int):
            raise RuntimeError(f"AI Studio 回應格式不認得（第 {n} 頁）：{str(d)[:120]}")
        total = res["totalCount"]
        rows += res["data"]
        if not res["data"] or n >= math.ceil(total / 50) or len(rows) >= total:
            break
        _sleep()
    if total and not rows:
        raise RuntimeError(f"AI Studio totalCount={total} 但沒有列表資料（API 改版？）")
    if len(rows) < total:
        raise RuntimeError(f"AI Studio 只抓到 {len(rows)}/{total} 筆")
    for r in rows:
        if not isinstance(r, dict) or r.get("id") is None or not r.get("matchName") or "endTime" not in r:
            raise RuntimeError("AI Studio 項目缺少 id／matchName／endTime，格式有變")
    return rows


def fetch(fetched_at):
    day = today()
    out, seen = [], set()
    rows = _fetch_all()
    STATS.clear()
    STATS["raw"] = len(rows)
    for r in rows:
        title, ref = clean(r["matchName"]), str(r["id"])
        reward = clean(r.get("reward"))
        end = _date(r.get("endTime"))
        if ref in seen:
            STATS["重複"] += 1
            continue
        if r.get("matchType") in PRACTICE_TYPES or PRACTICE_RX.search(title or ""):
            STATS["學習賽（matchType=2 或標題關鍵字）"] += 1
            continue
        if POINTS_RX.match(reward or ""):
            STATS["獎勵只有積分"] += 1
            continue
        if "结束" in (r.get("processText") or "") or (end and end < day):
            STATS["已結束"] += 1
            continue
        seen.add(ref)
        extra = {"kind": "contest", "platform": PLATFORM, "deadline_kind": "end" if end else None,
                 "prize_cny": None, "participants": r.get("signupCount") or None,
                 "process": clean(r.get("processText")), "match_type": r.get("matchType"),
                 "reward_text": reward}
        tags = ["aistudio", "china"] + [t for t in re.split(r"[、,，]", r.get("tags") or "") if t.strip()]
        out.append(make_item(
            source=NAME, ref=ref, category="hackathon",
            title=title, provider=PLATFORM,
            url=DETAIL.format(id=ref), value=reward, description=clean(r.get("matchAbs"), 600),
            claim_deadline=end, starts_at=_date(r.get("startTime")), ends_at=end,
            mode="online", region=["china"], prize_usd=None, eligibility=None,
            tags=tags, src_status=clean(r.get("processText")),
            extra={k: v for k, v in extra.items() if v is not None},
            fetched_at=fetched_at,
        ))
    return out
