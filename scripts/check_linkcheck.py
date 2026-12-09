#!/usr/bin/env python3
"""linkcheck.py 的驗收：本機假 server 驗各種判定、跨天 fails／dead、同天重跑、同主機間隔。

用法：python3 scripts/check_linkcheck.py   （只用暫存資料夾，不碰 data/）
"""
import copy
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG, MODE = [], {"gone": 404, "flap": 404}
LOCK = threading.Lock()


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def _serve(self, head):
        with LOCK:
            LOG.append((time.monotonic(), self.command, self.path))
        p = self.path
        if p == "/gone":
            code = MODE["gone"]
        elif p == "/flap":
            code = MODE["flap"]
        elif p == "/forbidden":
            code = 403
        elif p == "/head405" and head:
            code = 405
        elif p == "/slow":
            time.sleep(20)
            code = 200
        elif p == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/ok")
            self.end_headers()
            return
        else:
            code = 200
        self.send_response(code)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        if not head:
            try:
                self.wfile.write(b"x" * 100)
            except OSError:
                pass

    def do_HEAD(self):
        self._serve(True)

    def do_GET(self):
        self._serve(False)


def serve():
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, "http://127.0.0.1:%d" % s.server_address[1]


FAILS = []


def check(name, cond, extra=""):
    print(("  PASS " if cond else "  FAIL ") + name + (("  " + str(extra)) if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def run(ddir, day, *args, env=None):
    e = dict(os.environ, AIINTEL_TODAY=day, **(env or {}))
    e.pop("AIINTEL_OFFLINE", None) if not (env and "AIINTEL_OFFLINE" in env) else None
    r = subprocess.run([sys.executable, str(ROOT / "linkcheck.py"), "--data-dir", str(ddir), *args],
                       cwd=ROOT, env=e, capture_output=True, text=True, timeout=300)
    return r


def item(i, url, status="active"):
    return {"id": i, "title": i, "url": url, "status": status, "category": "credit", "extra": {"k": [1, "中文"]}}


def strip(d):
    d = copy.deepcopy(d)
    for it in d["items"]:
        it.pop("link", None)
    d["meta"].pop("linkcheck", None)
    return d


def main():
    s1, base = serve()
    s2, slow = serve()
    tmp = Path(tempfile.mkdtemp(prefix="lc-"))
    paths = {"ok": base + "/ok", "gone": base + "/gone", "forbidden": base + "/forbidden", "slow": slow + "/slow",
             "redirect": base + "/redirect", "head405": base + "/head405", "nx": "http://no-such-host.invalid/x"}
    items = [item(k, u) for k, u in paths.items()] + [item("gone-old", base + "/ok2", "gone"),
                                                       item("dup", base + "/ok")]
    data = {"meta": {"today": "x", "counts": {"a": 1}}, "items": items}
    orig = copy.deepcopy(data)
    (tmp / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")

    def state():
        return json.loads((tmp / "linkcheck.json").read_text())["urls"]

    def links():
        return {i["id"]: i.get("link") for i in json.loads((tmp / "data.json").read_text())["items"]}

    print("[1] 第一天：各種判定")
    r = run(tmp, "2026-01-01")
    print(r.stdout.strip(), r.stderr.strip())
    check("exit 0", r.returncode == 0)
    st = state()
    want = {"ok": "ok", "gone": "broken", "forbidden": "unknown", "slow": "unknown", "redirect": "ok",
            "head405": "ok", "nx": "broken"}
    for k, w in want.items():
        check("%s -> %s" % (k, w), st[paths[k]]["state"] == w, st[paths[k]])
    check("同 url 只檢查一次（/ok 一次 HEAD）", sum(1 for _, m, p in LOG if p == "/ok" and m == "HEAD") <= 2)
    L = links()
    check("第一天無 dead", not any(v and v["dead"] for v in L.values()))
    check("非 active 無 link", "link" not in json.loads((tmp / "data.json").read_text())["items"][7])
    d = json.loads((tmp / "data.json").read_text())
    check("data.json 除 link／meta.linkcheck 外不變", strip(d) == orig)
    check("meta.linkcheck 有值", d["meta"]["linkcheck"]["checked"] == 7, d["meta"].get("linkcheck"))

    print("[3] 同一天重跑 -> 0 次請求")
    n0 = len(LOG)
    r = run(tmp, "2026-01-01")
    check("0 次請求", len(LOG) == n0, len(LOG) - n0)
    check("摘要 這次 0 個", "這次 0 個" in r.stdout, r.stdout)

    print("[2] 第二天：fails 變 2、dead")
    r = run(tmp, "2026-01-02")
    print(r.stdout.strip())
    st = state()
    check("gone fails=2", st[paths["gone"]]["fails"] == 2, st[paths["gone"]])
    check("nx fails=2", st[paths["nx"]]["fails"] == 2, st[paths["nx"]])
    check("forbidden fails=0", st[paths["forbidden"]]["fails"] == 0)
    L = links()
    check("gone dead", L["gone"]["dead"] is True and L["nx"]["dead"] is True, L)
    check("ok 不 dead", L["ok"]["dead"] is False and L["forbidden"]["dead"] is False)
    check("摘要列出 dead", "失效 gone" in r.stdout and "失效 nx" in r.stdout)

    print("[2b] 第三天：/gone 改回 200 -> fails 歸零")
    MODE["gone"] = 200
    r = run(tmp, "2026-01-03")
    st = state()
    check("gone ok fails=0", st[paths["gone"]]["state"] == "ok" and st[paths["gone"]]["fails"] == 0, st[paths["gone"]])
    check("gone dead=false", links()["gone"]["dead"] is False)
    check("nx 仍 dead", links()["nx"]["dead"] is True)

    print("[離線] AIINTEL_OFFLINE=1 只附狀態檔")
    n0 = len(LOG)
    r = run(tmp, "2026-01-04", env={"AIINTEL_OFFLINE": "1"})
    check("離線 0 請求、exit 0", len(LOG) == n0 and r.returncode == 0)
    check("離線仍附 link", links()["nx"]["dead"] is True)

    print("[dry-run]")
    before = (tmp / "data.json").read_bytes(), (tmp / "linkcheck.json").read_bytes()
    n0 = len(LOG)
    r = run(tmp, "2026-01-05", "--dry-run")
    check("dry-run 不連網不寫檔", len(LOG) == n0 and before == ((tmp / "data.json").read_bytes(), (tmp / "linkcheck.json").read_bytes()))
    check("dry-run 有主機分布", "主機分布" in r.stdout, r.stdout)

    print("[4] 同主機間隔 >= 1 秒（10 個 url）")
    tmp2 = Path(tempfile.mkdtemp(prefix="lc-"))
    its = [item("p%d" % i, base + "/page%d" % i) for i in range(10)]
    (tmp2 / "data.json").write_text(json.dumps({"meta": {}, "items": its}))
    LOG.clear()
    r = run(tmp2, "2026-02-01")
    ts = sorted(t for t, _, p in LOG if p.startswith("/page"))
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    print("  請求 %d 次，最小間隔 %.3f 秒" % (len(ts), min(gaps) if gaps else -1))
    check("10 個 url 都有請求且間隔 >= 1 秒（容許 0.02 計時誤差）", len(ts) >= 10 and min(gaps) >= 0.98, gaps)

    print("[7] 非連續的兩次 broken 不算 dead（中間夾 unknown 歸零）")
    tmp4 = Path(tempfile.mkdtemp(prefix="lc-"))
    (tmp4 / "data.json").write_text(json.dumps({"meta": {}, "items": [item("flap", base + "/flap")]}))

    def flap(day, code, want_state, want_fails, want_dead):
        MODE["flap"] = code
        run(tmp4, day)
        rec = json.loads((tmp4 / "linkcheck.json").read_text())["urls"][base + "/flap"]
        lk = json.loads((tmp4 / "data.json").read_text())["items"][0]["link"]
        check("%s %s -> %s fails=%d dead=%s" % (day, code, want_state, want_fails, want_dead),
              rec["state"] == want_state and rec["fails"] == want_fails and lk["dead"] is want_dead, (rec, lk))
    flap("2026-04-01", 404, "broken", 1, False)
    flap("2026-04-02", 403, "unknown", 0, False)        # 被擋：連續中斷
    flap("2026-04-03", 404, "broken", 1, False)          # 又 broken：從 1 重算，不是 2
    flap("2026-04-04", 404, "broken", 2, True)           # 連續兩次 broken 才 dead
    flap("2026-04-05", 403, "unknown", 0, False)         # dead 之後被擋 → 解除
    flap("2026-04-06", 200, "ok", 0, False)

    print("[預算] LINKCHECK_BUDGET 到時就停")
    tmp3 = Path(tempfile.mkdtemp(prefix="lc-"))
    (tmp3 / "data.json").write_text(json.dumps({"meta": {}, "items": its}))
    r = run(tmp3, "2026-02-01", env={"LINKCHECK_BUDGET": "3"})
    n = len(json.loads((tmp3 / "linkcheck.json").read_text())["urls"])
    check("預算 3 秒只檢查部分（0 < n < 10）且 exit 0", r.returncode == 0 and 0 < n < 10, (n, r.stdout))

    print("[執行鎖] 活著的 pid 持鎖 -> 略過；死鎖 -> 清掉；結束後鎖檔消失")
    lock = tmp / ".linkcheck.lock"
    holder = subprocess.Popen(["sleep", "30"])
    try:
        lock.write_text(str(holder.pid))
        before = ((tmp / "data.json").read_bytes(), (tmp / "linkcheck.json").read_bytes())
        n0 = len(LOG)
        r = run(tmp, "2026-03-01")
        check("鎖被活著的 pid 持有：exit 0、印訊息、不連網不寫檔",
              r.returncode == 0 and "另一個 linkcheck" in r.stdout and len(LOG) == n0
              and before == ((tmp / "data.json").read_bytes(), (tmp / "linkcheck.json").read_bytes()), r.stdout)
        check("別人的鎖不被刪", lock.exists() and lock.read_text() == str(holder.pid))
    finally:
        holder.kill()
        holder.wait()
    r = run(tmp, "2026-03-01")
    check("死 pid 的殘留鎖：自動清掉並照常執行", r.returncode == 0 and "另一個 linkcheck" not in r.stdout and "連結檢查：這次" in r.stdout, r.stdout)
    check("結束後鎖檔已刪", not lock.exists())
    lock.write_text("not-a-pid")
    r = run(tmp, "2026-03-01")
    check("鎖檔內容壞掉：視為殘留、照常執行並刪除", "連結檢查：這次" in r.stdout and not lock.exists(), r.stdout)

    print("[壞資料] data.json 讀不到 -> exit 1")
    r = run(tmp / "nope", "2026-01-01")
    check("exit 1", r.returncode == 1)

    print("[中途出錯] run_checks 完成幾筆後丟例外 -> 已完成的真的存進 linkcheck.json、其餘留到下次")
    import contextlib
    import importlib
    import io
    sys.path.insert(0, str(ROOT))
    LC = importlib.import_module("linkcheck")
    tmp5 = Path(tempfile.mkdtemp(prefix="lc-"))
    five = [item("e%d" % i, base + "/ok%d" % i) for i in range(5)]
    (tmp5 / "data.json").write_text(json.dumps({"meta": {}, "items": five}))
    real = LC.run_checks
    seen_results = []

    def boom(urls, deadline, results=None):
        seen_results.append(results)
        for u in urls[:2]:                         # 假裝只做完前 2 個就出錯
            results[u] = (200, "ok")
        raise RuntimeError("模擬 run_checks 中途出錯")

    old_today = os.environ.get("AIINTEL_TODAY")
    os.environ["AIINTEL_TODAY"] = "2026-05-01"
    os.environ.pop("AIINTEL_OFFLINE", None)
    LC.run_checks = boom
    err = io.StringIO()
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = LC.main(["--data-dir", str(tmp5)])
    finally:
        LC.run_checks = real
        if old_today is None:
            os.environ.pop("AIINTEL_TODAY", None)
        else:
            os.environ["AIINTEL_TODAY"] = old_today
    saved = json.loads((tmp5 / "linkcheck.json").read_text())["urls"]
    check("呼叫端有建立 results dict 傳進 run_checks", len(seen_results) == 1 and isinstance(seen_results[0], dict), seen_results)
    check("例外時 exit 0、印警告", code == 0 and "已完成的部分照存" in err.getvalue(), (code, err.getvalue()))
    check("已完成的 2 筆真的存進 linkcheck.json（沒被丟掉），其餘 3 筆沒存",
          sorted(saved) == sorted(base + "/ok%d" % i for i in range(2)) and all(v["state"] == "ok" for v in saved.values()), sorted(saved))
    done = {i["id"]: i["link"]["state"] for i in json.loads((tmp5 / "data.json").read_text())["items"]}
    check("data.json 的 link：完成的 ok、沒完成的 unchecked", [done["e0"], done["e1"], done["e2"]] == ["ok", "ok", "unchecked"], done)
    got = real([base + "/ok7"], time.monotonic() + 30, results := {})
    check("run_checks 真的寫進傳入的 dict（也回傳同一個）", got is results and base + "/ok7" in results, results)

    print("[條款限制來源] 不檢查：0 個請求打到這些主機、link.state=unchecked、狀態檔舊紀錄清掉（假 _one_request，不連網）")
    import importlib.util
    from fetch import restricted as RS
    spec = importlib.util.spec_from_file_location("fetch_main", ROOT / "fetch.py")
    FM = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(FM)
    tos_attr = [a for a in FM.ATTRIBUTION if a.get("tos_restricted")]
    check("ATTRIBUTION 每個 tos_restricted 來源的站台主機都在 TOS_HOSTS", tos_attr and all(
        RS.is_tos_host(a["url"]) for a in tos_attr), [a["url"] for a in tos_attr])
    check("is_tos_host：子網域算、前綴相近的別站不算、壞網址不炸",
          RS.is_tos_host("https://www.competehub.dev/zh/x") and RS.is_tos_host("http://a.b.yangmao.ai:8080/")
          and RS.is_tos_host("https://YANGMAO.AI/") and not RS.is_tos_host("https://notyangmao.ai/")
          and not RS.is_tos_host("https://competehub.dev.evil.test/") and not RS.is_tos_host("not a url") and not RS.is_tos_host(None))
    attr = [{"source": "competehub", "tos_restricted": True}, {"source": "yangmao", "tos_restricted": True}, {"source": "aifree"}]

    def tos_item(i, url, *names, status="active"):
        d = item(i, url, status)
        d["sources"] = [{"name": n, "ref": i} for n in names]
        return d
    ch_url, ym_url = "https://www.competehub.dev/zh/competitions/x", "https://yangmao.ai/zh/deals/z"
    openai_url, sub_url = "https://openai.test/signup", "https://sub.yangmao.ai/p"
    its = [tos_item("ch", ch_url, "competehub"), tos_item("ym-site", ym_url, "yangmao"),
           tos_item("ym-official", openai_url, "yangmao"),                      # 所有來源都是 tos_restricted → 不檢查
           tos_item("mixed", "https://normal.test/m", "competehub", "aifree"),  # 還有正常來源 → 照常檢查
           tos_item("sub", sub_url, "aifree"),                                  # 正常來源，但網址在條款限制來源的站 → 不檢查
           tos_item("near", "https://notyangmao.ai/x", "aifree"),               # 前綴相近的別站 → 照常檢查
           tos_item("plain", "https://normal.test/a", "aifree"),
           tos_item("ch-gone", "https://competehub.dev/old", "competehub", status="gone")]
    skip_hosts_urls = {ch_url, ym_url, openai_url, sub_url, "https://competehub.dev/old"}
    tmp6 = Path(tempfile.mkdtemp(prefix="lc-"))
    (tmp6 / "data.json").write_text(json.dumps({"meta": {"attribution": attr}, "items": its}, ensure_ascii=False))
    old_rec = {"code": 200, "state": "ok", "checked_at": "2025-12-01", "fails": 0, "first_fail": None, "last_fail": None}
    stale = {ch_url: old_rec, ym_url: old_rec, openai_url: old_rec, sub_url: old_rec, "https://competehub.dev/old": old_rec,
             "https://normal.test/a": old_rec}
    (tmp6 / "linkcheck.json").write_text(json.dumps({"version": 1, "urls": stale, "gone": {"https://www.yangmao.ai/zh/gone": "2026-11-01"}}))

    def lc_run(day, offline=False, *args):
        hit = []

        def fake(method, url):
            hit.append(url)
            return 200, None
        real1, real2 = LC._one_request, LC.HOST_GAP
        LC._one_request, LC.HOST_GAP = fake, 0
        os.environ["AIINTEL_TODAY"] = day
        if offline:
            os.environ["AIINTEL_OFFLINE"] = "1"
        else:
            os.environ.pop("AIINTEL_OFFLINE", None)
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                code = LC.main(["--data-dir", str(tmp6), *args])
        finally:
            LC._one_request, LC.HOST_GAP = real1, real2
            os.environ.pop("AIINTEL_OFFLINE", None)
            if old_today is None:
                os.environ.pop("AIINTEL_TODAY", None)
            else:
                os.environ["AIINTEL_TODAY"] = old_today
        return code, hit, out.getvalue()

    def lc_state():
        return json.loads((tmp6 / "linkcheck.json").read_text())

    before_dry = ((tmp6 / "data.json").read_bytes(), (tmp6 / "linkcheck.json").read_bytes())
    code, hit, out = lc_run("2026-06-01", False, "--dry-run")
    check("dry-run：不連網、不寫檔（舊紀錄還在）", code == 0 and not hit
          and before_dry == ((tmp6 / "data.json").read_bytes(), (tmp6 / "linkcheck.json").read_bytes()))
    code, hit, out = lc_run("2026-06-01", offline=True)
    st6 = lc_state()
    check("離線也清掉舊紀錄並寫回狀態檔", code == 0 and not any(RS.is_tos_host(u) or u == openai_url for u in st6["urls"])
          and not any(RS.is_tos_host(u) for u in st6["gone"]) and "https://normal.test/a" in st6["urls"], (out, st6))
    check("離線 0 個請求", not hit, hit)
    stale_back = dict(stale)
    st6["urls"] = stale_back
    (tmp6 / "linkcheck.json").write_text(json.dumps(st6))
    code, hit, out = lc_run("2026-06-02")
    print("  ", out.strip().replace("\n", "\n   "))
    st6 = lc_state()
    check("連網模式：0 個請求打到 competehub.dev／yangmao.ai（含子網域）", code == 0 and not any(RS.is_tos_host(u) for u in hit), hit)
    check("所有來源都是 tos_restricted 的項目網址（官方連結 openai.test）不檢查", openai_url not in hit, hit)
    check("還有正常來源的 mixed、前綴相近的別站、一般項目照常檢查",
          {"https://normal.test/m", "https://notyangmao.ai/x", "https://normal.test/a"} <= set(hit), hit)
    check("linkcheck.json 沒有這些主機的紀錄、也沒有 openai.test", not any(RS.is_tos_host(u) or u == openai_url for key in ("urls", "gone")
                                                                  for u in st6[key]), st6)
    L6 = {i["id"]: i.get("link") for i in json.loads((tmp6 / "data.json").read_text())["items"]}
    check("這些項目 link.state=unchecked、dead=False", all(L6[k] == {"state": "unchecked", "checked_at": None, "dead": False}
                                                    for k in ("ch", "ym-site", "ym-official", "sub")), L6)
    check("mixed／near／plain 有檢查結果、gone 項目沒有 link", all(L6[k]["state"] == "ok" for k in ("mixed", "near", "plain"))
          and "ch-gone" in L6 and L6["ch-gone"] is None, L6)
    code, hit, out = lc_run("2026-06-03", False, "--only-ids", "ch,ym-site,ym-official,sub,plain")
    check("--only-ids 指到這些項目也不檢查（只有 plain 被檢查）", hit == ["https://normal.test/a"], hit)

    print("\n%s" % ("全部通過" if not FAILS else "失敗 %d 項：%s" % (len(FAILS), FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
