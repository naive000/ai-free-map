#!/usr/bin/env python3
"""AI 動態管線：跑 fetch/signals/* → 合併進 data/signals.json（保留 30 天、原子寫入）。

獨立於 fetch.py。環境變數：AIINTEL_OFFLINE=1（只讀 .cache）、AIINTEL_FAIL=openrouter,hn、AIINTEL_TODAY=YYYY-MM-DD。
用法：python3 signals.py [--official-hours N]
  官方來源（anthropic/openai/olshansk）窗口預設 36 小時；第一次跑（還沒有 signals.json）放寬成 168 小時，
  讓動態牆一開始就有內容。
"""
import argparse
import datetime as dt
import importlib
import json
import os
import sys
import time
from pathlib import Path

from fetch.common import now_iso, today

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "signals.json"
STATE = ROOT / "data" / "signals_state"
SOURCES = ["openrouter", "anthropic", "openai", "olshansk", "hf", "hn", "pages"]
KEEP_DAYS = 30
PER_KIND, PER_DAY = 5, 15
PRIORITY_KINDS = {"free_added", "free_removed", "price_drop", "page_change"}
FIRST_RUN_OFFICIAL_H = 168


def atomic_write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n")
    os.replace(tmp, path)


def load_json(path, default=None):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def load_state(name):
    return load_json(STATE / f"{name}.json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--official-hours", type=int, help="官方來源窗口（小時）；預設 36，首次執行 168")
    args = ap.parse_args()

    t0, day = time.time(), today()
    prev = load_json(OUT, None)
    real_now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    ctx = {
        "now": real_now, "real_now": real_now, "now_iso": now_iso(), "today": day, "load_state": load_state,
        "official_h": args.official_hours or (36 if prev else FIRST_RUN_OFFICIAL_H),
        "fail": {x.strip() for x in os.environ.get("AIINTEL_FAIL", "").split(",") if x.strip()},
    }

    prev_items = (prev or {}).get("items", [])
    results, states = [], []
    for name in SOURCES:
        try:
            if name in ctx["fail"]:
                raise RuntimeError("AIINTEL_FAIL 模擬失敗")
            for r in importlib.import_module(f"fetch.signals.{name}").collect(ctx):
                results.append(r)
        except Exception as e:  # noqa: BLE001
            print(f"  ✗ {name:18s} 失敗：{e}")
            results.append({"name": name, "items": [], "last_item_at": None, "stale": False,
                            "error": str(e)[:300], "state": None})

    # 合併：保留 30 天內的舊 items，date 一律以第一次出現為準
    cutoff = (dt.date.fromisoformat(day) - dt.timedelta(days=KEEP_DAYS)).isoformat()
    items = {i["id"]: i for i in prev_items if cutoff <= i.get("date", "") <= day}   # 晚於 today 的（模擬跑留下的）一併丟掉
    today_kind = {}
    for i in items.values():
        if i["date"] == day:
            today_kind[i["kind"]] = today_kind.get(i["kind"], 0) + 1
    fresh = {}
    for r in results:
        for c in r["items"]:
            if c["id"] not in items:
                fresh.setdefault(c["id"], c)
    by_kind = {}
    for c in fresh.values():
        by_kind.setdefault(c["kind"], []).append(c)
    picked = []
    for kind, lst in by_kind.items():
        lst.sort(key=lambda c: (-c["score"], c["published_at"] or "", c["id"]))
        # 優先類型不套每類上限：state 會照常更新，被截掉的訊號之後不會再出現
        picked += lst if kind in PRIORITY_KINDS else lst[: max(0, PER_KIND - today_kind.get(kind, 0))]
    picked.sort(key=lambda c: (-c["score"], c["id"]))
    # 免費模型上下架、降價、方案頁變動是「可行動」訊號：只受每類上限，不佔每日總量
    must = [c for c in picked if c["kind"] in PRIORITY_KINDS]
    rest = [c for c in picked if c["kind"] not in PRIORITY_KINDS]
    used = sum(n for k, n in today_kind.items() if k not in PRIORITY_KINDS)
    budget = max(0, PER_DAY - used)
    chosen = must + rest[:budget]
    for c in chosen:
        items[c["id"]] = c
    added = len(chosen)

    ordered = sorted(items.values(), key=lambda i: (i["date"], i["score"], i["id"]), reverse=True)

    counts, newest = {}, {}
    for i in ordered:
        counts[i["source"]] = counts.get(i["source"], 0) + 1
        newest[i["source"]] = max(newest.get(i["source"], ""), i.get("published_at") or i["date"])
    prev_src = {s["name"]: s for s in (prev or {}).get("sources", [])}
    sources = []
    for r in results:
        n = r["name"]
        status = "failed" if r["error"] else ("stale" if r["stale"] else "ok")
        last = r["last_item_at"] or (prev_src.get(n, {}).get("last_item_at") if r["error"] else None) or newest.get(n)
        sources.append({"name": n, "status": status, "count": counts.get(n, 0), "error": r["error"] or r.get("warn"), "last_item_at": last})
        if r["state"]:
            states.append(r["state"])

    failed = [s["name"] for s in sources if s["status"] == "failed"]
    out = {"generated_at": ctx["now_iso"], "today": day, "sources": sources, "items": ordered}
    atomic_write(OUT, out)
    for name, obj in states:                      # 先寫 signals.json 再寫 state；中途掛掉只會重算、不會漏
        atomic_write(STATE / f"{name}.json", obj)

    for s in sources:
        mark = {"ok": "✓", "failed": "✗", "stale": "~"}[s["status"]]
        print(f"  {mark} {s['name']:18s} {s['status']:6s} 留存 {s['count']:3d} 則  最新 {s['last_item_at']}"
              + (f"  {s['error']}" if s["error"] else ""))
    print(f"\n摘要 {day}：共 {len(ordered)} 則｜本次新增 {added}｜失敗來源 {failed or '無'}｜{time.time() - t0:.1f}s")
    if len(failed) == len(sources):
        sys.exit(2)


if __name__ == "__main__":
    main()
