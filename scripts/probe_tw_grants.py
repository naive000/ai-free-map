#!/usr/bin/env python3
"""台灣政府補助轉接器（sbir、moda_adi、nstc、ida）的實跑檢查。

用法：python3 scripts/probe_tw_grants.py [--twice] [--verbose]
  --twice    連跑兩次，確認 ref 集合一致（預設只跑一次）
  --verbose  列出每個來源因標題不符而略過的全部公告（供人工找漏收）
AIINTEL_OFFLINE=1 時只讀 .cache，可重現上一次連網的結果。
這支腳本只呼叫各來源的 fetch()，不寫 data/、不碰 fetch.py。
"""
import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch.common import now_iso, today  # noqa: E402

VERBOSE = "--verbose" in sys.argv
SOURCES = ["sbir", "moda_adi", "nstc", "ida"]
LICENSED_LIMITED = {"nstc", "ida"}      # 只放名稱、截止日、連結


def check(name, items):
    day = today()
    errs = []
    refs = [it["refs"][0] for it in items]
    if len(set(refs)) != len(refs):
        errs.append("ref 有重複")
    for it in items:
        t = it.get("title")
        if not t or not it.get("url"):
            errs.append(f"缺 title 或 url：{t!r}")
        if it.get("region") != ["taiwan"]:
            errs.append(f"region 不是 ['taiwan']：{t!r} {it.get('region')}")
        if it.get("category") != "grant" or it.get("extra", {}).get("kind") != "grant":
            errs.append(f"category／extra.kind 不是 grant：{t!r}")
        if it.get("prize_usd") is not None:
            errs.append(f"prize_usd 應為 None：{t!r}")
        if "ai_specific" not in it.get("extra", {}):
            errs.append(f"缺 extra.ai_specific：{t!r}")
        dl = it.get("claim_deadline")
        if dl is not None and dl < day:
            errs.append(f"claim_deadline {dl} 早於今天 {day}：{t!r}")
        if name in LICENSED_LIMITED:
            for k in ("description", "value", "eligibility"):
                if it.get(k) is not None:
                    errs.append(f"{name} 的 {k} 必須是 None：{t!r}")
            if it["extra"].get("license") != "non-commercial" or it["extra"].get("license_limited") is not True:
                errs.append(f"{name} 缺 license 標記：{t!r}")
        if name == "moda_adi" and it["extra"].get("license") != "CC0":
            errs.append(f"moda_adi 缺 extra.license=CC0：{t!r}")
        if name == "moda_adi" and len(it.get("description") or "") > 600:
            errs.append(f"moda_adi description 超過 600 字：{t!r}")
        if name == "sbir":
            if it["extra"].get("license") != "unknown":
                errs.append(f"sbir 缺 extra.license=unknown：{t!r}")
            if len(it.get("description") or "") > 200:
                errs.append(f"sbir description 超過 200 字：{t!r}")
    return errs


def run_once():
    fetched_at = now_iso()
    result, failed = {}, False
    for name in SOURCES:
        mod = importlib.import_module(f"fetch.sources.{name}")
        assert mod.NAME == name
        print(f"\n===== {name} =====")
        try:
            items = mod.fetch(fetched_at)
        except RuntimeError as e:
            print(f"  RuntimeError：{e}")
            failed = True
            continue
        errs = check(name, items)
        print(f"  筆數：{len(items)}")
        for it in items:
            ex = it["extra"]
            print(f"  - {it['title']}")
            print(f"      claim_deadline={it['claim_deadline']}  value={it['value']}  published={ex.get('published')}"
                  f"  ai_specific={ex.get('ai_specific')}  grant_twd={ex.get('grant_twd')}")
            print(f"      url={it['url']}")
            print(f"      ref={it['refs'][0]}  eligibility={(it.get('eligibility') or '')[:70]!r}")
        dropped = getattr(mod, "DROPPED", [])
        by_title = [d for d in dropped if d[0] == "標題不符可申請公告"]
        print(f"  標題不符而略過：{len(by_title)} 筆（--verbose 列出）")
        for reason, title in dropped:
            if reason != "標題不符可申請公告" or VERBOSE:
                print(f"  [丟棄] {reason}：{title[:70]}")
        for e in errs:
            print(f"  [錯誤] {e}")
        failed = failed or bool(errs)
        result[name] = {it["refs"][0] for it in items}
    return result, failed


def main():
    twice = "--twice" in sys.argv
    first, failed = run_once()
    if twice:
        print("\n########## 第二次 ##########")
        second, failed2 = run_once()
        failed = failed or failed2
        for name in SOURCES:
            same = first.get(name) == second.get(name)
            print(f"ref 集合一致 {name}: {same}")
            failed = failed or not same
    print("\n結果：", "有問題" if failed else "全部通過")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
