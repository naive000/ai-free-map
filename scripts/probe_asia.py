#!/usr/bin/env python3
"""探測 fetch/sources/{nedo,kstartup,zindi}.py：python3 scripts/probe_asia.py（AIINTEL_OFFLINE=1 只讀快取）。
各來源呼叫兩次，檢查 ref 唯一、title／url 必填、claim_deadline 為 None 或 ≥ 今天、兩次 ref 集合相同。
某來源 raise 會印出來並讓整支腳本以非 0 結束（不會當成功）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch.common import now_iso, today  # noqa: E402
from fetch.sources import kstartup, nedo, zindi  # noqa: E402

EXPECT = {"nedo": ("grant", "grant"), "kstartup": ("grant", "grant"), "zindi": ("hackathon", "contest")}
REGION = {"nedo": ["other"], "kstartup": ["other"], "zindi": ["global"]}
ALLOW_ZERO = {"nedo": True, "kstartup": True, "zindi": True}   # 正常但 0 筆符合時不當失敗（只印警告）


def check(mod):
    name = mod.NAME
    items = mod.fetch(now_iso())
    again = mod.fetch(now_iso())
    day, n = today(), len(items)
    print(f"\n=== {name}：{n} 筆（今天 {day}）===")
    for i in items[:10]:
        print(f"  - {i['title'][:60]}")
        print(f"      截止 {i['claim_deadline']} | 金額 {i['value']} | 資格 {(i['eligibility'] or '')[:60]!r}")
        print(f"      {i['url']}")
    refs = [i["refs"][0] for i in items]
    assert len(set(refs)) == n, f"{name}: ref 有重複"
    assert n <= 40, f"{name}: 超過 40 筆"
    if n == 0:
        assert ALLOW_ZERO[name], f"{name}: 0 筆"
        print(f"  [警告] {name} 0 筆（允許）")
    cat, kind = EXPECT[name]
    for i in items:
        assert i["title"] and i["url"].startswith("http"), f"{name}: 缺 title/url：{i['refs']}"
        assert i["claim_deadline"] is None or i["claim_deadline"] >= day, f"{name}: 已截止 {i['refs']} {i['claim_deadline']}"
        assert i["category"] == cat and i["extra"].get("kind") == kind, f"{name}: category/kind 不對 {i['refs']}"
        assert i["region"] == REGION[name], f"{name}: region {i['region']}"
        assert i["extra"].get("region_raw") and i["extra"].get("lang") and i["extra"].get("license"), f"{name}: extra 缺欄位"
        assert not i["description"] or len(i["description"]) <= 300, f"{name}: description > 300 字"
        assert not i["eligibility"] or len(i["eligibility"]) <= 300, f"{name}: eligibility > 300 字"
        assert i["prize_usd"] is None or i["extra"].get("currency") == "USD", f"{name}: prize_usd 但幣別不是 USD"
    assert set(refs) == {i["refs"][0] for i in again}, f"{name}: 兩次 ref 集合不同"
    if n:
        pct = lambda k: f"{sum(1 for i in items if k(i))}/{n}"
        print(f"  有截止日 {pct(lambda i: i['claim_deadline'])}｜有金額 {pct(lambda i: i['value'])}｜有資格文字 {pct(lambda i: i['eligibility'])}")
    return items


def main():
    for mod in (nedo, kstartup, zindi):
        check(mod)
    print("\nOK")


if __name__ == "__main__":
    main()
