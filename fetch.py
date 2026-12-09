#!/usr/bin/env python3
"""每日抓取入口：跑所有轉接器 → merge → 寫 data/data.json（原子寫入）＋當日差異＋來源狀態。

用法：
  python3 fetch.py                 全部來源
  python3 fetch.py --only freetokens,devpost
  AIINTEL_OFFLINE=1 python3 fetch.py   只用 .cache（開發用，不連網）
"""
import argparse
import importlib
import json
import os
import sys
import threading
import time
from pathlib import Path

import merge
from fetch.common import (now_iso, today, audience_of, scrub_contact, scrub_email, load_private_text, save_private_text,
                          has_long_text, strip_long_text, title_student_only, is_cjk_student_eligibility)
from scripts.validate import validate, quality_warnings, coverage

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SOURCES = ["freetokens", "aifree", "sourcey", "free_llm", "mnfst", "tokenation", "devpost", "freebie_radar",
           "superteam", "grants_gov", "nsf",
           "bhuntr", "kktix", "sbir", "moda_adi", "nstc", "ida", "ttms", "taiwanjobs", "yourator",
           "modelscope", "tianchi", "aistudio", "cn_grants",
           "eu_ft", "innovate_uk", "nlnet",
           "nedo", "kstartup", "zindi",
           "competehub", "yangmao"]
# 服務條款明文禁止自動抓取／轉載、但使用者知情後決定收錄的來源（見 fetch/restricted.py）。
# 2026-12-09 實測缺口（沒有轉接器）：104 人力銀行（robots.txt 與搜尋 API 都回 403）、Cake（Cloudflare 挑戰 403）、
# LinkedIn（robots.txt 對 * 是 Disallow: /）。細節與重跑方式：scripts/probe_restricted.py。
# kaggle 轉接器保留在 fetch/sources/kaggle.py，但內部端點對非瀏覽器請求回 reCAPTCHA（2026-11-30 實測），
# 每天都會失敗亮黃條，所以先不排進每日來源；能穩定取得時再加回 SOURCES 並核對欄位。
ALLOW_EMPTY = {"kaggle", "superteam", "nsf", "kktix", "nstc", "ida", "moda_adi", "taiwanjobs", "ttms",
               "modelscope", "tianchi", "aistudio", "nedo", "kstartup", "eu_ft", "innovate_uk",
               "competehub", "yangmao"}   # 回 0 筆是正常結果（yangmao 站方停更時只收新鮮項目，可能是 0）
