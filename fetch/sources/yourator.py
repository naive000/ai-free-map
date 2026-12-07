"""Yourator 新創職缺（站內前端用的 JSON：/api/v4/jobs?term[]=AI&page=N）。
條款：徵才廣告內容的著作權屬 Yourator → 只存職稱、公司名、地點、薪資字串、連結；description 一律 None。
排序（2026-12-08 實測）：
- 不帶 sort：相關度排序，前 8 頁 160 筆裡職稱含 AI 的有 126 筆，連打兩次完全相同。
- 帶 sort=<任何值>（含亂打的值）：改成「最近更新」分桶排序（一天內→一週內→兩週內…），桶內順序不固定，
  前 8 頁 160 筆只有 29 筆職稱含 AI，且全是「一天內更新」，每天輪替很大。
預設 SORT=None（相關度）：每天的 ref 集合較穩定，不會因職缺被重新編輯就整批「消失／新增」；要最新更新在前就改成 "recent_updated"。
滑動視窗：上一份快照有、這次掉出前 60 名的職缺沿用最多 14 天（common.carry_window，輸出總數上限 120）。
抓不到或格式不對 raise RuntimeError。"""
import time

from ..common import BROWSER_UA, OFFLINE, carry_window, clean, get_json, is_ai_related, make_item

NAME = "yourator"
BASE = "https://www.yourator.co"
API = BASE + "/api/v4/jobs?term%5B%5D=AI&page={page}"
SORT = None                 # None＝相關度；"recent_updated"＝最近更新（任何值效果相同）
MAX_PAGES = 8
LIMIT = 60
HDR = {"User-Agent": BROWSER_UA}


def _pause():
    if not OFFLINE:
        time.sleep(0.4)


def _page(n):
    url = API.format(page=n) + (f"&sort={SORT}" if SORT else "")
    d = get_json(url, headers=HDR)
    p = d.get("payload") if isinstance(d, dict) else None
    if not isinstance(p, dict) or not isinstance(p.get("jobs"), list) or "hasMore" not in p:
        raise RuntimeError(f"Yourator 回應格式變了（page={n}）：缺 payload.jobs／hasMore")
    return p


def fetch(fetched_at):
    out, seen = [], set()
    for n in range(1, MAX_PAGES + 1):
        if n > 1:
            _pause()
        p = _page(n)
        if n == 1 and not p["jobs"]:
            raise RuntimeError("Yourator 第 1 頁 0 筆：API 異常")
        for j in p["jobs"]:
            jid, name, path = j.get("id"), clean(j.get("name")), j.get("path")
            if not jid or not name or not path:
                raise RuntimeError(f"Yourator 職缺缺少 id／name／path：{str(j)[:120]}")
            if jid in seen or not is_ai_related(name):
                continue
            seen.add(jid)
            salary = clean(j.get("salary"))
            if salary and salary.startswith("面議"):
                salary = None                              # 「面議（經常性薪資達4萬元）」沒有金額資訊
            company = j.get("company") or {}
            it = make_item(
                source=NAME, ref=jid, category="grant", title=name,
                provider=clean(company.get("brand")) or "Yourator 公司", url=BASE + path,
                fetched_at=fetched_at, value=salary, description=None, claim_deadline=None,
                region=["taiwan"], location=j.get("location"), tags=["job", "startup"],
                extra={k: v for k, v in {"kind": "job", "license": "link-only", "license_limited": True,
                                         "last_active": j.get("lastActiveAt")}.items() if v})
            it["value"] = salary          # make_item 的 short_value 會在「 - 」「 (」處截斷薪資字串，這裡原樣覆寫
            out.append(it)
        if not p["hasMore"]:
            break
    return carry_window(NAME, out[:LIMIT])      # 只是排序掉出前 60 名的職缺沿用最多 14 天，不標成消失
