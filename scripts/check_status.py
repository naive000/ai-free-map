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