# 每個來源的牆鐘上限（秒）：超過就當該來源失敗（改用上一份快照），不讓單一來源拖垮整個每日流程。
# 慢來源個別放寬（SOURCE_BUDGETS）；其餘用 SOURCE_BUDGET_SEC。FETCH_BUDGET_SEC 是整體上限：
# 用完後還沒跑的來源直接當失敗、沿用上一份。三者都可用環境變數覆寫（SOURCE_BUDGET_SEC、FETCH_BUDGET_SEC）。
SOURCE_BUDGET_SEC = float(os.environ.get("SOURCE_BUDGET_SEC") or 150)
FETCH_BUDGET_SEC = float(os.environ.get("FETCH_BUDGET_SEC") or 600)
SOURCE_BUDGETS = {"modelscope": 240, "bhuntr": 240, "sourcey": 240, "eu_ft": 240}
# 授權列表（網站頁尾與 README 會顯示）。每筆必填：
#   source  對應的轉接器名稱（SOURCES 裡的名字）
#   license 該來源載明的授權；沒載明寫「未載明」
#   usage   我們能公開多少內容（apply_usage 統一套用；來源快照 data/sources/*.json 也是套用後的版本）：
#           full        可放來源的摘要
#           own-summary 條款沒寫能否轉載：只公開名稱、金額、截止日、官方連結等結構化欄位，摘要自己寫、不轉貼原文。
#                       公開的 description、eligibility 一律是 None，extra 裡的自由文字原文（award_text、note、
#                       超過 80 字的字串）拿掉；原文只存本機 .cache/private_text.json，給 enrich.py 產生中文摘要用。
#                       例外：人工清單（extra.curated）的 description／eligibility 是我們自己寫的摘要，保留（仍截 200 字）
#           link-only   只放名稱、日期、連結；description／eligibility 一律清空
TOS_LICENSE = "服務條款禁止自動抓取／轉載（使用者知情決定收錄，只列名稱、日期、連結）"
#   tos_restricted（選填，True）：服務條款禁止自動抓取／轉載、使用者知情後決定收錄的來源。usage 必為 link-only；
#           featured.py 不讓這類來源的單一來源項目進今日精選。
ATTRIBUTION = [
    {"name": "freetokens", "source": "freetokens", "url": "https://github.com/luongnv89/freetokens",
     "license": "MIT", "usage": "full"},
    {"name": "aifree.dev", "source": "aifree", "url": "https://aifree.dev", "license": "CC BY 4.0", "usage": "full"},
    {"name": "sourcey/startup-credits", "source": "sourcey", "url": "https://github.com/sourcey/startup-credits",
     "license": "MIT", "usage": "full"},
    {"name": "Free-LLM", "source": "free_llm", "url": "https://github.com/nejib1/Free-LLM",
     "license": "MIT", "usage": "full"},
    {"name": "awesome-free-llm-apis", "source": "mnfst", "url": "https://github.com/mnfst/awesome-free-llm-apis",
     "license": "CC0", "usage": "full"},
    {"name": "tokenation", "source": "tokenation", "url": "https://github.com/precis1onz/tokenation",
     "license": "MIT", "usage": "full"},
    {"name": "Devpost", "source": "devpost", "url": "https://devpost.com/hackathons",
     "license": "未載明", "usage": "own-summary"},
    {"name": "ai-freebie-radar", "source": "freebie_radar", "url": "https://github.com/haiying-ai/ai-freebie-radar",
     "license": "MIT", "usage": "full"},
    {"name": "Superteam Earn", "source": "superteam", "url": "https://superteam.fun/earn",
     "license": "未載明", "usage": "own-summary"},
    {"name": "Grants.gov", "source": "grants_gov", "url": "https://www.grants.gov",
     "license": "美國政府公開資料（公有領域）", "usage": "full"},
    {"name": "NSF Program Announcements", "source": "nsf", "url": "https://www.nsf.gov/funding",
     "license": "美國政府公開資料（公有領域）", "usage": "full"},
    {"name": "Bhuntr", "source": "bhuntr", "url": "https://bhuntr.com", "license": "未載明", "usage": "own-summary"},
    {"name": "KKTIX", "source": "kktix", "url": "https://kktix.com", "license": "未載明", "usage": "own-summary"},
    {"name": "SBIR 小型企業創新研發計畫", "source": "sbir", "url": "https://www.sbir.org.tw",
     "license": "未載明", "usage": "own-summary"},
    {"name": "數位發展部 數位產業署（ADI）", "source": "moda_adi", "url": "https://moda.gov.tw/ADI/",
     "license": "CC0", "usage": "full"},
    {"name": "國科會 NSTC", "source": "nstc", "url": "https://www.nstc.gov.tw",
     "license": "非商業用途", "usage": "link-only"},
    {"name": "經濟部產業發展署 IDA", "source": "ida", "url": "https://www.ida.gov.tw",
     "license": "非商業用途", "usage": "link-only"},
    {"name": "青年職訓資源網 TTMS（勞動部）", "source": "ttms", "url": "https://ttms.etraining.gov.tw",
     "license": "政府網站資料開放宣告", "usage": "full"},
    {"name": "台灣就業通 職缺", "source": "taiwanjobs", "url": "https://www.taiwanjobs.gov.tw",
     "license": "政府資料開放授權條款-第1版", "usage": "full"},
    {"name": "Yourator", "source": "yourator", "url": "https://www.yourator.co",
     "license": "著作權屬平台", "usage": "link-only"},
    {"name": "ModelScope 魔搭社區 比賽", "source": "modelscope", "url": "https://modelscope.cn/competition",
     "license": "未載明", "usage": "own-summary"},
    {"name": "天池 Tianchi", "source": "tianchi", "url": "https://tianchi.aliyun.com/competition",
     "license": "未載明", "usage": "own-summary"},
    {"name": "百度 AI Studio 比賽", "source": "aistudio", "url": "https://aistudio.baidu.com/competition",
     "license": "未載明", "usage": "own-summary"},
    {"name": "中國補助與扶持（官方公告＋人工清單）", "source": "cn_grants", "url": "https://www.gov.cn",
     "license": "未載明", "usage": "own-summary"},
    {"name": "EU Funding & Tenders Portal", "source": "eu_ft",
     "url": "https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/home",
     "license": "CC BY 4.0", "usage": "full"},
    {"name": "Innovate UK Business Connect", "source": "innovate_uk", "url": "https://iuk-business-connect.org.uk",
     "license": "未載明", "usage": "own-summary"},
    {"name": "NLnet Foundation", "source": "nlnet", "url": "https://nlnet.nl", "license": "未載明", "usage": "own-summary"},
    {"name": "NEDO 新エネルギー・産業技術総合開発機構", "source": "nedo", "url": "https://www.nedo.go.jp",
     "license": "需標示出處；商業轉載須先聯絡 NEDO", "usage": "own-summary"},
    {"name": "K-Startup（韓國創業振興院）", "source": "kstartup", "url": "https://www.k-startup.go.kr",
     "license": "未載明", "usage": "own-summary"},
    {"name": "Zindi", "source": "zindi", "url": "https://zindi.africa", "license": "未載明", "usage": "own-summary"},
    {"name": "CompeteHub 賽事通", "source": "competehub", "url": "https://www.competehub.dev/zh/competitions",
     "license": TOS_LICENSE, "usage": "link-only", "tos_restricted": True},
    {"name": "yangmao.ai 羊毛追蹤器", "source": "yangmao", "url": "https://yangmao.ai/zh/deals/",
     "license": TOS_LICENSE, "usage": "link-only", "tos_restricted": True},
]
USAGE = {a["source"]: a["usage"] for a in ATTRIBUTION}
DESC_MAX_OWN = 200
# 每天都會變的相對時間字串：留著會讓每日 data 出現假差異，所以整合時拿掉
# 階段 C 的來源逐一查過：只有參賽人數／隊伍數（modelscope、aistudio、zindi 的 participants、tianchi 的 teams）每天會變
VOLATILE_EXTRA = {"yourator": ("last_active",), "devpost": ("time_left",),
                  "modelscope": ("participants",), "aistudio": ("participants",), "zindi": ("participants",),
                  "tianchi": ("teams",)}
