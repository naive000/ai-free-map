#!/usr/bin/env python3
"""探測中國 AI 比賽三個轉接器（魔搭、天池、飛槳 AI Studio）：python3 scripts/probe_cn_contests.py
AIINTEL_OFFLINE=1 只讀 .cache。每個來源連抓兩次，檢查 ref 唯一、欄位、截止日、兩次 ref 集合相同。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch.common import now_iso, today  # noqa: E402
from fetch.sources import aistudio, modelscope, tianchi  # noqa: E402

SOURCES = [modelscope, tianchi, aistudio]
ALLOW_ZERO = {"aistudio"}          # 學習賽以外的賽事全結束時會是 0 筆，不算失敗


def check(mod):
    items = mod.fetch(now_iso())
    stats = dict(mod.STATS)
    again = mod.fetch(now_iso())
    refs = [i["refs"][0] for i in items]
    print(f"\n=== {mod.NAME}：{len(items)} 筆（原始 {stats.get('raw')}，過濾 {', '.join(f'{k} {v}' for k, v in stats.items() if k != 'raw') or '無'}）===")
    for i in items:
        print(f"  - {i['title'][:50]} | {i['claim_deadline']} ({i['extra'].get('deadline_kind')}) | {i['value']} "
              f"| {i['provider']} | {i['url']}")
    assert len(set(refs)) == len(refs), f"{mod.NAME} ref 有重複"
    assert all(i["title"] and i["url"] for i in items), f"{mod.NAME} 有缺 title 或 url"
    assert all(i["url"].startswith("http") for i in items), f"{mod.NAME} url 不是網址"
    assert all(i["region"] == ["china"] for i in items), f"{mod.NAME} region 不是 ['china']"
    assert all(i["category"] == "hackathon" and i["extra"].get("kind") == "contest" and i["extra"].get("platform")
               for i in items), f"{mod.NAME} category／extra 不對"
    assert all(i["_source"] == mod.NAME and i["refs"][0].startswith(mod.NAME + ":") for i in items), f"{mod.NAME} source 不對"
    assert all(i["claim_deadline"] is None or i["claim_deadline"] >= today() for i in items), \
        f"{mod.NAME} 有過期截止日：{[(i['title'], i['claim_deadline']) for i in items if i['claim_deadline'] and i['claim_deadline'] < today()]}"
    assert all(i["prize_usd"] is None for i in items), f"{mod.NAME} prize_usd 應為 None"
    assert all(len(i["description"] or "") <= 600 for i in items), f"{mod.NAME} description 超過 600 字"
    assert set(refs) == {i["refs"][0] for i in again}, f"{mod.NAME} 兩次抓取 ref 集合不同"
    if mod.NAME not in ALLOW_ZERO:
        assert items, f"{mod.NAME} 0 筆（不在允許 0 筆名單）"
    return refs


def main():
    print("今天", today())
    total = {m.NAME: check(m) for m in SOURCES}
    print("\nOK：所有斷言通過", {k: len(v) for k, v in total.items()}, "（連抓兩次 ref 集合相同）")


if __name__ == "__main__":
    main()
