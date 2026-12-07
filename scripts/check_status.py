#!/usr/bin/env python3
"""驗 data/status.json 的三種 level（用 .cache 離線跑 fetch.py；會備份整個 data/，跑完全部還原，包含 status.json，
不會把測試用的 fail／warn 留在真的 status.json）。
用法：python3 scripts/check_status.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def run(env_extra, args=()):
    env = dict(os.environ, AIINTEL_OFFLINE="1", **env_extra)
    env.pop("AIINTEL_FAIL", None) if "AIINTEL_FAIL" not in env_extra else None
    r = subprocess.run([sys.executable, str(ROOT / "fetch.py"), *args], cwd=ROOT, env=env, capture_output=True, text=True)
    st = json.loads((DATA / "status.json").read_text())
    return r, st


PARTIAL_RUNNER = """
import runpy, sys
sys.path.insert(0, %r)
from fetch.sources import cn_grants as cg
_orig = cg.fetch
def _fetch(at):
    out = _orig(at)
    cg.ERRORS.append("ncsti：模擬單一子來源失敗（沿用上一份）")      # 模擬子來源失敗：fetch() 仍回傳其餘項目
    return out
cg.fetch = _fetch
sys.argv = ["fetch.py"]
runpy.run_path(%r, run_name="__main__")
"""


def run_partial():
    """跑 fetch.py，但讓 cn_grants.fetch() 帶著 ERRORS 回傳（模擬單一子來源失敗）。"""
    env = dict(os.environ, AIINTEL_OFFLINE="1")
    env.pop("AIINTEL_FAIL", None)
    code = PARTIAL_RUNNER % (str(ROOT), str(ROOT / "fetch.py"))
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    return r, json.loads((DATA / "status.json").read_text())


def check_shape(st):
    assert st["name"] == "daily-fetch" and st["level"] in ("ok", "warn", "fail"), st
    assert st["updatedAt"].endswith("+08:00") and st["staleAfterHours"] == 26, st
    assert st["message"] and len(st["message"]) <= 120, st


def main():
    with tempfile.TemporaryDirectory() as tmp:
        bak = Path(tmp) / "data"
        shutil.copytree(DATA, bak)
        status_before = (DATA / "status.json").read_bytes() if (DATA / "status.json").exists() else None
        try:
            run({})                                       # 先跑一次讓上一份快照齊全
            r, st = run({})
            check_shape(st)
            assert r.returncode == 0, r.stdout[-500:]
            assert st["level"] in ("ok", "warn"), st
            if st["level"] == "ok":
                assert "共" in st["message"] and "消失" in st["message"], st
            print("正常：", st["level"], st["message"])
            r, st = run({"AIINTEL_FAIL": "aifree,sourcey"})
            check_shape(st)
            assert st["level"] == "warn" and "aifree" in st["message"] and "sourcey" in st["message"], st
            print("來源失敗：", st["level"], st["message"])
            run({})                                       # 清掉上一輪的失敗紀錄
            r, st = run({"AIINTEL_FAIL": "aifree"}, ["--only", "aifree"])
            check_shape(st)
            assert st["level"] == "fail" and r.returncode == 2 and "aifree" in st["message"], st   # 要跑的全失敗
            print("--only 全失敗：", st["level"], st["message"])
            # --only 成功跑完不該 exit 2：就算「沒跑的來源」上次失敗又沒有上一份快照（舊寫法拿它的數量去跟 --only 的來源數比）
            (DATA / "sources" / "superteam.json").unlink(missing_ok=True)
            r, st = run({"AIINTEL_FAIL": "superteam"})
            assert st["level"] == "warn" and "superteam" in st["message"], st
            r, st = run({}, ["--only", "aifree"])
            check_shape(st)
            assert r.returncode == 0, ("--only 成功跑完不該 exit 非 0", r.returncode, r.stdout[-500:])
            assert st["level"] in ("ok", "warn") and st["level"] != "fail", st
            print("--only 成功：exit 0，", st["level"], st["message"])
            r, st = run_partial()
            check_shape(st)
            assert r.returncode == 0, r.stdout[-500:]
            assert st["level"] == "warn" and "cn_grants 部分失敗：ncsti" in st["message"], st
            cg = next(s for s in json.loads((DATA / "run.json").read_text())["sources"] if s["name"] == "cn_grants")
            assert cg["status"] == "ok" and cg["partial"] and cg["partial"][0].startswith("ncsti："), cg
            print("來源部分失敗：", st["level"], st["message"])
            run({})                                       # 清掉 partial
        finally:
            shutil.rmtree(DATA)
            shutil.copytree(bak, DATA)
            if status_before is None:
                (DATA / "status.json").unlink(missing_ok=True)
            else:
                (DATA / "status.json").write_bytes(status_before)
    print("check_status ✓")


if __name__ == "__main__":
    main()
