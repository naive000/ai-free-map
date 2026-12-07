#!/usr/bin/env python3
"""探測歐洲三個補助轉接器（eu_ft、innovate_uk、nlnet）：python3 scripts/probe_europe.py
（AIINTEL_OFFLINE=1 只讀 .cache，可重現）。每個來源印筆數與前 10 筆，連抓兩次比對 ref 集合。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch.common import now_iso, today  # noqa: E402
from fetch.sources import eu_ft, innovate_uk, nlnet  # noqa: E402

SOURCES = [eu_ft, innovate_uk, nlnet]


def check(mod):
    items = mod.fetch(now_iso())
    again = mod.fetch(now_iso())
    n = len(items)
    refs = [i["sources"][0]["ref"] for i in items]
    day = today()
    print(f"\n===== {mod.NAME}：{n} 筆 =====")
    for i in items[:10]:
        print(f"  {i['title'][:70]}\n    截止 {i['claim_deadline']} | 金額 {i['value']} | 資格 {(i['eligibility'] or '')[:60]!r}\n    {i['url']}")
    if n:
        dl = sum(1 for i in items if i["claim_deadline"])
        val = sum(1 for i in items if i["value"])
        el = sum(1 for i in items if i["eligibility"])
        print(f"  有截止日 {dl}/{n}={dl / n:.0%}｜有金額 {val}/{n}={val / n:.0%}｜有資格文字 {el}/{n}={el / n:.0%}")
    assert len(set(refs)) == n, f"{mod.NAME}: ref 有重複"
    assert all(i["title"] and i["url"] for i in items), f"{mod.NAME}: 有缺 title 或 url"
    assert all(i["category"] == "grant" and i["extra"].get("kind") == "grant" for i in items), f"{mod.NAME}: category/kind 不對"
    assert all(i["claim_deadline"] is None or i["claim_deadline"] >= day for i in items), f"{mod.NAME}: 有過期截止日"
    assert all(i["prize_usd"] is None for i in items), f"{mod.NAME}: prize_usd 應為 None"
    assert all(i["extra"].get("region_raw") and i["extra"].get("license") for i in items), f"{mod.NAME}: 缺 region_raw/license"
    assert set(refs) == {i["sources"][0]["ref"] for i in again}, f"{mod.NAME}: 兩次抓取 ref 集合不同"
    print(f"  OK：斷言通過（連抓兩次 ref 集合相同）")
    return n


def main():
    failed = 0
    for mod in SOURCES:
        try:
            check(mod)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"\n===== {mod.NAME}：失敗 =====\n  {type(e).__name__}: {e}")
    if failed:
        sys.exit(1)
    print("\n全部通過")


if __name__ == "__main__":
    main()
