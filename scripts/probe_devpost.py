#!/usr/bin/env python3
"""探測 fetch/sources/devpost.py：python3 scripts/probe_devpost.py（AIINTEL_OFFLINE=1 只讀快取）。"""
import collections
import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch.common import now_iso, today  # noqa: E402
from fetch.sources import devpost  # noqa: E402


def main():
    items = devpost.fetch(now_iso())
    again = devpost.fetch(now_iso())
    n = len(items)
    refs = [i["refs"][0] for i in items]
    print(f"筆數 {n}")
    print("地區分布", dict(collections.Counter(r for i in items for r in i["region"])))
    print("mode 分布", dict(collections.Counter(i["mode"] for i in items)))
    with_dl = [i for i in items if i["claim_deadline"]]
    print(f"有截止日 {len(with_dl)}/{n} = {len(with_dl) / n:.0%}")
    print("前 5 筆：")
    for i in items[:5]:
        print(f"  {i['title'][:60]} | {i['claim_deadline']} | {i['value']} | {i['prize_usd']} | {i['region']} | {i['url']}")

    assert n >= 20, f"筆數 {n} < 20"
    assert len(set(refs)) == n, "ref 有重複"
    assert all(i["url"] and i["title"] for i in items), "有缺 url 或 title"
    assert len(with_dl) / n >= 0.8, "有截止日比例 < 80%"
    floor = (dt.date.fromisoformat(today()) - dt.timedelta(days=1)).isoformat()
    stale = [(i["title"], i["claim_deadline"]) for i in with_dl if i["claim_deadline"] < floor]
    assert not stale, f"有過期截止日：{stale[:5]}"
    assert set(refs) == {i["refs"][0] for i in again}, "兩次抓取 ref 集合不同"
    print("OK：所有斷言通過（連抓兩次 ref 集合相同）")


if __name__ == "__main__":
    main()
