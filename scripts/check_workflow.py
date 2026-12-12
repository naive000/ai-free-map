#!/usr/bin/env python3
"""daily.yml 的 shell／python 片段檢查：把「commit data」步驟的 run 原文抽出來，在暫存 git repo（本機 bare remote）真的跑。
不碰專案的 data/ 與 git。

用法：python3 scripts/check_workflow.py
  - 結構：daily 步驟 id=daily 且有 timeout；signals 步驟 if: always() 且 continue-on-error；commit 步驟 if: always()
  - success：整個 data/ 都 commit、push
  - 逾時／失敗但 status.json 還停在昨天的 ok（或不存在）：補寫成 fail（「每日流程未完成（逾時或中斷）」、台灣時間），只 commit 狀態檔，
    壞掉的 data.json 不進 commit、工作區還原
  - failure／cancelled：data/signals.json、data/signals_state/ 的變更（signals 步驟已跑完）也被提交
  - 時間預算：FETCH_BUDGET_SEC（與 fetch.py 預設一致）＋ENRICH_BUDGET_SEC＋TWCHECK_BUDGET_SEC＋LINKCHECK_BUDGET＋120 秒 ≤ daily 步驟 timeout ＜ job timeout
  - 失敗但 status.json 已經是 fail（daily.py 自己寫的）：保留它的訊息
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
FAILS = []


def check(name, cond, extra=""):
    print(("  PASS " if cond else "  FAIL ") + name + (("  " + str(extra)) if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def sh(cmd, cwd, env=None, check_rc=True):
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if check_rc and p.returncode != 0:
        raise RuntimeError(f"{cmd} 失敗：{p.stdout}{p.stderr}")
    return p


def git_env(tmp):
    cfg = Path(tmp) / "empty.gitconfig"
    cfg.write_text("")
    return dict(os.environ, GIT_CONFIG_GLOBAL=str(cfg), GIT_CONFIG_SYSTEM="/dev/null", GIT_TERMINAL_PROMPT="0")


def setup(tmp, name):
    env = git_env(tmp)
    remote, work = Path(tmp) / f"{name}.git", Path(tmp) / name
    sh(["git", "init", "-q", "--bare", "-b", "main", str(remote)], tmp, env)
    sh(["git", "clone", "-q", str(remote), str(work)], tmp, env)
    sh(["git", "config", "user.name", "seed"], work, env)
    sh(["git", "config", "user.email", "seed@example.invalid"], work, env)
    (work / "data").mkdir()
    (work / "data" / "data.json").write_text('{"v": "good"}\n')
    (work / "data" / "enrich.json").write_text('{"v": 1}\n')
    (work / "data" / "twcheck.json").write_text('{"v": 1}\n')
    (work / "data" / "twcheck_usage.json").write_text('{"v": 1}\n')
    (work / "data" / "signals.json").write_text('{"v": "s1"}\n')
    (work / "data" / "signals_state").mkdir()
    (work / "data" / "signals_state" / "hf.json").write_text('{"v": "h1"}\n')
    (work / "data" / "status.json").write_text(json.dumps(
        {"name": "daily-fetch", "level": "ok", "message": "昨天的 ok", "updatedAt": "2026-12-07T07:40:00+08:00", "staleAfterHours": 26}))
    sh(["git", "add", "-A"], work, env)
    sh(["git", "commit", "-q", "-m", "seed"], work, env)
    sh(["git", "push", "-q", "-u", "origin", "main"], work, env)
    return remote, work, env


def last_commit_files(remote, env):
    p = sh(["git", "--git-dir", str(remote), "show", "--name-only", "--format=%s", "HEAD"], remote, env)
    lines = [x for x in p.stdout.splitlines() if x]
    return lines[0], sorted(lines[1:])


def remote_file(remote, env, path):
    return sh(["git", "--git-dir", str(remote), "show", f"HEAD:{path}"], remote, env).stdout


def run_step(script, work, env, outcome):
    sp = Path(work).parent / "step.sh"
    sp.write_text(script)
    return subprocess.run(["bash", "-e", str(sp)], cwd=work, env=dict(env, DAILY_OUTCOME=outcome), capture_output=True, text=True)


def main():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "daily.yml").read_text())
    steps = wf["jobs"]["fetch"]["steps"]
    by_id = {s.get("id"): s for s in steps if s.get("id")}
    signals = next(s for s in steps if "signals.py" in s.get("run", ""))
    commit = next(s for s in steps if s.get("name") == "commit data")
    print("[1] 結構")
    check("daily 步驟 id=daily、有 timeout-minutes（比 job 短）",
          "daily" in by_id and by_id["daily"].get("timeout-minutes", 99) < wf["jobs"]["fetch"]["timeout-minutes"])
    check("signals 步驟 if: always() 且 continue-on-error", signals.get("if") == "always()" and signals.get("continue-on-error") is True)
    check("commit 步驟 if: always()、用 steps.daily.outcome", commit.get("if") == "always()"
          and "steps.daily.outcome" in json.dumps(commit.get("env")))
    script = commit["run"]
    print("[1b] 時間預算：四個預算＋120 秒緩衝 ≤ daily 步驟 timeout < job timeout")
    denv = by_id["daily"].get("env") or {}
    fetch_src = (ROOT / "fetch.py").read_text()
    m = re.search(r'FETCH_BUDGET_SEC = float\(os\.environ\.get\("FETCH_BUDGET_SEC"\) or (\d+)\)', fetch_src)
    check("fetch.py 的 FETCH_BUDGET_SEC 預設＝daily.yml 的 FETCH_BUDGET_SEC", bool(m) and m.group(1) == str(denv.get("FETCH_BUDGET_SEC")),
          (m.group(1) if m else None, denv.get("FETCH_BUDGET_SEC")))
    budgets = {k: float(denv[k]) for k in ("FETCH_BUDGET_SEC", "ENRICH_BUDGET_SEC", "TWCHECK_BUDGET_SEC", "LINKCHECK_BUDGET")}
    total = sum(budgets.values()) + 120
    step_sec = by_id["daily"]["timeout-minutes"] * 60
    check(f"四個預算 {budgets} ＋120 秒 = {total:g} ≤ 步驟 timeout {step_sec} 秒", total <= step_sec, (total, step_sec))
    check("步驟 timeout 30 分、job 39 分（daily 被砍後還有 9 分鐘給 signals＋commit）",
          by_id["daily"]["timeout-minutes"] == 30 and wf["jobs"]["fetch"]["timeout-minutes"] == 39)
    check("failure 分支有補寫 fail 的 python 片段（含固定訊息）", "每日流程未完成（逾時或中斷）" in script and "python3 -" in script)

    with tempfile.TemporaryDirectory(prefix="chkwf-") as tmp:
        print("[2] success：整個 data/ 都 commit、push")
        remote, work, env = setup(tmp, "ok")
        (work / "data" / "data.json").write_text('{"v": "new"}\n')
        (work / "data" / "status.json").write_text(json.dumps({"name": "daily-fetch", "level": "ok", "message": "共 1 筆",
                                                                 "updatedAt": "2026-12-08T07:40:00+08:00", "staleAfterHours": 26}))
        p = run_step(script, work, env, "success")
        subj, files = last_commit_files(remote, env)
        check("exit 0、commit 訊息 data: daily fetch、檔案＝data.json＋status.json", p.returncode == 0 and subj.startswith("data: daily fetch")
              and files == ["data/data.json", "data/status.json"], (p.returncode, subj, files, p.stderr[-300:]))

        print("[3] 逾時被砍：status.json 還是昨天的 ok → 補寫 fail、只提交狀態檔")
        for outcome in ("failure", "cancelled"):
            remote, work, env = setup(tmp, "kill-" + outcome)
            (work / "data" / "data.json").write_text("{ 壞掉的半截檔")
            (work / "data" / "junk.json").write_text("{}")
            (work / "data" / "enrich.json").write_text('{"v": 2}\n')          # 狀態類檔案：照舊一起提交
            (work / "data" / "twcheck.json").write_text('{"v": 2}\n')        # 官方頁判讀的快取與用量也是狀態檔
            (work / "data" / "twcheck_usage.json").write_text('{"v": 2}\n')
            (work / "data" / "signals.json").write_text('{"v": "s2"}\n')      # signals 步驟的輸出：failure 時也要提交
            (work / "data" / "signals_state" / "hf.json").write_text('{"v": "h2"}\n')
            (work / "data" / "signals_state" / "new.json").write_text('{"v": "n"}\n')   # 新增的狀態檔也要
            p = run_step(script, work, env, outcome)
            subj, files = last_commit_files(remote, env)
            st = json.loads(remote_file(remote, env, "data/status.json"))
            check(f"{outcome}：exit 0、只 commit 狀態類檔案與 signals（status.json、enrich.json、twcheck.json、twcheck_usage.json、signals.json、signals_state/*），data.json 不進 commit",
                  p.returncode == 0 and files == ["data/enrich.json", "data/signals.json", "data/signals_state/hf.json",
                                                  "data/signals_state/new.json", "data/status.json", "data/twcheck.json",
                                                  "data/twcheck_usage.json"],
                  (p.returncode, files, p.stderr[-300:]))
            check(f"{outcome}：remote 上的 signals.json、signals_state 是新的（signals 的變更有被提交）",
                  remote_file(remote, env, "data/signals.json") == '{"v": "s2"}\n'
                  and remote_file(remote, env, "data/signals_state/hf.json") == '{"v": "h2"}\n'
                  and remote_file(remote, env, "data/signals_state/new.json") == '{"v": "n"}\n')
            check(f"{outcome}：status.json 變成 fail、訊息固定、name／staleAfterHours 保留",
                  st["level"] == "fail" and st["message"] == "每日流程未完成（逾時或中斷）" and st["name"] == "daily-fetch"
                  and st["staleAfterHours"] == 26, st)
            check(f"{outcome}：updatedAt 是台灣時間 ISO（+08:00）且不是昨天那個",
                  re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+08:00", st["updatedAt"]) and st["updatedAt"] != "2026-12-07T07:40:00+08:00",
                  st["updatedAt"])
            check(f"{outcome}：壞掉的 data.json 工作區還原、多出來的檔案清掉",
                  (work / "data" / "data.json").read_text() == '{"v": "good"}\n' and not (work / "data" / "junk.json").exists())
            check(f"{outcome}：remote 上的 data.json 還是好的", remote_file(remote, env, "data/data.json") == '{"v": "good"}\n')

        print("[4] 失敗且 status.json 不存在 → 建立 fail")
        remote, work, env = setup(tmp, "nostatus")
        (work / "data" / "status.json").unlink()
        sh(["git", "commit", "-q", "-am", "rm status"], work, env)
        sh(["git", "push", "-q"], work, env)
        run_step(script, work, env, "failure")
        subj, files = last_commit_files(remote, env)
        st = json.loads(remote_file(remote, env, "data/status.json"))
        check("建立 status.json（fail）並提交", files == ["data/status.json"] and st["level"] == "fail"
              and st["message"] == "每日流程未完成（逾時或中斷）", (files, st))

        print("[5] 失敗但 status.json 已經是 fail（daily.py 自己寫的）→ 保留它的訊息")
        remote, work, env = setup(tmp, "keepfail")
        mine = {"name": "daily-fetch", "level": "fail", "message": "validate 未通過：某某", "updatedAt": "2026-12-08T07:41:00+08:00",
                "staleAfterHours": 26}
        (work / "data" / "status.json").write_text(json.dumps(mine))
        run_step(script, work, env, "failure")
        st = json.loads(remote_file(remote, env, "data/status.json"))
        check("訊息、updatedAt 都不被覆寫", st == mine, st)
        remote, work, env = setup(tmp, "warn")
        (work / "data" / "status.json").write_text(json.dumps(dict(mine, level="warn", message="來源失敗：x")))
        run_step(script, work, env, "failure")
        st = json.loads(remote_file(remote, env, "data/status.json"))
        check("level 是 warn（daily 沒走完）也要升成 fail", st["level"] == "fail" and st["message"] == "每日流程未完成（逾時或中斷）", st)

    print("\n%s" % ("全部通過" if not FAILS else "失敗 %d 項：%s" % (len(FAILS), FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
