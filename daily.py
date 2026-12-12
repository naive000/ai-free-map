#!/usr/bin/env python3
"""每日流程入口（本機與 GitHub Actions 共用）：fetch → enrich → twcheck → linkcheck → featured → validate。

  fetch      失敗（非 0）就停，回傳它的 exit code，並把 data/status.json 寫成 fail（沒有就建立；fetch 自己剛寫了 fail 就保留它的訊息）。
  enrich     AI 中文化與台灣可否判讀（DEEPSEEK_API_KEY；沒設就只附快取）
  twcheck    官方頁判讀：enrich 判 unknown 的項目抓官方頁重判台灣可否（每次最多 TWCHECK_MAX＝80 筆增量；沒金鑰或離線時只重套快取）。
             必須在 enrich 之後（enrich 每天重寫 ai 欄位）、featured 之前（featured 讀 ai.tw）。
  linkcheck  連結檢查
  featured   今日精選打分
             以上四步任一失敗都不擋後面（印警告、繼續），並把 data/status.json 升成 warn。
  validate   沒過就回非 0，並把 data/data.json 還原成 fetch 之前備份的樣子（enrich／linkcheck／featured 寫壞時不留壞檔），
             status.json 升成 fail。

fetch.py 重建 data.json 時會丟掉 ai／link／featured_score，後幾步靠各自的狀態檔（enrich.json、twcheck.json、linkcheck.json）附回來。

用法：python3 daily.py [--skip enrich,linkcheck]
環境變數（AIINTEL_OFFLINE、AIINTEL_FAIL、AIINTEL_TODAY、DEEPSEEK_API_KEY…）原樣傳給各步驟。
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import threading
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OPTIONAL = ["enrich", "twcheck", "linkcheck", "featured"]
TWCHECK_DAILY_MAX = "80"      # 每天只增量處理這麼多筆（首次全量用 TWCHECK_MAX=1600 手動跑）
SCRIPT = {"fetch": "fetch.py", "enrich": "enrich.py", "twcheck": "twcheck.py", "linkcheck": "linkcheck.py",
          "featured": "featured.py", "validate": "scripts/validate.py"}
# linkcheck.py 內部出錯時仍 exit 0，只在輸出留這些字樣
LINKCHECK_ERROR_MARKERS = ("非預期錯誤", "檢查過程出錯")


def run_step(name):
    """跑一步並即時轉印輸出（stderr 併進 stdout）。回傳 (returncode, 輸出行, 秒數)。"""
    print("\n=== %s ===" % name, flush=True)
    t0 = time.time()
    env = dict(os.environ)
    if name == "twcheck":
        env.setdefault("TWCHECK_MAX", TWCHECK_DAILY_MAX)       # 沒明講就用 daily 的增量上限；手動全量時由環境變數蓋掉
    p = subprocess.Popen([sys.executable, str(ROOT / SCRIPT[name])], cwd=str(ROOT), env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    # twcheck 會抓任意官方頁，慢速或超大回應可能拖過它自己的牆鐘上限：多給 60 秒，超過就砍掉（當 optional 失敗處理）
    killer = None
    if name == "twcheck":
        limit = float(env.get("TWCHECK_BUDGET_SEC") or 240) + 60
        killer = threading.Timer(limit, p.kill)
        killer.daemon = True
        killer.start()
    lines = []
    try:
        for line in p.stdout:
            print(line, end="", flush=True)
            lines.append(line.rstrip("\n"))
        rc = p.wait()
    finally:
        if killer:
            killer.cancel()
    return rc, lines, time.time() - t0


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _write_status(st):
    tw = dt.timezone(dt.timedelta(hours=8))
    st["updatedAt"] = dt.datetime.now(tw).replace(microsecond=0).isoformat()
    path = DATA / "status.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1) + "\n")
    os.replace(tmp, path)


def set_status(level, message):
    """直接覆寫 data/status.json（沒有就建立）；格式與 fetch.py 的 write_status 相同。"""
    _write_status({"name": "daily-fetch", "level": level, "message": message[:120], "staleAfterHours": 26})


def fail_after_fetch(rc, lines, t_start):
    """fetch 非 0 結束：status.json 不能還停在上次的 ok。fetch 這次自己已寫 fail（mtime 在本次開始之後）就保留它的訊息。"""
    path = DATA / "status.json"
    st = load_json(path, None)
    if isinstance(st, dict) and st.get("level") == "fail" and path.stat().st_mtime >= t_start - 1:
        return
    tail = next((ln.strip() for ln in reversed(lines) if ln.strip()), "")
    set_status("fail", "fetch 失敗（exit %d）%s" % (rc, "：" + tail if tail else ""))


def restore_data(backup):
    """把 data/data.json 還原成 backup（bytes）；backup 是 None（fetch 前沒有這個檔）就刪掉。"""
    path = DATA / "data.json"
    if backup is None:
        path.unlink(missing_ok=True)
        return
    tmp = path.with_suffix(".json.tmp")
    tmp.write_bytes(backup)
    os.replace(tmp, path)


def bump_status(level, sentence):
    """把 data/status.json 升到 level（warn 或 fail）並附一句話；已經是 fail 就不降。
    沒有 status.json：要升 fail 就建立一份，升 warn 就略過（沒有東西可補充）。"""
    path = DATA / "status.json"
    st = load_json(path, None)
    if not isinstance(st, dict):
        if level == "fail":
            set_status("fail", sentence)
        return
    if st.get("level") == "fail":
        return
    old, old_level = st.get("message") or "", st.get("level")
    st["level"] = level
    # 原本就是 warn（來源失敗等）時兩句都留；原本是 ok 的訊息（共 N 筆…）不必保留
    st["message"] = (sentence + ("；" + old if old and old_level == "warn" and old not in sentence else ""))[:120]
    _write_status(st)


def main(argv=None):
    ap = argparse.ArgumentParser(description="每日流程：fetch → enrich → twcheck → linkcheck → featured → validate")
    ap.add_argument("--skip", default="", help="逗號分隔，可跳過 enrich、twcheck、linkcheck、featured")
    args = ap.parse_args(argv)
    skip = {x.strip() for x in args.skip.split(",") if x.strip()}
    bad = skip - set(OPTIONAL)
    if bad:
        print("--skip 只能跳過 %s；不認得：%s" % ("、".join(OPTIONAL), "、".join(sorted(bad))), file=sys.stderr)
        return 2

    t_all = time.time()
    summary, problems = [], []
    try:
        pre_fetch = (DATA / "data.json").read_bytes()       # validate 沒過時還原用
    except OSError:
        pre_fetch = None

    rc, lines, sec = run_step("fetch")
    summary.append(("fetch", rc, sec))
    if rc != 0:
        print("\n✗ fetch 失敗（exit %d），不往下跑" % rc, file=sys.stderr)
        fail_after_fetch(rc, lines, t_all)
        return rc

    for name in OPTIONAL:
        if name in skip:
            print("\n=== %s（--skip，略過）===" % name)
            summary.append((name, None, 0.0))
            continue
        rc, lines, sec = run_step(name)
        summary.append((name, rc, sec))
        if rc != 0:
            print("⚠ %s 失敗（exit %d），不擋後面的步驟" % (name, rc), file=sys.stderr)
            problems.append("%s 失敗（exit %d）" % (name, rc))
        elif name == "linkcheck" and any(m in ln for ln in lines for m in LINKCHECK_ERROR_MARKERS):
            print("⚠ linkcheck 內部出錯（已 exit 0），不擋後面的步驟", file=sys.stderr)
            problems.append("連結檢查出錯")
        elif name == "enrich":
            err = ((load_json(DATA / "data.json", {}).get("meta") or {}).get("enrich") or {}).get("error")
            if err:
                print("⚠ enrich 回報錯誤：%s" % err, file=sys.stderr)
                problems.append("AI 加值：%s" % err)
        elif name == "twcheck":
            tc = (load_json(DATA / "data.json", {}).get("meta") or {}).get("twcheck") or {}
            if tc.get("error"):
                print("⚠ twcheck 回報錯誤：%s" % tc["error"], file=sys.stderr)
                problems.append("官方頁判讀：%s" % tc["error"])
            elif tc.get("stopped") == "monthly_budget":
                print("⚠ twcheck 本月預算用完，只套快取", file=sys.stderr)
                problems.append("官方頁判讀本月預算用完")

    rc, lines, sec = run_step("validate")
    summary.append(("validate", rc, sec))

    if rc != 0:
        first = next((ln.strip(" -") for ln in lines if ln.startswith("  -")), "validate 未通過")
        restore_data(pre_fetch)
        print("✗ validate 未通過：data/data.json 已還原成 fetch 之前的版本（不留壞檔）", file=sys.stderr)
        bump_status("fail", "validate 未通過：%s" % first)
    elif problems:
        bump_status("warn", "；".join(problems))
    if rc == 0:   # 分享連結索引：記下每一筆的 slug，項目之後從資料移除時分享頁仍導回首頁（不 404）
        try:
            sys.path.insert(0, str(ROOT))
            from scripts.build_site import update_share_index
            n = update_share_index(load_json(DATA / "data.json", {}).get("items") or [])
            print("分享連結索引：新增 %d 筆" % n)
        except Exception as e:   # 不擋每日流程，但要講出來
            print("⚠ 分享連結索引更新失敗：%s" % e, file=sys.stderr)
            bump_status("warn", "分享連結索引更新失敗：%s" % e)

    print("\n=== 每日流程摘要（%.0fs）===" % (time.time() - t_all))
    for name, code, sec in summary:
        print("  %-10s %s  %5.1fs" % (name, "略過" if code is None else ("✓" if code == 0 else "✗ exit %d" % code), sec))
    for p in problems:
        print("  ⚠", p)
    return rc


if __name__ == "__main__":
    sys.exit(main())
