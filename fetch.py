#!/usr/bin/env python3
"""每日抓取入口：跑所有轉接器 → merge → 寫 data/data.json（原子寫入）＋當日差異＋來源狀態。

用法：
  python3 fetch.py                 全部來源
  python3 fetch.py --only freetokens,hackathons
  AIINTEL_OFFLINE=1 python3 fetch.py   只用 .cache（開發用，不連網）
"""
import argparse
import importlib
import json
import os
import sys
import time
from pathlib import Path

import merge
from fetch.common import now_iso, today, audience_of
from scripts.validate import validate, quality_warnings, coverage

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SOURCES = ["freetokens", "aifree", "sourcey", "free_llm", "mnfst", "tokenation", "hackathons", "freebie_radar",
           "superteam", "grants_gov", "nsf"]
# kaggle 轉接器保留在 fetch/sources/kaggle.py，但內部端點對非瀏覽器請求回 reCAPTCHA（2026-11-30 實測），
# 每天都會失敗亮黃條，所以先不排進每日來源；能穩定取得時再加回 SOURCES 並核對欄位。
ALLOW_EMPTY = {"kaggle", "superteam", "nsf"}     # 這些來源回 0 筆是正常結果（沒有未截止的、沒有符合 AI 的）
ATTRIBUTION = [
    {"name": "freetokens", "url": "https://github.com/luongnv89/freetokens"},
    {"name": "aifree.dev", "url": "https://aifree.dev", "license": "CC BY 4.0"},
    {"name": "sourcey/startup-credits", "url": "https://github.com/sourcey/startup-credits"},
    {"name": "Free-LLM", "url": "https://github.com/nejib1/Free-LLM"},
    {"name": "awesome-free-llm-apis", "url": "https://github.com/mnfst/awesome-free-llm-apis"},
    {"name": "tokenation", "url": "https://github.com/precis1onz/tokenation"},
    {"name": "Hackathon-Radar", "url": "https://github.com/SEPURI-SAI-KRISHNA/Hackathon-Radar"},
    {"name": "ai-freebie-radar", "url": "https://github.com/haiying-ai/ai-freebie-radar"},
    {"name": "Superteam Earn", "url": "https://superteam.fun/earn"},
    {"name": "Grants.gov", "url": "https://www.grants.gov"},
    {"name": "NSF Program Announcements", "url": "https://www.nsf.gov/funding"},
]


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
        i["student_only"] = aud == "student"
        out.append(i)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="逗號分隔的來源名稱（其他來源沿用上一版資料）")
    args = ap.parse_args()
    wanted = args.only.split(",") if args.only else SOURCES

    t0, fetched_at, day = time.time(), now_iso(), today()
    prev = load_json(DATA / "data.json", {"items": []})
    prev_items = prev.get("items", [])
    reviews = load_json(ROOT / "review.json", {})
    prev_run_all = load_json(DATA / "run.json", {})
    prev_run = {s["name"]: s for s in prev_run_all.get("sources", [])}

    raw, status, failed = [], [], set()
    for name in SOURCES:
        snap = DATA / "sources" / f"{name}.json"
        if name not in wanted:
            last = audience_filter(load_json(snap, None) or [])   # 沒跑的來源：用上一份原始輸出照常合併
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
            mod = importlib.import_module(f"fetch.sources.{name}")
            got = audience_filter(mod.fetch(fetched_at))
            if not got and name not in ALLOW_EMPTY:
                raise RuntimeError("回傳 0 筆")
            raw += got
            atomic_write(snap, got)
            status.append({"name": name, "status": "ok", "count": len(got),
                           "ms": int((time.time() - s0) * 1000), "at": fetched_at})
            print(f"  ✓ {name:14s} {len(got):5d} 筆  {time.time() - s0:5.1f}s")
        except Exception as e:  # noqa: BLE001
            failed.add(name)
            status.append({"name": name, "status": "failed", "error": str(e)[:300], "count": 0,
                           "ms": int((time.time() - s0) * 1000), "at": fetched_at,
                           "last_ok": prev_run.get(name, {}).get("at") if prev_run.get(name, {}).get("status") == "ok"
                           else prev_run.get(name, {}).get("last_ok")})
            last = audience_filter(load_json(snap, None) or [])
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

    # 當日差異（同一天重跑會累加，不會歸零）
    hist_path = DATA / "history" / f"{day}.json"
    hist = load_json(hist_path, {"date": day, "added": [], "gone": []})
    ids_now = {i["id"] for i in items}
    added_today = sorted({i["id"] for i in items if i["first_seen_at"] == day} | (set(hist["added"]) & ids_now))
    gone_today = sorted({i["id"] for i in items if i.get("gone_at") == day} | set(hist["gone"]))
    # 首次建立的那一天都算 bootstrap（同日重跑不會把全部標成「今日新增」）
    bootstrap = not prev_items or bool(hist.get("bootstrap"))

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

    atomic_write(DATA / "data.json", data)
    atomic_write(DATA / "run.json", {"generated_at": fetched_at, "sources": status, "warnings": warnings,
                                     "coverage": coverage(items)})
    atomic_write(hist_path, {"date": day, "bootstrap": bootstrap,
                             "added": [] if bootstrap else added_today, "gone": gone_today})

    failed_names = sorted(x["name"] for x in status if x["status"] == "failed")
    soon = sum(1 for i in items if i["status"] == "active" and i.get("claim_deadline")
               and i["claim_deadline"] <= _plus(day, 7))
    print(f"\n摘要 {day}：共 {len(items)} 筆｜本次新增 {len(new_ids) if prev_items else '首次建立'}"
          f"｜本次消失 {len(gone_ids)}｜7 天內截止 {soon}｜失敗來源 {failed_names or '無'}"
          f"｜{time.time() - t0:.1f}s")
    for w in warnings:
        print(f"   ⚠ {w}")
    for cat, c in sorted(counts.items()):
        print(f"   {cat:10s} 有效 {c['active']:4d}  過期 {c['expired']:4d}  消失 {c['gone']:3d}")
    ran_failed = [x["name"] for x in status if x["status"] == "failed" and not x.get("skipped") and x["name"] in wanted]
    reused = all(x.get("used_snapshot") for x in status if x["name"] in failed_names)
    if ran_failed and len(ran_failed) == len([n for n in SOURCES if n in wanted]):
        write_status("fail", f"本次要跑的來源全部失敗：{'、'.join(ran_failed)}")
    elif failed_names:
        write_status("warn", f"來源失敗：{'、'.join(failed_names)}" + ("（沿用上一份）" if reused else ""))
    elif warnings:
        write_status("warn", warnings[0])
    else:
        write_status("ok", f"共 {len(items)} 筆，新增 {len(new_ids) if prev_items else '首次建立'}、消失 {len(gone_ids)}")
    if failed_names and len(failed_names) == len(wanted):
        sys.exit(2)          # 全部來源都失敗才回非 0


def _plus(day, n):
    import datetime as dt
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


if __name__ == "__main__":
    main()
