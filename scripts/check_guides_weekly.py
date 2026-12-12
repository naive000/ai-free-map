#!/usr/bin/env python3
"""waitlist_count.py 與 guides-weekly.yml 的不連網檢查。用法：python3 scripts/check_guides_weekly.py"""
import io
import json
import re
import subprocess
import sys
import tempfile
import contextlib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import waitlist_count as wc  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("  PASS " if cond else "  FAIL ") + name + ((" " + str(extra)) if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


class FakeResp:
    def __init__(self, obj):
        self.b = json.dumps(obj).encode()

    def read(self):
        return self.b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_for(routes, seen=None):
    def op(req, timeout=None):
        if seen is not None:
            seen.append((req.get_method(), req.full_url, req.get_header("Authorization")))
        for k, v in routes.items():
            if k in req.full_url:
                if isinstance(v, Exception):
                    raise v
                return FakeResp(v)
        raise AssertionError("未預期的網址 " + req.full_url)
    return op


ACC = "a" * 32
DB = "12345678-1234-1234-1234-1234567890ab"
ENV = {"CLOUDFLARE_API_TOKEN": "tok-secret", "CLOUDFLARE_ACCOUNT_ID": ACC}
Q = {"success": True, "result": [{"results": [{"n": 12}], "success": True}]}


def err_of(env, op):
    try:
        wc.get_count(env, op)
    except wc.CountError as e:
        return str(e)
    return None


def main():
    seen = []
    n = wc.get_count(dict(ENV, CF_D1_DATABASE_ID=DB), opener_for({"/query": Q}, seen))
    check("指定資料庫 id：回 12、只打一次 query、token 走 header", n == 12 and len(seen) == 1 and seen[0][0] == "POST" and seen[0][2] == "Bearer tok-secret")
    check("網址不含 token", all("tok-secret" not in u for _, u, _ in seen))
    seen.clear()
    n = wc.get_count(ENV, opener_for({"/query": Q, "d1/database?name=": {"success": True, "result": [{"name": "ai-free-map-waitlist", "uuid": DB}]}}, seen))
    check("沒給 id：先用名字查 id 再 query", n == 12 and len(seen) == 2 and DB in seen[1][1])
    check("0 人是合法的 0（成功）", wc.get_count(dict(ENV, CF_D1_DATABASE_ID=DB), opener_for({"/query": {"success": True, "result": [{"results": [{"n": 0}]}]}})) == 0)
    check("缺 token → 錯誤", err_of({"CLOUDFLARE_ACCOUNT_ID": ACC}, opener_for({})) is not None)
    check("HTTP 錯誤 → 錯誤", err_of(dict(ENV, CF_D1_DATABASE_ID=DB), opener_for({"/query": wc.urllib.error.HTTPError("u", 403, "x", {}, None)})) is not None)
    check("success=false → 錯誤", err_of(dict(ENV, CF_D1_DATABASE_ID=DB), opener_for({"/query": {"success": False}})) is not None)
    check("回應格式不對 → 錯誤", err_of(dict(ENV, CF_D1_DATABASE_ID=DB), opener_for({"/query": {"success": True, "result": []}})) is not None)
    check("人數不是整數 → 錯誤", err_of(dict(ENV, CF_D1_DATABASE_ID=DB), opener_for({"/query": {"success": True, "result": [{"results": [{"n": "12"}]}]}})) is not None)
    check("名字查不到 → 錯誤", err_of(ENV, opener_for({"d1/database?name=": {"success": True, "result": []}})) is not None)
    # main：失敗時非零、stdout 沒東西；成功只印數字
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = wc.main({})
    check("main 缺環境變數：非零、stdout 空", rc != 0 and out.getvalue() == "")
    orig = wc.get_count
    wc.get_count = lambda env, opener=None: 7
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = wc.main({})
    wc.get_count = orig
    check("main 成功：只印數字", rc == 0 and out.getvalue() == "7\n")

    # workflow 結構
    wf = yaml.safe_load((ROOT / ".github/workflows/guides-weekly.yml").read_text())
    on = wf.get("on") or wf.get(True)
    check("每週一次的 cron（UTC 週一）＋workflow_dispatch(force, max)",
          len(on["schedule"]) == 1 and on["schedule"][0]["cron"].split()[-1] == "1"
          and {"force", "max"} <= set(on["workflow_dispatch"]["inputs"]))
    check("permissions 只有 contents: write", wf["permissions"] == {"contents": "write"})
    check("concurrency 與 daily-fetch 不同組", wf["concurrency"]["group"] != "daily-fetch" and wf["concurrency"]["cancel-in-progress"] is False)
    steps = wf["jobs"]["weekly"]["steps"]
    by = {s.get("id"): s for s in steps if s.get("id")}
    check("門檻預設 10、讀 repo variable GUIDES_MIN_WAITLIST", "vars.GUIDES_MIN_WAITLIST || '10'" in by["gate"]["env"]["MIN_WAITLIST"])
    check("核對者用 deepseek-v4-pro、寫手不同、花費上限 0.6",
          by["run"]["env"]["GUIDE_CHECKER"] == "deepseek:deepseek-v4-pro" and by["run"]["env"]["GUIDE_WRITER"] != by["run"]["env"]["GUIDE_CHECKER"]
          and by["run"]["env"]["GUIDE_RUN_USD"] == "0.6")
    commit = next(s for s in steps if "commit" in s.get("name", ""))
    check("commit 步驟用 pathspec、不用 git add -A／.", "git add -A" not in commit["run"] and "git add ." not in commit["run"] and "-- $files" in commit["run"])
    check("push 重試 3 次（pull --rebase）", "for i in 1 2 3" in commit["run"] and "git pull --rebase" in commit["run"])
    check("secrets 只出現在需要的步驟", all("secrets." not in json.dumps(s) for s in steps if s.get("id") not in ("gate", "run")))
    # 門檻邏輯：把 gate 步驟的 run 抽出來真的跑（用假的 waitlist_count.py）
    script = by["gate"]["run"]
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "scripts").mkdir()
        for count, force, want in (("9", "false", "false"), ("10", "false", "true"), ("11", "false", "true"), ("0", "true", "true")):
            (d / "scripts/waitlist_count.py").write_text("print(%s)\n" % count)
            res = gate(script, d, force, "10")
            check("門檻：人數 %s force=%s → run=%s" % (count, force, want), res[0] == 0 and ("run=" + want) in res[1])
        (d / "scripts/waitlist_count.py").write_text("import sys\nsys.exit(1)\n")
        res = gate(script, d, "false", "10")
        check("查不到人數 → gate 步驟非零、不輸出 run=", res[0] != 0 and "run=" not in res[1])
        res = gate(script, d, "true", "10")
        check("force=true 不查人數也成功", res[0] == 0 and "run=true" in res[1])
    print("\n%s" % ("全過" if not FAILS else "失敗 %d 項：%s" % (len(FAILS), FAILS)))
    return 1 if FAILS else 0


def gate(script, cwd, force, minw):
    out = Path(cwd) / "gh_out"
    summ = Path(cwd) / "gh_sum"
    out.write_text("")
    summ.write_text("")
    env = {"PATH": "/usr/bin:/bin", "FORCE": force, "MIN_WAITLIST": minw, "MAX_INPUT": "", "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summ)}
    p = subprocess.run(["bash", "-e", "-c", script], cwd=cwd, env=env, capture_output=True, text=True)
    return p.returncode, out.read_text() + summ.read_text()


if __name__ == "__main__":
    sys.exit(main())
