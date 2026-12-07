#!/usr/bin/env python3
"""daily.py 的韌性檢查（用 .cache 離線跑；會備份整個 data/，跑完全部還原，不留測試用的 fail 狀態或壞檔）。

用法：python3 scripts/check_daily.py
  1. fetch 非 0 結束 → status.json 變 fail（原本是 ok 也一樣；沒有 status.json 就建立；fetch 自己寫了 fail 就保留它的訊息）
  2. enrich／linkcheck／featured 任一步把 data.json 寫壞 → validate 失敗 → data.json 還原成 fetch 前的位元組、status.json 是 fail
  3. fetch 前沒有 data.json 又 validate 失敗 → 不留壞檔
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["AIINTEL_OFFLINE"] = "1"
os.environ.pop("AIINTEL_FAIL", None)
os.environ.pop("DEEPSEEK_API_KEY", None)
import daily  # noqa: E402

DATA = ROOT / "data"
FAILS = []


def check(name, cond, extra=""):
    print(("  PASS " if cond else "  FAIL ") + name + (("  " + str(extra)) if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def run_daily(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = daily.main(list(argv))
    return rc, out.getvalue() + err.getvalue()


def status():
    return json.loads((DATA / "status.json").read_text())


CRASH = "import sys\nprint('boom: 模擬 fetch 當掉')\nsys.exit(1)\n"
CORRUPT = '''import json, pathlib
p = pathlib.Path(%r) / "data" / "data.json"
d = json.loads(p.read_text())
d["items"][0]["ai"] = {"title_zh": "这个为发时国会", "summary_zh": "这个为发时国会", "tw": "unknown",
                       "tw_reason": "x", "needs_company": None, "needs_card": None}
p.write_text(json.dumps(d, ensure_ascii=False))
'''


def main():
    tmp = Path(tempfile.mkdtemp(prefix="chkdaily-"))
    bak = tmp / "data"
    shutil.copytree(DATA, bak)
    scripts = dict(daily.SCRIPT)
    try:
        crash = tmp / "crash_fetch.py"
        crash.write_text(CRASH)

        print("[1] fetch 當掉 → status.json 不再停在 ok")
        daily.SCRIPT["fetch"] = str(crash)
        daily.set_status("ok", "共 9999 筆（上次的）")
        old = time.time() - 3600
        os.utime(DATA / "status.json", (old, old))
        rc, out = run_daily()
        st = status()
        check("daily 回傳非 0", rc == 1, rc)
        check("status.json 變 fail 且帶 exit code 與最後一行輸出",
              st["level"] == "fail" and "exit 1" in st["message"] and "boom" in st["message"], st)
        check("格式正確（name、updatedAt +08:00、staleAfterHours 26）",
              st["name"] == "daily-fetch" and st["updatedAt"].endswith("+08:00") and st["staleAfterHours"] == 26, st)
        (DATA / "status.json").unlink()
        rc, out = run_daily()
        check("status.json 不存在 → 建立 fail", rc == 1 and status()["level"] == "fail", out[-300:])
        own = tmp / "own_fail_fetch.py"
        own.write_text("import sys, json, pathlib\npathlib.Path(%r).write_text(json.dumps({'name': 'daily-fetch', 'level': "
                       "'fail', 'message': 'fetch 自己寫的訊息', 'updatedAt': 'x', 'staleAfterHours': 26}))\nsys.exit(2)\n"
                       % str(DATA / "status.json"))
        daily.SCRIPT["fetch"] = str(own)
        rc, out = run_daily()
        check("fetch 自己剛寫了 fail → 保留它的訊息", rc == 2 and status()["message"] == "fetch 自己寫的訊息", status())
        daily.SCRIPT["fetch"] = scripts["fetch"]

        print("[2] 後面的步驟把 data.json 寫壞 → validate 失敗 → 還原")
        for step in ("enrich", "linkcheck", "featured"):
            bad = tmp / ("corrupt_%s.py" % step)
            bad.write_text(CORRUPT % str(ROOT))
            daily.SCRIPT[step] = str(bad)
            before = (DATA / "data.json").read_bytes()
            rc, out = run_daily()
            after = (DATA / "data.json").read_bytes()
            st = status()
            # fetch 會重寫 data.json（generated_at 不同），所以比對的是「還原後沒有壞資料」且能通過 validate
            d = json.loads(after)
            check("%s 寫壞 → daily 非 0" % step, rc != 0, rc)
            check("%s 寫壞 → data.json 沒有壞的 ai" % step, not any("这个" in json.dumps(i.get("ai") or {}, ensure_ascii=False) for i in d["items"]))
            check("%s 寫壞 → status.json 是 fail 且寫明 validate" % step, st["level"] == "fail" and "validate" in st["message"], st)
            check("%s 寫壞 → 輸出說明已還原" % step, "已還原" in out)
            daily.SCRIPT[step] = scripts[step]
        # 位元組級：fetch 之前的備份 == 還原結果（用不跑 fetch 的 stub 驗證）
        noop = tmp / "noop_fetch.py"
        noop.write_text("")
        daily.SCRIPT["fetch"] = str(noop)
        daily.SCRIPT["featured"] = str(tmp / "corrupt_featured.py")
        before = (DATA / "data.json").read_bytes()
        rc, out = run_daily("--skip", "enrich,linkcheck")
        check("fetch 沒動 data.json、featured 寫壞 → 還原後位元組與 fetch 前相同", rc != 0 and (DATA / "data.json").read_bytes() == before)
        daily.SCRIPT["fetch"], daily.SCRIPT["featured"] = scripts["fetch"], scripts["featured"]

        print("[3] fetch 前沒有 data.json、validate 又失敗 → 不留壞檔")
        (DATA / "data.json").unlink()
        daily.SCRIPT["fetch"] = str(noop)
        wr = tmp / "write_bad.py"
        wr.write_text("import pathlib\npathlib.Path(%r).write_text('{\"壞\": true}')\n" % str(DATA / "data.json"))
        daily.SCRIPT["featured"] = str(wr)
        rc, out = run_daily("--skip", "enrich,linkcheck")
        check("沒有 data.json 可還原 → 壞檔被刪掉", rc != 0 and not (DATA / "data.json").exists())
    finally:
        daily.SCRIPT.update(scripts)
        shutil.rmtree(DATA)
        shutil.copytree(bak, DATA)
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%s" % ("全部通過" if not FAILS else "失敗 %d 項：%s" % (len(FAILS), FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