# own-summary／link-only 來源的 extra 只留結構化欄位：白名單鍵（網址類允許超過 80 字）＋其餘的短值（非字串，或 ≤ 80 字）。
EXTRA_KEEP = {
    "kind", "platform", "region_raw", "license", "license_limited", "ai_specific", "published", "posted",
    "deadline_kind", "deadline_local", "deadline_tz", "platform_end", "data_date", "first_fetched",
    "prize_twd", "grant_twd", "prize_cny", "amount_cny", "prize_usd", "prize_currency", "prize_amount_raw",
    "amount", "amount_min", "currency", "currency_code", "reward_raw", "status", "confirmed", "curated", "rolling",
    "lang", "organizer", "organizers", "organization", "sponsor", "funder", "fund", "agency", "area",
    "participants", "submissions", "member_limit", "registration_type", "match_type", "is_series", "visual_tab",
    "period", "image", "official_url", "apply_url", "signup_url", "ifs_competition_id", "opportunity_type",
    "class_starts", "hours", "fee", "price", "branch", "list_only", "token", "support_field", "business_class",
    "nedo_field", "category", "attribution", "editions", "dropped_on"}
EXTRA_ALWAYS_DROP = {"award_text", "note", "ai_note"}      # 原文自由文字：就算很短也不公開


def strip_extra(extra):
    """extra 只留白名單鍵或短值；自由文字原文拿掉（list／dict 裡超過 80 字的字串也濾掉，網址例外）。回傳新 dict。
    判斷與 scripts/validate.py 的 long_extra_text（斷言 4c）共用 fetch.common.has_long_text／strip_long_text。"""
    out = {}
    for k, v in (extra or {}).items():
        if k in EXTRA_ALWAYS_DROP:
            continue
        if has_long_text(v):
            v = strip_long_text(v)
            if v is None or (v == [] or v == {}):
                continue
        out[k] = v
    return out


