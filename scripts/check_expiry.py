#!/usr/bin/env python3
"""過期下架驗收：把 data/data.json 的項目丟進 merge.finalize，假裝今天是 N 天後（預設 40），
驗每個來源「截止日 < 假的今天」的項目都被標成 expired（或本來就 gone），沒有任何 active 的 claim_deadline 早於假的今天。
純函式測試，不寫檔、不碰 data/。

用法：python3 scripts/check_expiry.py [--days 40]
"""
import argparse
import collections
import copy
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import merge  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=40)
    args = ap.parse_args()
    data = json.loads((ROOT / "data" / "data.json").read_text())
    base = dt.date.fromisoformat(data["meta"]["today"])
    fake = (base + dt.timedelta(days=args.days)).isoformat()
    items = copy.deepcopy(data["items"])
    before = collections.Counter(i["status"] for i in items)
    out = merge.finalize(items, fake, {})
    after = collections.Counter(i["status"] for i in out)
    print(f"今天 {base} → 假裝 {fake}：active {before['active']} → {after['active']}，expired {before['expired']} → {after['expired']}")
    bad = [i["id"] for i in out if i["status"] == "active" and i.get("claim_deadline") and i["claim_deadline"] < fake]
    missed = [i["id"] for i in out if i.get("claim_deadline") and i["claim_deadline"] < fake and i["status"] == "active"]
    per = collections.defaultdict(lambda: [0, 0])
    for i in out:
        if i.get("claim_deadline") and i["claim_deadline"] < fake and i["status"] != "gone":
            for s in {x["name"] for x in i["sources"]}:
                per[s][0] += 1
                per[s][1] += i["status"] == "expired"
    for s, (n, e) in sorted(per.items()):
        print(f"  {s:14s} 截止日已過 {n:4d}  標 expired {e:4d}")
    nodl = collections.Counter()      # 完全沒有截止日的來源：不會過期，是資料本身的性質（職缺、常駐額度），不是漏標
    withdl = {s for i in out for s in {x["name"] for x in i["sources"]} if i.get("claim_deadline")}
    for i in out:
        if i["status"] != "gone":
            for s in {x["name"] for x in i["sources"]} - withdl:
                nodl[s] += 1
    if nodl:
        print("  無截止日的來源（不會過期）：" + "、".join(f"{s} {n}" for s, n in sorted(nodl.items())))
    ok = not bad and not missed and after["expired"] > before["expired"] * 3
    print("✓ 通過" if ok else f"✗ 失敗：仍 active 的過期項目 {bad[:5]}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
