#!/usr/bin/env python3
"""實跑台灣競賽轉接器（bhuntr、KKTIX）：印筆數與每筆內容，並斷言基本品質。
用法：
  python3 scripts/probe_tw_contests.py            連網（寫入 .cache）
  AIINTEL_OFFLINE=1 python3 scripts/probe_tw_contests.py   只讀 .cache（驗證可重現）
最後一行 REFS 是兩個來源的 ref 集合雜湊，連跑兩次應相同。
"""
import hashlib
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch.common import now_iso, today  # noqa: E402
from fetch.sources import bhuntr, kktix  # noqa: E402

# 2026-12-08 實測時還開放的 bhuntr 競賽（頁面與簡章核對過）：id → (名稱關鍵字, 預期截止日, 預期金額字樣)
BHUNTR_EXPECTED = {
    "AIforPets": ("AI for Pets", "2027-01-06", "40 萬"),
    "8xlybqqrb1bq0ff7bo": ("反詐騙", "2027-02-21", "萬"),
    "5y65s67d4cen0lu3ew": ("TSMC", "2026-12-27", None),
    "v5czmtqmifcpnosv36": ("全國創意與智慧科技競賽", "2027-03-11", None),
}


def check(name, items, day):
    refs = [i["sources"][0]["ref"] for i in items]
    assert len(refs) == len(set(refs)), f"{name}: ref 重複 {sorted(r for r in set(refs) if refs.count(r) > 1)}"
    for i in items:
        assert i["title"], f"{name}: 缺 title {i['refs']}"
        assert i["url"], f"{name}: 缺 url {i['refs']}"
        assert i["region"] == ["taiwan"], f"{name}: region={i['region']} {i['refs']}"
        d = i["claim_deadline"]
        assert d is None or d >= day, f"{name}: 截止日已過 {d} {i['refs']}"
        assert i["extra"].get("kind") == "contest", f"{name}: extra.kind {i['refs']}"
        assert len(i["description"] or "") <= 600, f"{name}: description 超過 600 字 {i['refs']}"
        assert len(i["eligibility"] or "") <= 300, f"{name}: eligibility 超過 300 字 {i['refs']}"
        assert i["_source"] == name
    return refs


def show(items):
    for i in items:
        print(f"  - {i['title']}\n      ref={i['sources'][0]['ref']}  claim_deadline={i['claim_deadline']}  "
              f"value={i['value']!r}  prize_usd={i['prize_usd']}  provider={i['provider']}\n      {i['url']}")


def kktix_selftest():
    """不連網：用合成 atom 驗 KKTIX 的比賽／AI 過濾（真實 feed 今天可能 0 筆符合，光看輸出驗不到過濾邏輯）。"""
    def entry(n, title, summary, time_line):
        return (f"<entry><id>tag:kktix.com,2005:Event/{n}</id><link rel='alternate' type='text/html' "
                f"href='https://x{n}.kktix.cc/events/e{n}'/><title>{title}</title><summary>{summary}</summary>"
                f"<content type='html'>時間：{time_line}\n地點：台北</content><author><name>主辦{n}</name></author></entry>")
    far = "2027/03/01 09:00(+0800) ~ 2027/03/02 18:00(+0800)"
    past = "2025/03/01 09:00(+0800) ~ 2025/03/02 18:00(+0800)"
    feed = ("<feed xmlns='http://www.w3.org/2005/Atom'>"
            + entry(1, "2027 AI 黑客松", "48 小時組隊開發", far)
            + entry(2, "生成式 AI 創作大賽徵件", "獎金 10 萬", far)
            + entry(3, "AI 黑客松入門工作坊", "教你參加黑客松", far)
            + entry(4, "AI 應用課程", "講師帶你做專案，結業可參加競賽", far)
            + entry(5, "台北馬拉松", "跑步大賽", far)
            + entry(6, "舊的 AI 黑客松", "已結束", past)
            + "</feed>")
    ens = kktix._parse_feed(feed)
    assert len(ens) == 6 and ens[0]["starts"] == "2027-03-01T09:00:00+08:00" and ens[0]["place"] == "台北", ens[0]
    from fetch.common import is_ai_related
    kept = [e["id"][-1] for e in ens if is_ai_related(e["title"], e["summary"]) and kktix._is_contest(e)]
    assert kept == ["1", "2", "6"], kept                 # 3 是工作坊、4 是課程、5 不是 AI；6 的過期由 fetch() 的日期檢查處理
    assert kktix._ref(ens[0]) == "Event/1"
    print("kktix selftest OK（合成 atom：保留 1、2、6；排除 工作坊／課程／非 AI）")


def main():
    day, fetched_at = today(), now_iso()
    print(f"today={day}")
    kktix_selftest()
    all_refs = []
    for mod in (bhuntr, kktix):
        t0 = time.time()
        items = mod.fetch(fetched_at)
        refs = check(mod.NAME, items, day)
        all_refs += [f"{mod.NAME}:{r}" for r in refs]
        has = sum(1 for i in items if i["claim_deadline"])
        print(f"\n[{mod.NAME}] {len(items)} 筆（{time.time() - t0:.0f}s）；claim_deadline 有 {has}、None {len(items) - has}")
        if hasattr(mod.fetch, "last_stats"):
            print("  stats:", mod.fetch.last_stats)
        show(items)
        if mod is bhuntr:
            assert len(items) >= 5, f"bhuntr 預期 >= 5 筆，只有 {len(items)}"
            by = {i["sources"][0]["ref"]: i for i in items}
            print("\n  預期 vs 抓到（2026-12-08 人工核對的截止日與金額）：")
            for ref, (kw, dl, val) in BHUNTR_EXPECTED.items():
                i = by.get(ref)
                got = (i["claim_deadline"], i["value"]) if i else None
                ok = bool(i) and kw in i["title"] and i["claim_deadline"] == dl and (val is None or val in (i["value"] or ""))
                print(f"    {'OK ' if ok else 'DIFF'} {kw}: 預期截止 {dl}{' / ' + val if val else ''}；抓到 {got}")
    print("\nREFS", hashlib.sha1("\n".join(sorted(all_refs)).encode()).hexdigest()[:12], len(all_refs))
    print("ALL OK")


if __name__ == "__main__":
    main()
