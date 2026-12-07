#!/usr/bin/env python3
"""每日流程入口（本機與 GitHub Actions 共用）：fetch → enrich → linkcheck → featured → validate。

  fetch      失敗（非 0）就停，回傳它的 exit code。
  enrich     AI 中文化與台灣可否判讀（DEEPSEEK_API_KEY；沒設就只附快取）
  linkcheck  連結檢查
  featured   今日精選打分
             以上三步任一失敗都不擋後面（印警告、繼續），並把 data/status.json 升成 warn。
  validate   沒過就回非 0。

fetch.py 重建 data.json 時會丟掉 ai／link／featured_score，後三步靠各自的狀態檔（enrich.json、linkcheck.json）附回來。

用法：python3 daily.py [--skip enrich,linkcheck]
環境變數（AIINTEL_OFFLINE、AIINTEL_FAIL、AIINTEL_TODAY、DEEPSEEK_API_KEY…）原樣傳給各步驟。
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OPTIONAL = ["enrich", "linkcheck", "featured"]
SCRIPT = {"fetch": "fetch.py", "enrich": "enrich.py", "linkcheck": "linkcheck.py",
          "featured": "featured.py", "validate": "scripts/validate.py"}
# linkcheck.py 內部出錯時仍 exit 0，只在輸出留這些字樣
LINKCHECK_ERROR_MARKERS = ("非預期錯誤", "檢查過程出錯")


def run_step(name):
    """跑一步並即時轉印輸出（stderr 併進 stdout）。回傳 (returncode, 輸出行, 秒數)。"""
    print("\n=== %s ===" % name, flush=True)
    t0 = time.time()
    p = subprocess.Popen([sys.executable, str(ROOT / SCRIPT[name])], cwd=str(ROOT), env=os.environ,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    lines = []
    for line in p.stdout:
        print(line, end="", flush=True)
        lines.append(line.rstrip("\n"))
    return p.wait(), lines, time.time() - t0


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def bump_status(level, sentence):
    """把 data/status.json 升到 level（warn 或 fail）並附一句話；已經是 fail 就不降。
    沒有 status.json（fetch 沒寫）就略過。"""
    path = DATA / "status.json"
    st = load_json(path, None)
    if not isinstance(st, dict):
        return
    if st.get("level") == "fail":
        return
    old, old_level = st.get("message") or "", st.get("level")
    st["level"] = level
    # 原本就是 warn（來源失敗等）時兩句都留；原本是 ok 的訊息（共 N 筆…）不必保留
    st["message"] = (sentence + ("；" + old if old and old_level == "warn" and old not in sentence else ""))[:120]
    tw = dt.timezone(dt.timedelta(hours=8))
    st["updatedAt"] = dt.datetime.now(tw).replace(microsecond=0).isoformat()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1) + "\n")
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="每日流程：fetch → enrich → linkcheck → featured → validate")
    ap.add_argument("--skip", default="", help="逗號分隔，可跳過 enrich、linkcheck、featured")
    args = ap.parse_args(argv)
    skip = {x.strip() for x in args.skip.split(",") if x.strip()}
    bad = skip - set(OPTIONAL)
    if bad:
        print("--skip 只能跳過 %s；不認得：%s" % ("、".join(OPTIONAL), "、".join(sorted(bad))), file=sys.stderr)
        return 2

    t_all = time.time()
    summary, problems = [], []

    rc, _, sec = run_step("fetch")
    summary.append(("fetch", rc, sec))
    if rc != 0:
        print("\n✗ fetch 失敗（exit %d），不往下跑" % rc, file=sys.stderr)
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

    rc, lines, sec = run_step("validate")
    summary.append(("validate", rc, sec))

    if rc != 0:
        first = next((ln.strip(" -") for ln in lines if ln.startswith("  -")), "validate 未通過")
        bump_status("fail", "validate 未通過：%s" % first)
    elif problems:
        bump_status("warn", "；".join(problems))

    print("\n=== 每日流程摘要（%.0fs）===" % (time.time() - t_all))
    for name, code, sec in summary:
        print("  %-10s %s  %5.1fs" % (name, "略過" if code is None else ("✓" if code == 0 else "✗ exit %d" % code), sec))
    for p in problems:
        print("  ⚠", p)
    return rc


if __name__ == "__main__":
    sys.exit(main())
