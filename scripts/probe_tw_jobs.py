#!/usr/bin/env python3
"""台灣培訓補助／職缺轉接器（ttms、taiwanjobs、yourator）的實跑驗證。

用法：python3 scripts/probe_tw_jobs.py            # 連網，每個來源連跑兩次比較 ref 集合
      AIINTEL_OFFLINE=1 python3 scripts/probe_tw_jobs.py   # 只讀 .cache，可重現
斷言：ref 不重複；每筆有 title 與 url；region = ["taiwan"]；claim_deadline 為 None 或 ≥ 今天；
yourator 的 description 是 None；item 裡沒有電話／email 樣式的字串。
不寫任何檔案；任何斷言失敗或來源 raise 都以非 0 結束。"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fetch.common import now_iso, today  # noqa: E402
from fetch.sources import taiwanjobs, ttms, yourator  # noqa: E402

PHONE = re.compile(r"(?<![\w.])(?:\+?886[-\s]?)?(?:\(?0\d{1,2}\)?[-\s]?\d{3,4}[-\s]?\d{3,4}|09\d{2}[-\s]?\d{3}[-\s]?\d{3})(?![\w])")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
TTMS_EXPECTED = [   # 2026-12-08 研究時「報名中」的 AI 班（標題關鍵片段, 地點關鍵字, 開訓日）
    ("生成式AI與AI Agent實戰班", "新北市", "2026-12-18"),
    ("生成式AI數位行銷實戰班第02期", "臺南市", "2026-12-16"),
    ("企業數位轉型AI自動化數據應用人才培訓第02期", "臺南市", "2026-12-17"),
]


def strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from strings(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from strings(v)


def check(mod, items, day):
    refs = [it["sources"][0]["ref"] for it in items]
    assert len(refs) == len(set(refs)), f"{mod.NAME}: ref 重複 {len(refs) - len(set(refs))} 筆"
    for it in items:
        assert it["title"] and it["url"].startswith("http"), f"{mod.NAME}: 缺 title／url：{it['title']!r}"
        assert it["region"] == ["taiwan"], f"{mod.NAME}: region={it['region']}"
        assert it["category"] == "grant", f"{mod.NAME}: category={it['category']}"
        assert it["prize_usd"] is None, f"{mod.NAME}: prize_usd 不是 None"
        assert it["claim_deadline"] is None or it["claim_deadline"] >= day, \
            f"{mod.NAME}: 已過期 {it['title']!r} {it['claim_deadline']}"
        assert it["extra"].get("kind") in ("training", "job"), f"{mod.NAME}: extra.kind={it['extra'].get('kind')}"
        if mod is yourator:
            assert it["description"] is None, "yourator: description 不是 None"
            assert it["extra"].get("license") == "link-only" and it["extra"].get("license_limited") is True
            assert it["claim_deadline"] is None
        for s in strings(it):
            assert not EMAIL.search(s), f"{mod.NAME}: 疑似 email：{EMAIL.search(s).group(0)!r}"
            m = PHONE.search(s)
            assert not m, f"{mod.NAME}: 疑似電話：{m.group(0)!r} 在 {s[:80]!r}"
    return refs


def show(items):
    for it in items[:10]:
        print(f"  - {it['title'][:56]} | {it['provider'][:28]} | {it['claim_deadline']} | {it['value']} | {it['url']}")


def main():
    day, fails = today(), []
    print(f"今天 {day}")
    for mod in (ttms, taiwanjobs, yourator):
        print(f"\n== {mod.NAME}")
        try:
            runs = []
            for k in (1, 2):
                items = mod.fetch(now_iso())
                runs.append(check(mod, items, day))
                if k == 1:
                    first = items
                    print(f"第 1 次：{len(items)} 筆")
                    show(items)
            a, b = set(runs[0]), set(runs[1])
            print(f"第 2 次：{len(runs[1])} 筆；兩次 ref 集合：交集 {len(a & b)}、只在第 1 次 {len(a - b)}、只在第 2 次 {len(b - a)}"
                  f"；順序{'相同' if runs[0] == runs[1] else '不同'}")
            if mod is ttms:
                print("  標準答案核對：")
                for key, loc, start in TTMS_EXPECTED:
                    hit = [it for it in first if key in it["title"] and loc in (it["location"] or "")
                           and it["extra"].get("class_starts") == start]
                    print(f"    {'OK ' if hit else '缺 '} {key} / {loc} / 開訓 {start}"
                          + (f" / 報名截止 {hit[0]['claim_deadline']} / {hit[0]['value']}" if hit else ""))
                    if not hit:
                        fails.append(f"ttms 缺標準答案：{key}")
                print("  eligibility 範例：", first[0]["eligibility"] if first else None)
            if mod is yourator:
                print("  extra.last_active 範例：", first[0]["extra"].get("last_active") if first else None)
        except (AssertionError, RuntimeError) as e:
            print(f"  失敗：{type(e).__name__}：{e}")
            fails.append(f"{mod.NAME}: {e}")
    print("\n結果：" + ("全部通過" if not fails else "有失敗 → " + "；".join(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
