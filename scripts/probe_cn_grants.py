#!/usr/bin/env python3
"""中國 AI 補助與扶持轉接器（fetch/sources/cn_grants.py）的實跑檢查。

用法：python3 scripts/probe_cn_grants.py [--once] [--verbose]
  --once     只跑一次（預設連跑兩次，確認 ref 集合一致；連網時每次約 40 秒）
  --verbose  列出每個來源因標題不符而略過的全部公告（供人工找漏收）
AIINTEL_OFFLINE=1 時只讀 .cache，可重現上一次連網的結果。
這支腳本只呼叫 fetch()，不寫 data/、不碰 fetch.py；失敗情境用 monkeypatch 模擬。
"""
import contextlib
import io
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch.common import now_iso, today  # noqa: E402
from fetch.sources import cn_grants as cg  # noqa: E402

ONCE = "--once" in sys.argv
VERBOSE = "--verbose" in sys.argv
FAILS = []


def expect(cond, msg):
    if not cond:
        FAILS.append(msg)
        print("  ✗", msg)


def is_curated(it):
    return bool(it["extra"].get("curated"))


def check(items):
    day = today()
    refs = [it["refs"][0] for it in items]
    expect(len(set(refs)) == len(refs), "ref 有重複")
    for it in items:
        t = it.get("title")
        expect(bool(t) and bool(it.get("url")), f"缺 title 或 url：{t!r}")
        expect(it.get("region") == ["china"], f"region 不是 ['china']：{t!r} {it.get('region')}")
        expect(it.get("category") == "grant" and it["extra"].get("kind") == "grant", f"category／extra.kind 不是 grant：{t!r}")
        expect(it.get("prize_usd") is None, f"prize_usd 應為 None：{t!r}")
        expect(it["extra"].get("license") == "unknown", f"extra.license 不是 unknown：{t!r}")
        d = it.get("claim_deadline")
        expect(d is None or d >= day, f"claim_deadline 已過期：{t!r} {d}")
        expect(len(it.get("description") or "") <= 200, f"description 超過 200 字：{t!r}")
        r = it["refs"][0].split(":", 1)[1]
        if is_curated(it):
            expect(bool(it["extra"].get("data_date")), f"人工項目缺 extra.data_date：{t!r}")
            expect(not r.startswith("auto-"), f"人工項目 ref 不該有 auto- 前綴：{r}")
        else:
            expect(r.startswith("auto-"), f"自動項目 ref 缺 auto- 前綴：{r}")


def show(items):
    for label, flag in (("自動", False), ("人工", True)):
        part = [it for it in items if is_curated(it) == flag]
        print(f"\n== {label}：{len(part)} 筆 ==")
        for it in part:
            print(f"- {it['refs'][0].split(':', 1)[1]}\n    {it['title']}\n    截止 {it['claim_deadline']}｜價值 {it['value']}"
                  f"｜{it['url']}" + ("｜常態受理" if it["extra"].get("rolling") else ""))


def run_once(label):
    print(f"\n######## {label} ########")
    items = cg.fetch(now_iso())
    show(items)
    print("\nERRORS:", cg.ERRORS or "無")
    skipped = [d for d in cg.DROPPED if d[0] != "標題不符"]
    print(f"丟掉（非標題不符）{len(skipped)} 筆：")
    for reason, title in skipped:
        print(f"  [{reason}] {title[:70]}")
    nt = [d for d in cg.DROPPED if d[0] == "標題不符"]
    print(f"標題不符而略過 {len(nt)} 筆" + ("：" if VERBOSE else "（--verbose 列出）"))
    if VERBOSE:
        for _, title in nt:
            print("  ", title[:90])
    check(items)
    return items


def failure_drills(baseline):
    print("\n######## 失敗情境（monkeypatch）########")
    cur_refs = {it["refs"][0] for it in baseline if is_curated(it)}

    def boom(_):
        raise RuntimeError("模擬逾時")

    orig_auto, orig_path = cg.AUTO_SOURCES, cg.CURATED_PATH
    try:
        # 1. 所有自動來源失敗：人工清單仍回傳、不 raise
        cg.AUTO_SOURCES = [(n, boom) for n, _ in orig_auto]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            items = cg.fetch(now_iso())
        print(buf.getvalue().rstrip())
        expect({it["refs"][0] for it in items} == cur_refs and cur_refs, "自動全失敗時應只回人工清單")
        expect(len(cg.ERRORS) == len(orig_auto), f"ERRORS 應有 {len(orig_auto)} 筆，實際 {len(cg.ERRORS)}")
        print(f"  自動全失敗：回傳 {len(items)} 筆人工項目，ERRORS {len(cg.ERRORS)} 筆，未 raise")

        # 2. 自動全失敗且人工清單讀不到：要 raise RuntimeError
        cg.CURATED_PATH = Path(tempfile.gettempdir()) / "cn_grants_missing_probe.yaml"
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cg.fetch(now_iso())
            expect(False, "全部失敗卻沒 raise")
        except RuntimeError as e:
            print(f"  全部失敗：raise RuntimeError（{str(e)[:60]}…）")

        # 3. 人工清單過舊、重複 ref、已截止、缺欄位：警告並略過，不 raise
        cg.AUTO_SOURCES = []
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cn_grants.yaml"
            p.write_text(
                'as_of: "2026-01-01"\nitems:\n'
                '  - {ref: a, title: 測試甲, provider: X, url: "https://example.com/a"}\n'
                '  - {ref: a, title: 重複, provider: X, url: "https://example.com/dup"}\n'
                '  - {ref: b, title: 已截止, provider: X, url: "https://example.com/b", claim_deadline: "2020-01-01"}\n'
                '  - {ref: c, provider: X}\n', encoding="utf-8")
            cg.CURATED_PATH = p
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                items = cg.fetch(now_iso())
            out = buf.getvalue()
            print(out.rstrip())
            expect([it["refs"][0] for it in items] == ["cn_grants:a"], f"壞清單應只留 a，實際 {[it['refs'][0] for it in items]}")
            expect("天沒更新" in out, "as_of 過舊時應印『人工清單已 N 天沒更新』")
    finally:
        cg.AUTO_SOURCES, cg.CURATED_PATH = orig_auto, orig_path


def main():
    first = run_once("第 1 次")
    if not ONCE:
        second = run_once("第 2 次")
        a, b = {it["refs"][0] for it in first}, {it["refs"][0] for it in second}
        expect(a == b, f"兩次 ref 集合不同：只在第 1 次 {sorted(a - b)}、只在第 2 次 {sorted(b - a)}")
        print("\n連跑兩次 ref 集合", "相同" if a == b else "不同", f"（{len(a)} 筆）")
    failure_drills(first)
    expect(any(is_curated(it) for it in first), "人工清單沒有任何項目")
    print("\n" + ("全部斷言通過" if not FAILS else f"失敗 {len(FAILS)} 項：" + "；".join(FAILS)))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