def apply_usage(name, items, private=None):
    """依 ATTRIBUTION 的 usage 統一收斂內容（轉接器自己做了也沒關係，這裡是最後一道）。
    link-only：description、eligibility 清成 None，value 保留（薪資、金額是事實）。
    own-summary：description、eligibility 清成 None（extra.curated 的人工清單例外：保留，description 截 200 字），
    extra 只留結構化欄位（strip_extra）。清掉之前把原文放進 private（{refs[0]: {"description":…, "eligibility":…}}，只留本機）。
    student_only、extra.ai_specific 這類從原文推導的旗標，在 audience_filter／轉接器裡已經算好，這裡不會再碰。"""
    usage = USAGE.get(name, "full")
    for it in items:
        for k in VOLATILE_EXTRA.get(name, ()):
            (it.get("extra") or {}).pop(k, None)
        if usage == "full":
            continue
        curated = bool((it.get("extra") or {}).get("curated"))
        it["extra"] = strip_extra(it.get("extra"))
        if usage == "link-only":
            it["description"] = None
            it["eligibility"] = None
        elif curated:
            if it.get("description") and len(it["description"]) > DESC_MAX_OWN:
                it["description"] = it["description"][:DESC_MAX_OWN - 1].rstrip() + "…"
        else:
            text = {k: it[k] for k in ("description", "eligibility") if it.get(k)}
            if text and private is not None:
                private[it["refs"][0]] = text
            it["description"] = None
            it["eligibility"] = None
    return items


def atomic_write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n")
    os.replace(tmp, path)


def write_status(level, message, name="daily-fetch"):
    """給專案看板讀的健康回報（data/status.json）；message 單句、120 字內。"""
    import datetime as dt
    tw = dt.timezone(dt.timedelta(hours=8))
    atomic_write(DATA / "status.json", {
        "name": name, "level": level, "message": message[:120],
        "updatedAt": dt.datetime.now(tw).replace(microsecond=0).isoformat(), "staleAfterHours": 26})


def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def audience_filter(items):
    """所有轉接器共用：教師、K-12 方案排除；只限學生的收錄並標 student_only（前端預設隱藏）。"""
    out = []
    for i in items:
        aud = audience_of(i)
        if aud == "exclude":
            continue
        # 重讀快照時（描述已被 usage 規則清掉）保留舊標記；標題明確限學生、中文資格說明限定學生的也標（只會 False → True）
        i["student_only"] = (bool(i.get("student_only")) or aud == "student" or title_student_only(i.get("title"))
                             or is_cjk_student_eligibility(i.get("eligibility")))
        out.append(i)
    return out


# 轉接器把真正的地區放在 extra.region_raw（region 先填 other）：整合時統一對回 schema 詞彙
REGION_RAW = {"eu": "europe", "europe": "europe", "japan": "asia", "korea": "asia", "singapore": "asia", "asia": "asia",
              "uk": "uk", "africa": "other", "global": "global"}


def apply_region_raw(items):
    for it in items:
        raw = str((it.get("extra") or {}).get("region_raw") or "").strip().lower()
        if raw in REGION_RAW:
            it["region"] = [REGION_RAW[raw]]
    return items


def scrub_items(items):
    """所有來源的公開文字拿掉聯絡資訊（電話、email、聯絡人字句），見 fetch.common.scrub_contact。
    value（item 與 sources[]）是額度、金額這類短文字：只清 email（scrub_email），不動數字。"""
    for it in items:
        for k in ("description", "eligibility"):
            if it.get(k):
                it[k] = scrub_contact(it[k])
        if it.get("value"):
            it["value"] = scrub_email(it["value"])
        for src in it.get("sources") or []:
            if isinstance(src, dict) and src.get("value"):
                src["value"] = scrub_email(src["value"])
    return items


def prepare(name, items, private=None):
    """audience_filter／region 要看原文，所以排在 apply_usage（清掉 own-summary 原文）之前。
    private（dict）會收到 own-summary 來源的原文，見 apply_usage。"""
    return apply_usage(name, scrub_items(apply_region_raw(audience_filter(items))), private)


class SourceTimeout(RuntimeError):
    pass


def run_budgeted(fn, seconds, what="來源"):
    """在 daemon 執行緒裡跑 fn()，最多等 seconds 秒；逾時丟 SourceTimeout（執行緒留在背景，行程結束時一併丟掉）。"""
    box = {}

    def target():
        try:
            box["ok"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["err"] = e

    th = threading.Thread(target=target, daemon=True)
    th.start()
    th.join(seconds)
    if th.is_alive():
        raise SourceTimeout(f"逾時 {seconds:g} 秒")
    if "err" in box:
        raise box["err"]
    return box["ok"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="逗號分隔的來源名稱（其他來源沿用上一版資料）")
    args = ap.parse_args()
    wanted = args.only.split(",") if args.only else SOURCES

    t0, fetched_at, day = time.time(), now_iso(), today()
    prev = load_json(DATA / "data.json", {"items": []})
    had_prev = bool(prev.get("items"))
    # 來源已被移除（不在 SOURCES）的項目直接清掉，不算「消失」
    prev_items, removed_ids = merge.drop_removed_sources(prev.get("items", []), SOURCES)
    reviews = load_json(ROOT / "review.json", {})
    prev_run_all = load_json(DATA / "run.json", {})
    prev_run = {s["name"]: s for s in prev_run_all.get("sources", [])}

    raw, status, failed = [], [], set()
    private_new = {}                       # own-summary 來源這次抓到的原文（只留本機 .cache/private_text.json）
    for name in SOURCES:
        snap = DATA / "sources" / f"{name}.json"
        if name not in wanted:
            last = prepare(name, load_json(snap, None) or [])   # 沒跑的來源：用上一份原始輸出照常合併
            if last:
                raw += last
            else:
                failed.add(name)
            if name in prev_run:
                status.append(dict(prev_run[name], skipped=True))
            continue
        s0 = time.time()
        try:
            if name in os.environ.get("AIINTEL_FAIL", "").split(","):   # 測試用：模擬某來源掛掉
                raise RuntimeError("AIINTEL_FAIL 模擬失敗")
            left = FETCH_BUDGET_SEC - (time.time() - t0)
            if left <= 0:
                raise SourceTimeout(f"整體逾時：每日抓取已超過 {FETCH_BUDGET_SEC:g} 秒，這個來源沒跑")
            mod = importlib.import_module(f"fetch.sources.{name}")
            budget = min(SOURCE_BUDGETS.get(name, SOURCE_BUDGET_SEC), left)
            got = prepare(name, run_budgeted(lambda: mod.fetch(fetched_at), budget), private_new)
            if not got and name not in ALLOW_EMPTY:
                raise RuntimeError("回傳 0 筆")
            partial = [str(x)[:200] for x in (getattr(mod, "ERRORS", None) or [])]   # 子來源／個別頁失敗（已沿用舊資料）
            raw += got
            atomic_write(snap, got)
            status.append({"name": name, "status": "ok", "count": len(got),
                           "ms": int((time.time() - s0) * 1000), "at": fetched_at, **({"partial": partial} if partial else {})})
            for m in partial:
                print(f"    ⚠ {name} 部分失敗：{m}")
            print(f"  ✓ {name:14s} {len(got):5d} 筆  {time.time() - s0:5.1f}s")
        except Exception as e:  # noqa: BLE001
            failed.add(name)
            status.append({"name": name, "status": "failed", "error": str(e)[:300], "count": 0,
                           "ms": int((time.time() - s0) * 1000), "at": fetched_at,
                           "last_ok": prev_run.get(name, {}).get("at") if prev_run.get(name, {}).get("status") == "ok"
                           else prev_run.get(name, {}).get("last_ok")})
            last = prepare(name, load_json(snap, None) or [])
            if last:                           # 有上一份原始輸出 → 照常合併，不會被誤判成消失
                raw += last
                failed.discard(name)
                status[-1]["used_snapshot"] = len(last)
            print(f"  ✗ {name:14s} 失敗：{e}{'（改用上一份 ' + str(len(last)) + ' 筆）' if last else ''}")

    aliases = merge.load_aliases()
    items = merge.dedupe(raw, aliases)
    items, new_ids = merge.assign_ids(items, prev_items, day)
    items, gone_ids = merge.carry_gone(items, prev_items, day, failed)
    items = merge.finalize(items, day, reviews)
    if removed_ids:
        print(f"  清掉來源已移除的項目 {len(removed_ids)} 筆（不算消失）")

    # 當日差異（同一天重跑會累加，不會歸零）
    hist_path = DATA / "history" / f"{day}.json"
    hist = load_json(hist_path, {"date": day, "added": [], "gone": []})
    ids_now = {i["id"] for i in items}
    added_today = sorted({i["id"] for i in items if i["first_seen_at"] == day} | (set(hist["added"]) & ids_now))
    gone_today = sorted(({i["id"] for i in items if i.get("gone_at") == day} | set(hist["gone"])) - removed_ids)
    # 首次建立的那一天都算 bootstrap（同日重跑不會把全部標成「今日新增」）
    bootstrap = not had_prev or bool(hist.get("bootstrap"))

    counts = {}
    for it in items:
        c = counts.setdefault(it["category"], {"active": 0, "expired": 0, "gone": 0})
        c[it["status"]] += 1
    warnings = quality_warnings(items, prev_run_all, status)
    data = {
        "meta": {
            "generated_at": fetched_at, "version": 2, "today": day, "bootstrap": bootstrap,
            "counts": counts, "total": len(items),
            "added_today": len(added_today) if not bootstrap else 0,
            "gone_today": len(gone_today),
            "sources": status, "attribution": ATTRIBUTION, "warnings": warnings,
        },
        "items": items,
    }
    errs = validate(data)
    if errs:
        print("✗ schema 驗證失敗，不寫入：")
        for e in errs[:20]:
            print("   ", e)
        write_status("fail", f"schema 驗證失敗：{errs[0]}")
        sys.exit(1)

    save_private(private_new, items)
    atomic_write(DATA / "data.json", data)
    atomic_write(DATA / "run.json", {"generated_at": fetched_at, "sources": status, "warnings": warnings,
                                     "coverage": coverage(items)})
    atomic_write(hist_path, {"date": day, "bootstrap": bootstrap,
                             "added": [] if bootstrap else added_today, "gone": gone_today})

    failed_names = sorted(x["name"] for x in status if x["status"] == "failed")
    soon = sum(1 for i in items if i["status"] == "active" and i.get("claim_deadline")
               and i["claim_deadline"] <= _plus(day, 7))
    print(f"\n摘要 {day}：共 {len(items)} 筆｜本次新增 {len(new_ids) if had_prev else '首次建立'}"
          f"｜本次消失 {len(gone_ids)}｜7 天內截止 {soon}｜失敗來源 {failed_names or '無'}"
          f"｜{time.time() - t0:.1f}s")
    for w in warnings:
        print(f"   ⚠ {w}")
    for cat, c in sorted(counts.items()):
        print(f"   {cat:10s} 有效 {c['active']:4d}  過期 {c['expired']:4d}  消失 {c['gone']:3d}")
    ran_failed = [x["name"] for x in status if x["status"] == "failed" and not x.get("skipped") and x["name"] in wanted]
    reused = all(x.get("used_snapshot") for x in status if x["name"] in failed_names)
    partial_msgs = [partial_message(x) for x in status if x.get("partial") and x["status"] == "ok" and not x.get("skipped")]
    if ran_failed and len(ran_failed) == len([n for n in SOURCES if n in wanted]):
        write_status("fail", f"本次要跑的來源全部失敗：{'、'.join(ran_failed)}")
    elif failed_names or partial_msgs:
        msg = [f"來源失敗：{'、'.join(failed_names)}" + ("（沿用上一份）" if reused else "")] if failed_names else []
        write_status("warn", "；".join(msg + partial_msgs))
    elif warnings:
        write_status("warn", warnings[0])
    else:
        write_status("ok", f"共 {len(items)} 筆，新增 {len(new_ids) if had_prev else '首次建立'}、消失 {len(gone_ids)}")
    if ran_failed and len(ran_failed) == len([n for n in SOURCES if n in wanted]):
        sys.exit(2)          # 這次要跑的來源全部失敗才回非 0（--only 成功跑完不算）


def save_private(private_new, items):
    """own-summary 來源的原文寫進 .cache/private_text.json（合併舊檔；只留目前還在資料裡的項目；沒變就不寫）。
    這次沒抓到原文的項目（來源失敗沿用快照、快照裡原文已清掉）保留舊檔裡的那一筆。"""
    old = load_private_text()
    live = {f"{s['name']}:{s['ref']}" for it in items for s in it.get("sources") or []}
    new = {k: v for k, v in {**old, **private_new}.items() if k in live}
    if new != old:
        save_private_text(new)


def partial_message(st):
    """status 裡 partial 的來源 → 一句話，例如「cn_grants 部分失敗：ncsti」（取各訊息「：」前的標籤）。"""
    labels = list(dict.fromkeys(m.split("：", 1)[0].strip() for m in st["partial"]))
    return f"{st['name']} 部分失敗：{'、'.join(labels)}"


def _plus(day, n):
    import datetime as dt
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


if __name__ == "__main__":
    main()
