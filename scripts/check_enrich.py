#!/usr/bin/env python3
"""enrich.py 的驗收：全部用 data/data.json 的「複本」，不碰真的 data/。

用法：python3 scripts/check_enrich.py [--workdir DIR] [--keep] [--skip-live] [--table-out FILE]
  步驟 1 沒金鑰 → exit 0、data.json 位元不變
  步驟 2 --dry-run 沒有網路呼叫、印估算
  步驟 3 真的呼叫 DeepSeek 處理 40 筆（需要 DEEPSEEK_API_KEY；沒有就略過 3、4 並說明）
  步驟 4 同參數再跑一次 → 0 次 API 呼叫
  步驟 5 假 urlopen：JSON 壞、缺一筆、欄位不合法、401、連續逾時、重試後成功、預算上限；輸出絕不含金鑰
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import enrich  # noqa: E402

FAKE_KEY = "sk-FAKEKEY-do-not-leak-0123456789abcdef"
SIMPLIFIED = "这个为发时国会过还开关应级亿务术员奖获"
CJK = lambda s: any("一" <= c <= "鿿" for c in s)  # noqa: E731
SIMP_SET = set(SIMPLIFIED) | set("额积领费户请认证资网络动态环线简体数据实现创办评选")
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("  ✓ " if ok else "  ✗ ") + name + (("：" + str(detail)) if detail and not ok else ""))
    return ok


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def fresh(workdir, src):
    d = Path(workdir)
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    shutil.copy(src, d / "data.json")
    return d


def strip_ai(data):
    d = json.loads(json.dumps(data))
    for it in d["items"]:
        it.pop("ai", None)
    d["meta"].pop("enrich", None)
    return d


def dump(d):
    return json.dumps(d, ensure_ascii=False, indent=1) + "\n"


def run_cli(d, args, env_extra=None, drop_key=False):
    env = dict(os.environ)
    if drop_key:
        env.pop("DEEPSEEK_API_KEY", None)
    env.update(env_extra or {})
    p = subprocess.run([sys.executable, str(ROOT / "enrich.py"), "--data-dir", str(d)] + args,
                       capture_output=True, text=True, env=env, cwd=str(ROOT))
    return p


class FakeResp:
    def __init__(self, body):
        self.body = body if isinstance(body, bytes) else body.encode("utf-8")

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def chat_body(content, usage=None):
    return json.dumps({"choices": [{"message": {"content": content}}],
                       "usage": usage or {"prompt_tokens": 1000, "completion_tokens": 500,
                                          "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 1000}})


def good_rows(req, drop=(), mutate=None):
    msgs = json.loads(req.data.decode())["messages"]
    rows = json.loads(msgs[1]["content"].split("\n", 1)[1])
    out = []
    for r in rows:
        if r["id"] in drop:
            continue
        o = {"id": r["id"], "title_zh": "測試標題 " + r["title"][:10], "summary_zh": "測試重點", "tw": "unknown",
             "tw_reason": "原文未寫資格", "needs_company": None, "needs_card": None}
        if mutate:
            mutate(o)
        out.append(o)
    return json.dumps({"items": out}, ensure_ascii=False)


class Sim:
    """換掉 enrich 內的 urlopen／sleep，記錄呼叫並捕捉輸出。handler(n, req) 回 FakeResp 或丟例外。"""

    def __init__(self, handler):
        self.handler, self.calls, self.sleeps, self.timeouts = handler, 0, [], []

    def run(self, argv):
        real_open, real_sleep = enrich.urllib.request.urlopen, enrich.time.sleep

        def fake_open(req, timeout=None):
            self.calls += 1
            self.timeouts.append(timeout)
            return self.handler(self.calls, req)

        enrich.urllib.request.urlopen = fake_open
        enrich.time.sleep = lambda s: self.sleeps.append(s)
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.rc = enrich.main(argv)
        finally:
            enrich.urllib.request.urlopen, enrich.time.sleep = real_open, real_sleep
        self.out, self.err = out.getvalue(), err.getvalue()
        return self


def no_leak(d, *texts):
    blob = "".join(texts)
    for p in Path(d).glob("*"):
        blob += p.read_text(errors="ignore")
    return FAKE_KEY not in blob and os.environ.get("DEEPSEEK_API_KEY", "\0") not in blob


def pick_ids(items, n=40, seed=7):
    act = sorted((i for i in items if i["status"] == "active"), key=lambda i: i["id"])
    rnd = random.Random(seed)
    used = set()

    def en(it):
        return not CJK((it.get("title") or "") + (it.get("description") or "")[:200])

    def simp(it):
        t = (it.get("title") or "") + (it.get("description") or "")
        return any(c in SIMP_SET for c in t)

    def take(pred, k):
        c = [i for i in act if i["id"] not in used and pred(i)]
        rnd.shuffle(c)
        got = c[:k]
        used.update(i["id"] for i in got)
        return got

    picks = take(lambda i: i["category"] == "hackathon" and en(i), 8)
    picks += take(lambda i: i["category"] in ("credit", "startup", "deal") and en(i), 8)
    picks += take(lambda i: i["category"] == "checkin" and simp(i), 8)
    picks += take(lambda i: i["category"] == "grant" and "us" in (i.get("region") or []), 6)
    picks += take(lambda i: "taiwan" in (i.get("region") or []), 3)
    picks += take(lambda i: True, n - len(picks))
    return picks[:n]


def validate_ai(it):
    """回傳錯誤字串清單。"""
    ai, errs = it.get("ai"), []
    if not isinstance(ai, dict):
        return ["沒有 ai"]
    spec = {"title_zh": str, "summary_zh": str, "tw": str, "tw_reason": str, "model": str, "at": str, "hash": str}
    for k, t in spec.items():
        if not isinstance(ai.get(k), t) or not ai[k]:
            errs.append("欄位 %s 缺或型別錯" % k)
    for k in ("needs_company", "needs_card"):
        if k not in ai or not (ai[k] is None or isinstance(ai[k], bool)):
            errs.append("欄位 %s 型別錯" % k)
    if ai.get("tw") not in ("yes", "no", "unknown"):
        errs.append("tw 不合法")
    if len(ai.get("title_zh", "")) > enrich.TITLE_MAX:
        errs.append("title_zh 超長")
    if len(ai.get("summary_zh", "")) > enrich.SUMMARY_MAX:
        errs.append("summary_zh 超長")
    if len(ai.get("tw_reason", "")) > enrich.REASON_MAX:
        errs.append("tw_reason 超長")
    bad = [c for c in ai.get("title_zh", "") + ai.get("summary_zh", "") + ai.get("tw_reason", "") if c in SIMP_SET]
    if bad:
        errs.append("含簡體字 " + "".join(sorted(set(bad))))
    if it.get("requires_card") is not None and ai.get("needs_card") != bool(it["requires_card"]):
        errs.append("needs_card 沒沿用 requires_card")
    return errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--skip-live", action="store_true")
    ap.add_argument("--table-out")
    ap.add_argument("--src", help="要複製的 data.json（預設 data/data.json）；固定一份可讓多輪比較挑到同樣 40 筆")
    a = ap.parse_args()
    tmp = None
    if a.workdir:
        base = Path(a.workdir)
    else:
        tmp = tempfile.mkdtemp(prefix="enrich-test-")
        base = Path(tmp)
    src = Path(a.src) if a.src else ROOT / "data" / "data.json"
    snapshot = base / "_src_data.json"
    base.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, snapshot)               # 之後全部用這份凍結的複本，避免別人同時改 data/
    # 每日流程跑完的 data.json 已附好 ai；這支驗收的前提是「還沒加值的 data.json」，所以複本先拿掉 ai 與 meta.enrich
    snapshot.write_text(dump(strip_ai(json.loads(snapshot.read_text()))))
    live_key = os.environ.get("DEEPSEEK_API_KEY")
    work = base / "w"

    print("步驟 1：不帶金鑰")
    d = fresh(work, snapshot)
    before = sha(d / "data.json")
    p = run_cli(d, [], drop_key=True)
    check("exit 0", p.returncode == 0, p.stderr[-300:])
    check("data.json 位元不變", sha(d / "data.json") == before)
    check("印出說明", "沒有 DEEPSEEK_API_KEY" in p.stdout, p.stdout)
    print("   ", p.stdout.strip())
    p = run_cli(d, [], env_extra={"AIINTEL_OFFLINE": "1"})
    check("AIINTEL_OFFLINE=1 也 exit 0 且不變", p.returncode == 0 and sha(d / "data.json") == before)

    print("步驟 2：--dry-run 無網路呼叫")
    d = fresh(work, snapshot)
    before = sha(d / "data.json")
    os.environ["DEEPSEEK_API_KEY"] = FAKE_KEY
    sim = Sim(lambda n, r: (_ for _ in ()).throw(AssertionError("dry-run 不該連網"))).run(["--data-dir", str(d), "--dry-run", "--max", "40"])
    check("0 次 urlopen", sim.calls == 0, sim.calls)
    check("exit 0 且印估算", sim.rc == 0 and "[dry-run]" in sim.out and "$" in sim.out)
    check("dry-run 不寫任何檔", sha(d / "data.json") == before and sorted(x.name for x in d.iterdir()) == ["data.json"])
    print("   ", sim.out.splitlines()[0]); print("   ", sim.out.splitlines()[1])
    if live_key:
        os.environ["DEEPSEEK_API_KEY"] = live_key
    else:
        os.environ.pop("DEEPSEEK_API_KEY", None)

    table_rows = []
    if live_key and not a.skip_live:
        print("步驟 3：真的呼叫（40 筆）")
        d = fresh(work, snapshot)
        orig_raw = (d / "data.json").read_text()
        orig = json.loads(orig_raw)
        picks = pick_ids(orig["items"])
        ids = [i["id"] for i in picks]
        check("挑到 40 筆", len(ids) == 40, len(ids))
        cats = {}
        for i in picks:
            cats[i["category"]] = cats.get(i["category"], 0) + 1
        print("    類別分布", cats)
        p = run_cli(d, ["--max", "40", "--only-ids", ",".join(ids)])
        print("   ", p.stdout.strip().splitlines()[-1] if p.stdout.strip() else "", p.stderr.strip()[-300:])
        check("exit 0", p.returncode == 0, p.stderr[-300:])
        new_raw = (d / "data.json").read_text()
        new = json.loads(new_raw)
        by = {i["id"]: i for i in new["items"]}
        errs = {i: validate_ai(by[i]) for i in ids}
        bad = {i: e for i, e in errs.items() if e}
        check("40 筆 ai 欄位齊全、型別對、無簡體字、長度合規", not bad, json.dumps(bad, ensure_ascii=False)[:600])
        check("沒被挑的 item 沒有 ai", all("ai" not in i for i in new["items"] if i["id"] not in set(ids)))
        check("除了 ai 與 meta.enrich，data.json 逐字相同", dump(strip_ai(new)) == orig_raw)
        check("meta.enrich 有 done/pending/at", {"done", "pending", "at"} <= set(new["meta"].get("enrich", {})))
        cache = json.loads((d / "enrich.json").read_text())
        check("enrich.json 有 40 筆且 version=1", cache.get("version") == 1 and len(cache["items"]) == 40)
        usage = json.loads((d / "enrich_usage.json").read_text())
        print("    用量", json.dumps(usage, ensure_ascii=False))
        check("金鑰不在任何輸出與檔案", live_key not in p.stdout + p.stderr + "".join(
            f.read_text(errors="ignore") for f in d.glob("*.json")))
        for i in picks:
            ai = by[i["id"]].get("ai") or {}
            table_rows.append((i["category"], i["title"], ai))

        print("步驟 4：同參數再跑一次")
        before = (d / "data.json").read_text()
        calls = []
        real = enrich.urllib.request.urlopen
        enrich.urllib.request.urlopen = lambda *x, **k: calls.append(1) or (_ for _ in ()).throw(AssertionError("不該連網"))
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                rc = enrich.main(["--data-dir", str(d), "--max", "40", "--only-ids", ",".join(ids)])
        finally:
            enrich.urllib.request.urlopen = real
        check("0 次 API 呼叫", not calls and rc == 0, len(calls))
        check("這次新增 0", "這次新增 0" in out.getvalue(), out.getvalue())
        again = json.loads((d / "data.json").read_text())
        check("ai 與上次完全相同", {i["id"]: i.get("ai") for i in again["items"]} == {i["id"]: i.get("ai") for i in new["items"]})
        print("   ", out.getvalue().strip())
        if a.table_out:
            Path(a.table_out).write_text(json.dumps(
                [{"category": c, "title": t, "ai": ai} for c, t, ai in table_rows], ensure_ascii=False, indent=1))
    else:
        print("步驟 3、4：略過（沒有 DEEPSEEK_API_KEY 或指定 --skip-live）")

    print("步驟 5：假 urlopen 模擬")
    os.environ["DEEPSEEK_API_KEY"] = FAKE_KEY
    ACTIVE = lambda dd: sum(1 for i in json.loads((dd / "data.json").read_text())["items"] if i["status"] == "active")  # noqa: E731

    def scenario(label, handler, argv_extra=("--max", "16"), setup=None):
        d = fresh(work, snapshot)
        if setup:
            setup(d)
        raw = (d / "data.json").read_text()
        sim = Sim(handler).run(["--data-dir", str(d)] + list(argv_extra))
        new = json.loads((d / "data.json").read_text())
        check(label + "：exit 0", sim.rc == 0, sim.rc)
        check(label + "：除 ai／meta.enrich 外 data.json 不變", dump(strip_ai(new)) == raw)
        check(label + "：輸出與檔案不含金鑰", no_leak(d, sim.out, sim.err))
        return sim, d, new

    # a. JSON 壞掉：每批重試 2 次（共 3 次呼叫），連 3 批失敗就停
    sim, d, new = scenario("JSON 壞掉", lambda n, r: FakeResp(chat_body("{not json")), ("--max", "80"))
    check("JSON 壞掉：呼叫 9 次（3 批 × 3 次）後停止", sim.calls == 9, sim.calls)
    check("JSON 壞掉：重試間隔 3、8 秒", sim.sleeps[:2] == [3, 8], sim.sleeps)
    check("JSON 壞掉：沒寫任何 ai", not any("ai" in i for i in new["items"]))
    check("JSON 壞掉：meta.enrich.error 有一句話", "連續 3 批" in new["meta"]["enrich"].get("error", ""), new["meta"].get("enrich"))

    # b. 缺一筆
    sim, d, new = scenario("缺一筆", lambda n, r: FakeResp(chat_body(good_rows(r, drop={"3"}))), ("--max", "8"))
    got = [i for i in new["items"] if "ai" in i]
    check("缺一筆：寫入 7 筆、第 3 筆跳過", len(got) == 7 and sim.calls == 1, (len(got), sim.calls))
    check("缺一筆：待處理比總數少 7", new["meta"]["enrich"]["pending"] == ACTIVE(d) - 7, new["meta"]["enrich"])

    # c. 欄位不合法（tw=maybe、needs_card 是字串、缺 summary_zh）→ 該筆跳過
    state = {"i": 0}

    def mut(o):
        state["i"] += 1
        if state["i"] == 1:
            o["tw"] = "maybe"
        elif state["i"] == 2:
            o["needs_card"] = "no"
        elif state["i"] == 3:
            del o["summary_zh"]
    sim, d, new = scenario("欄位不合法", lambda n, r: FakeResp(chat_body(good_rows(r, mutate=mut))), ("--max", "8"))
    check("欄位不合法：只收 5 筆", sum(1 for i in new["items"] if "ai" in i) == 5)

    # d. 401
    def h401(n, r):
        raise urllib.error.HTTPError("https://x", 401, "Unauthorized", {}, io.BytesIO(b"Bearer " + FAKE_KEY.encode()))
    sim, d, new = scenario("401", h401, ("--max", "80"))
    check("401：只呼叫 1 次", sim.calls == 1, sim.calls)
    check("401：meta.enrich.error 寫明原因", "401" in new["meta"]["enrich"].get("error", ""), new["meta"]["enrich"])
    check("401：stderr 有明確訊息", "金鑰" in sim.err, sim.err)
    sim, d, new = scenario("402", lambda n, r: (_ for _ in ()).throw(urllib.error.HTTPError("https://x", 402, "x", {}, io.BytesIO(b""))), ("--max", "80"))
    check("402：只呼叫 1 次且說明餘額", sim.calls == 1 and "餘額" in new["meta"]["enrich"].get("error", ""), (sim.calls, new["meta"]["enrich"]))

    # e. 連續逾時（例外訊息故意帶金鑰，測遮罩）
    def timeout(n, r):
        raise urllib.error.URLError("timed out (Authorization: Bearer %s)" % FAKE_KEY)
    sim, d, new = scenario("連續逾時", timeout, ("--max", "80"))
    check("連續逾時：呼叫 9 次後停止", sim.calls == 9, sim.calls)
    check("連續逾時：stderr 有訊息", "批次失敗" in sim.err and "***" in sim.err, sim.err[:300])
    check("連續逾時：meta.enrich.error", "連續 3 批" in new["meta"]["enrich"].get("error", ""))

    # f. 第 1 次失敗、重試成功
    def flaky(n, r):
        if n == 1:
            raise urllib.error.HTTPError("https://x", 503, "busy", {}, io.BytesIO(b""))
        return FakeResp(chat_body(good_rows(r)))
    sim, d, new = scenario("重試後成功", flaky, ("--max", "8"))
    check("重試後成功：呼叫 2 次、寫入 8 筆、睡 3 秒", sim.calls == 2 and sum(1 for i in new["items"] if "ai" in i) == 8 and sim.sleeps == [3], (sim.calls, sim.sleeps))

    # g. 預算：單次上限、月上限
    big = {"prompt_tokens": 1000000, "completion_tokens": 1000000, "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 1000000}
    old = enrich.RUN_USD
    enrich.RUN_USD = 0.5
    sim, d, new = scenario("單次預算", lambda n, r: FakeResp(chat_body(good_rows(r), big)), ("--max", "80"))
    enrich.RUN_USD = old
    check("單次預算：第一批用掉 $1.5 後停止（呼叫 1 次）", sim.calls == 1 and new["meta"]["enrich"].get("stopped") == "run_budget", (sim.calls, new["meta"]["enrich"]))

    def seed_month(d):
        (d / "enrich_usage.json").write_text(json.dumps({"version": 1, "months": {enrich.month_key(): {"prompt_tokens": 1, "completion_tokens": 1, "usd": 99.0}}}))
    sim, d, new = scenario("月預算", lambda n, r: (_ for _ in ()).throw(AssertionError("不該連網")), ("--max", "80"), setup=seed_month)
    check("月預算：0 次呼叫並警告", sim.calls == 0 and "已達上限" in sim.err, (sim.calls, sim.err))

    # h. 快取失效：內容改了就重問；消失的 id 清理
    d = fresh(work, snapshot)
    Sim(lambda n, r: FakeResp(chat_body(good_rows(r)))).run(["--data-dir", str(d), "--max", "8"])
    dj = json.loads((d / "data.json").read_text())
    first = next(i for i in dj["items"] if "ai" in i)
    first["title"] += " (改)"
    ghost = dj["items"].pop(next(k for k, i in enumerate(dj["items"]) if "ai" in i and i["id"] != first["id"]))
    for i in dj["items"]:
        i.pop("ai", None)
    (d / "data.json").write_text(dump(dj))
    sim = Sim(lambda n, r: (_ for _ in ()).throw(AssertionError("不連網"))).run(["--data-dir", str(d), "--max", "0"])
    cache = json.loads((d / "enrich.json").read_text())
    after = {i["id"]: i for i in json.loads((d / "data.json").read_text())["items"]}
    check("快取：內容沒變的 ai 附回、改過的不附", "ai" in after[next(k for k, i in after.items() if "ai" in i)] and "ai" not in after[first["id"]],
          sum(1 for i in after.values() if "ai" in i))
    check("快取：消失的 id 先保留（30 天內）", ghost["id"] in cache["items"] and ghost["id"] in cache["gone"])

    # i. 沒有資格文字（description、eligibility 都空）的項目，tw 不得為 yes（後處理強制；region 含 taiwan 例外）
    def yes_all(o):
        o["tw"], o["tw_reason"] = "yes", "模型說可以"
    d = fresh(work, snapshot)
    dj = json.loads((d / "data.json").read_text())
    act = [i for i in dj["items"] if i["status"] == "active"]
    for k, it in enumerate(act[:8]):          # 前 8 筆：一半有資格文字、一半沒有；其中一筆沒文字但 region 含 taiwan
        it["description"], it["eligibility"] = ("", None) if k % 2 == 0 else ("開放全球申請，不限國籍。", "")
        it["region"] = ["global"]
        it["extra"] = {}
        it["title"] = "Sample item %d" % k       # 假回覆會把 title 抄進 title_zh，避免原標題的簡體字害該筆被擋
    act[2]["region"] = ["taiwan"]               # 沒資格文字 + taiwan → 維持 yes
    ids = [i["id"] for i in act[:8]]
    (d / "data.json").write_text(dump(dj))
    Sim(lambda n, r: FakeResp(chat_body(good_rows(r, mutate=yes_all)))).run(
        ["--data-dir", str(d), "--max", "8", "--only-ids", ",".join(ids)])
    got = {i["id"]: i for i in json.loads((d / "data.json").read_text())["items"]}
    # 這批還要看它們有沒有 link-only 來源（只送 title／value，等於沒資格文字）；用 enrich.no_basis 當標準答案
    pick = [got[i] for i in ids]
    empty = [it for it in pick if enrich.no_basis(it)]
    check("沒資格文字：測試資料裡兩種都有", 0 < len(empty) < 8, len(empty))
    check("沒資格文字（非 taiwan）：tw 一律改 unknown、理由「原文未寫資格」",
          all(it["ai"]["tw"] == "unknown" and it["ai"]["tw_reason"] == "原文未寫資格" for it in empty if "taiwan" not in it["region"]))
    check("有資格文字：維持模型判斷 yes", all(it["ai"]["tw"] == "yes" for it in pick if not enrich.no_basis(it)))
    check("沒資格文字但 region 含 taiwan：維持 yes", got[ids[2]]["ai"]["tw"] == "yes" and enrich.no_basis(got[ids[2]]))
    # 舊快取讀進來時也套用：把快取改回 yes 再離線跑一次
    cache = json.loads((d / "enrich.json").read_text())
    for it in empty:
        if "taiwan" not in it["region"]:
            cache["items"][it["id"]]["tw"] = "yes"
            cache["items"][it["id"]]["tw_reason"] = "舊結果"
    (d / "enrich.json").write_text(dump(cache))
    p = run_cli(d, [], env_extra={"AIINTEL_OFFLINE": "1"})
    cache2 = json.loads((d / "enrich.json").read_text())
    got2 = {i["id"]: i for i in json.loads((d / "data.json").read_text())["items"]}
    check("舊快取：讀進來就修正（data.json 與 enrich.json 都是 unknown）",
          all(got2[it["id"]]["ai"]["tw"] == "unknown" and cache2["items"][it["id"]]["tw"] == "unknown"
              for it in empty if "taiwan" not in it["region"]) and "已改成資格未寫明" in p.stdout, p.stdout)

    # k. 回覆夾簡體字：用對照表轉成繁體再驗，轉得過就進快取；第二次不再呼叫 API
    def simp(o):
        o["title_zh"], o["summary_zh"], o["tw_reason"] = "硅基流动", "提供额度与网络服务", "原文未写资格"
    sim, d, new = scenario("簡體轉換", lambda n, r: FakeResp(chat_body(good_rows(r, mutate=simp))), ("--max", "8"))
    got = [i for i in new["items"] if "ai" in i]
    check("簡體轉換：8 筆都收進 ai、呼叫 1 次", len(got) == 8 and sim.calls == 1, (len(got), sim.calls))
    check("簡體轉換：硅基流动 → 矽基流動，其餘也轉繁體",
          all(i["ai"]["title_zh"] == "矽基流動" and i["ai"]["summary_zh"] == "提供額度與網路服務"
              and i["ai"]["tw_reason"] == "原文未寫資格" for i in got), got[0]["ai"] if got else None)
    check("簡體轉換：ai 不含簡體字（validate 的簡體字集）", not any(enrich.has_simplified(i["ai"][k]) for i in got for k in ("title_zh", "summary_zh")))
    check("簡體轉換：快取有 8 筆且沒有 rejected", sum(1 for c in json.loads((d / "enrich.json").read_text())["items"].values()
                                             if "rejected" not in c) == 8)
    ids8 = [i["id"] for i in got]
    dj = json.loads((d / "data.json").read_text())
    for i in dj["items"]:
        i.pop("ai", None)
    (d / "data.json").write_text(dump(dj))
    sim = Sim(lambda n, r: (_ for _ in ()).throw(AssertionError("不該連網"))).run(
        ["--data-dir", str(d), "--max", "8", "--only-ids", ",".join(ids8)])
    again = {i["id"]: i for i in json.loads((d / "data.json").read_text())["items"]}
    check("簡體轉換：第二次 0 次 API 呼叫、ai 從快取附回", sim.calls == 0 and all("ai" in again[i] for i in ids8), sim.calls)

    # l. 轉完仍有簡體字（把對照表換成什麼都不轉）→ 存 rejected（帶 hash 與原因），不附 ai，之後同 hash 不再重問
    real_to_trad = enrich.to_trad
    enrich.to_trad = lambda x: x
    try:
        sim, d, new = scenario("rejected", lambda n, r: FakeResp(chat_body(good_rows(r, mutate=simp))), ("--max", "8"))
    finally:
        enrich.to_trad = real_to_trad
    cache = json.loads((d / "enrich.json").read_text())["items"]
    rej = {k: c for k, c in cache.items() if c.get("rejected")}
    check("rejected：8 筆都存 rejected 標記（含 hash、原因）、呼叫 1 次",
          len(rej) == 8 and sim.calls == 1 and all(c.get("hash") and c["rejected"] == "simplified" for c in rej.values()),
          (len(rej), sim.calls))
    check("rejected：這 8 筆沒有 ai（畫面照原文顯示）", not any("ai" in i for i in new["items"] if i["id"] in rej))
    check("rejected：meta.enrich.pending 不含 rejected 的", new["meta"]["enrich"]["pending"] == ACTIVE(d) - 8, new["meta"]["enrich"])
    sim = Sim(lambda n, r: (_ for _ in ()).throw(AssertionError("不該連網"))).run(
        ["--data-dir", str(d), "--max", "8", "--only-ids", ",".join(rej)])
    check("rejected：同 hash 第二次 0 次 API 呼叫", sim.calls == 0, sim.calls)
    dj = json.loads((d / "data.json").read_text())
    victim = next(i for i in dj["items"] if i["id"] in rej)
    victim["title"] += " (改)"
    (d / "data.json").write_text(dump(dj))
    sim = Sim(lambda n, r: FakeResp(chat_body(good_rows(r, mutate=simp)))).run(
        ["--data-dir", str(d), "--max", "8", "--only-ids", victim["id"]])
    check("rejected：內容改了（hash 不同）才會再問", sim.calls == 1, sim.calls)
    check("rejected：validate 的簡體字斷言不會被擋（data.json 沒有簡體 ai）",
          not any("ai" in i and enrich.has_simplified(i["ai"]["title_zh"]) for i in json.loads((d / "data.json").read_text())["items"]))

    # m. 整體牆鐘預算（假時鐘：每次 API 呼叫過 100 秒）
    clock = [0.0]
    real_mono, old_budget = enrich.time.monotonic, enrich.BUDGET_SEC

    def slow(n, r):
        clock[0] += 100
        return FakeResp(chat_body(good_rows(r)))
    enrich.time.monotonic, enrich.BUDGET_SEC = (lambda: clock[0]), 250
    try:
        sim, d, new = scenario("牆鐘預算", slow, ("--max", "80"))
    finally:
        enrich.time.monotonic, enrich.BUDGET_SEC = real_mono, old_budget
    check("牆鐘預算：預算 250 秒、每次 100 秒 → 只呼叫 3 次後停止", sim.calls == 3, sim.calls)
    check("牆鐘預算：meta.enrich.stopped == time_budget、已完成的 24 筆寫回",
          new["meta"]["enrich"].get("stopped") == "time_budget" and sum(1 for i in new["items"] if "ai" in i) == 24,
          (new["meta"]["enrich"], sum(1 for i in new["items"] if "ai" in i)))
    check("牆鐘預算：快取也有那 24 筆", len(json.loads((d / "enrich.json").read_text())["items"]) == 24)
    check("牆鐘預算：stderr 有說明", "ENRICH_BUDGET_SEC" in sim.err, sim.err)
    check("預設值 420 秒、單次請求 timeout 60 秒", old_budget == 420 and enrich.TIMEOUT == 60, (old_budget, enrich.TIMEOUT))
    check("每次請求的 timeout <= 60", all(t and t <= 60 for t in sim.timeouts), sim.timeouts)
    clock[0] = 0.0
    enrich.time.monotonic, enrich.BUDGET_SEC = (lambda: clock[0]), 30
    try:
        sim, d, new = scenario("剩餘預算限縮 timeout", lambda n, r: (clock.__setitem__(0, clock[0] + 40), FakeResp(chat_body(good_rows(r))))[1], ("--max", "80"))
    finally:
        enrich.time.monotonic, enrich.BUDGET_SEC = real_mono, old_budget
    check("單次請求 timeout 不超過剩餘預算（30 秒）且只呼叫 1 次", sim.timeouts == [30] and sim.calls == 1, (sim.timeouts, sim.calls))

    # o. own-summary 來源：公開資料沒有原文，原文在私有檔（.cache/private_text.json）
    print("步驟 5o：own-summary 私有原文")
    own_src = sorted(enrich.OWN_SUMMARY - {"cn_grants"})[0]
    full_src = "freetokens"

    def mkit(iid, src, ref, **kw):
        it = {"id": iid, "category": "hackathon", "title": "Zindi Challenge", "provider": "Zindi", "value": "$5,000",
              "region": ["global"], "claim_deadline": "2027-01-01", "status": "active", "description": None,
              "eligibility": None, "requires_card": None, "extra": {"kind": "contest"},
              "sources": [{"name": src, "ref": ref}], "refs": [src + ":" + ref]}
        it.update(kw)
        return it

    real_priv_load, saved_priv = enrich.load_private_text, dict(enrich.PRIVATE)
    long_desc = "Predict crop yield from satellite images. " * 12            # 500+ 字
    elig = "Open to individuals and teams worldwide; no country restriction."
    key = "%s:z1" % own_src
    try:
        o = mkit("own:1", own_src, "z1")
        enrich.PRIVATE.clear()
        h_none = enrich.item_hash(o)
        pl_none = enrich.item_payload(o)
        enrich.PRIVATE.update({key: {"description": long_desc, "eligibility": elig}})
        pl = enrich.item_payload(o)
        check("own-summary：payload 從私有檔補上 description／eligibility（description 截 %d 字）" % enrich.DESC_CAP,
              pl.get("eligibility") == elig and pl.get("description") == long_desc[:enrich.DESC_CAP]
              and "description" not in pl_none and "eligibility" not in pl_none)
        check("own-summary：hash 不隨私有原文有無而變（只看公開欄位）", enrich.item_hash(o) == h_none)
        o2 = mkit("own:1", own_src, "z1", title="Zindi Challenge 2")
        check("own-summary：公開欄位（title）變了 hash 才變", enrich.item_hash(o2) != h_none)
        f = mkit("full:1", full_src, "z1")
        check("非 own-summary：不補私有原文（即使 key 撞名）", "description" not in enrich.item_payload(f)
              and "eligibility" not in enrich.item_payload(f))
        msgs = enrich.build_messages([o])[1]["content"]
        check("build_messages 送出私有原文", elig in msgs and "Predict crop yield" in msgs)
        lo = mkit("lo:1", sorted(enrich.LINK_ONLY)[0], "z1")
        enrich.PRIVATE["%s:z1" % sorted(enrich.LINK_ONLY)[0]] = {"description": "SECRET", "eligibility": "SECRET"}
        check("link-only 仍然不送原文", "SECRET" not in json.dumps(enrich.build_messages([lo])))

        # 舊規則 hash（原文在公開資料裡、description 截 200 字）→ 遷移成新 hash，不重問
        def old_hash(it, desc, el):
            pay = {"category": it["category"], "title": it["title"], "provider": it["provider"], "value": it["value"],
                   "region": it["region"], "description": (desc or "")[:500], "eligibility": (el or "")[:300],
                   "claim_deadline": it["claim_deadline"], "kind": it["extra"].get("kind"), "mode": it.get("mode"),
                   "location": it.get("location")}
            pay = {k: v for k, v in pay.items() if v not in (None, "", [])}
            return hashlib.sha1(json.dumps({"v": enrich.PROMPT_VERSION, "p": pay, "card": it.get("requires_card")},
                                           ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        legacy_desc = long_desc[:199].rstrip() + "…"
        oh = old_hash(o, legacy_desc, elig)
        check("舊 hash 與新 hash 不同（遷移有意義）", oh != h_none)
        check("legacy_hash 算得出舊規則的 hash", enrich.legacy_hash(o) == oh)
        ai_old = {"title_zh": "某挑戰", "summary_zh": "預測作物產量", "tw": "yes", "tw_reason": "不限國籍", "needs_company": None,
                  "needs_card": None, "model": "m", "at": "2026-12-01", "hash": oh}
        cache = {"version": 1, "items": {"own:1": dict(ai_old), "own:x": dict(ai_old, hash="unrelated")}, "gone": {}}
        n = enrich.migrate_hashes([o, mkit("own:x", own_src, "zz")], cache)
        check("遷移：舊 hash 相符者改寫成新 hash（1 筆）、對不上的不動", n == 1 and cache["items"]["own:1"]["hash"] == h_none
              and cache["items"]["own:x"]["hash"] == "unrelated", (n, cache["items"]["own:1"]["hash"]))
        enrich.PRIVATE.clear()                                     # 私有檔不見：快取照樣命中
        o_att = json.loads(json.dumps(o))
        ch, cch = enrich.attach([o_att], cache, "2026-12-08")
        check("私有檔不見：既有 ai 仍附著", o_att.get("ai", {}).get("title_zh") == "某挑戰" and ch)
        check("私有檔不見：不把快取裡的 yes 降成 unknown（看不到原文無從判斷）",
              o_att["ai"]["tw"] == "yes" and cache["items"]["own:1"]["tw"] == "yes" and not cch)
        check("沒有私有檔時 legacy_hash＝新 hash（沒有可遷移的東西）", enrich.legacy_hash(o) == h_none)

        # 後處理看送給模型的 payload（含私有原文），不是公開 item
        ai_yes = {"title_zh": "x", "summary_zh": "y", "tw": "yes", "tw_reason": "z"}
        enrich.PRIVATE.update({key: {"eligibility": elig}})
        check("guard：公開 item 沒有資格文字、但 payload（私有原文）有 → yes 保留", not enrich.guard_ai(dict(ai_yes), o)
              and not enrich.no_basis(o))
        a1 = dict(ai_yes)
        enrich.PRIVATE.clear()
        check("guard：私有檔沒有原文、模型也沒看到資格文字 → yes 改 unknown", enrich.guard_ai(a1, o) and a1["tw"] == "unknown")
        a2 = dict(ai_yes)
        check("guard：讀快取（cached=True）時 own-summary 看不到私有原文 → 不動", not enrich.guard_ai(a2, o, cached=True) and a2["tw"] == "yes")
        a3 = dict(ai_yes)
        check("guard：非 own-summary 沒有資格文字 → 讀快取也照樣修正", enrich.guard_ai(a3, f, cached=True) and a3["tw"] == "unknown")

        # 端到端：data.json 公開欄位沒有原文；請求內容有私有原文；第二次（私有檔不見）0 次呼叫
        d = Path(tempfile.mkdtemp(prefix="enrich-own-"))
        try:
            data = {"meta": {}, "items": [mkit("own:1", own_src, "z1"), mkit("own:2", own_src, "z2", title="Other")]}
            (d / "data.json").write_text(dump(data))
            enrich.load_private_text = lambda: {key: {"description": long_desc, "eligibility": elig},
                                                "%s:z2" % own_src: {"description": "Second one text"}}
            seen = []

            def h(n, r):
                seen.append(r.data.decode())
                return FakeResp(chat_body(good_rows(r)))
            real_key = os.environ.get("DEEPSEEK_API_KEY")
            os.environ["DEEPSEEK_API_KEY"], offl = FAKE_KEY, os.environ.pop("AIINTEL_OFFLINE", None)
            try:
                sim = Sim(h).run(["--data-dir", str(d)])
                check("端到端：請求內容含私有原文", sim.calls == 1 and elig in seen[0] and "Second one text" in seen[0], sim.calls)
                after = json.loads((d / "data.json").read_text())
                check("端到端：data.json 的 description／eligibility 仍是空的、ai 已附上",
                      all(not i["description"] and not i["eligibility"] and "ai" in i for i in after["items"]))
                enrich.load_private_text = lambda: {}
                sim = Sim(lambda n, r: (_ for _ in ()).throw(AssertionError("不該連網"))).run(["--data-dir", str(d)])
                check("端到端：私有檔不見、第二次 0 次 API 呼叫", sim.calls == 0 and sim.rc == 0, sim.calls)
                check("端到端：金鑰不外洩", no_leak(d, sim.out, sim.err))
            finally:
                if real_key is None:
                    os.environ.pop("DEEPSEEK_API_KEY", None)
                else:
                    os.environ["DEEPSEEK_API_KEY"] = real_key
                if offl is not None:
                    os.environ["AIINTEL_OFFLINE"] = offl
        finally:
            shutil.rmtree(d, ignore_errors=True)
    finally:
        enrich.load_private_text = real_priv_load
        enrich.PRIVATE.clear()
        enrich.PRIVATE.update(saved_priv)

    # p. 截斷不能切在數字的千分位逗號（「5,000」被切成「5」），也要能辨認舊快取裡被切壞的結果
    print("步驟 5p：截斷與千分位")
    enrich.STATS["truncated"] = 0
    t = "在 Microsoft for Startups 的新創成員用全新帳號可獲 5,000 美元額度，之後還有更多"
    r = enrich._trunc(t, 36)
    check("截斷：不在千分位逗號斷（沒有以 5 結尾）", not r.endswith("5") and "5," not in r.replace("5,000", "") and len(r) <= 36, r)
    check("截斷：沒有其他斷點時硬切加「…」而不是留半個數字", enrich._trunc("獎金共 1,000,000 美元" + "，" * 0 + "加上一長串說明文字說明", 8).endswith("…"))
    r2 = enrich._trunc("可獲 5,000 美元的額度, 另加三個月免費，其他不列", 18)
    check("截斷：半形逗號在數字外仍可斷句", r2 == "可獲 5,000 美元的額度", r2)
    r3 = enrich._trunc("Microsoft Startups 的新創成員用全新帳號可獲 5,000 美元額度之後還有更多真的好多", 36)
    check("截斷：硬切時不留半個數字", r3.endswith("可獲…") and "5" not in r3, r3)
    check("截斷：短文字原樣", enrich._trunc("可獲 5,000 美元", 40) == "可獲 5,000 美元")
    ob = {"id": "x:1", "category": "startup", "title": "$5,000 in Foo credits", "provider": "Foo", "value": "$5,000",
          "region": ["global"], "status": "active", "description": "Get up to $5,000 in credits.", "eligibility": None,
          "requires_card": None, "extra": {}, "sources": [{"name": "sourcey", "ref": "foo/1"}]}
    h = enrich.item_hash(ob)
    bad = {"title_zh": "Foo 額度", "summary_zh": "新創可獲 5", "tw": "unknown", "tw_reason": "未寫", "hash": h}
    good = {"title_zh": "Foo 額度", "summary_zh": "新創可獲 5,000 美元", "tw": "unknown", "tw_reason": "未寫", "hash": h}
    fine = {"title_zh": "Foo 2026", "summary_zh": "新創可獲額度 5", "tw": "unknown", "tw_reason": "未寫", "hash": h}
    check("trunc_damaged：以 5 結尾、原文為 5,000 → 判定切壞", enrich.trunc_damaged(bad, ob))
    check("trunc_damaged：完整的 5,000 不誤判", not enrich.trunc_damaged(good, ob))
    ob2 = dict(ob, title="Foo 2026 credits", value="$5", description="Get 5 credits.")
    check("trunc_damaged：原文沒有千分位就不誤判", not enrich.trunc_damaged(fine, ob2))
    for label, ai in (("切壞", bad), ("完整", good)):
        o1 = json.loads(json.dumps(ob))
        cache = {"version": 1, "items": {"x:1": dict(ai)}, "gone": {}}
        ch, cch = enrich.attach([o1], cache, "2026-12-10")
        if label == "切壞":
            check("attach：切壞的快取不附 ai、從快取移除、變成待處理", "ai" not in o1 and "x:1" not in cache["items"] and cch)
        else:
            check("attach：完整的快取照常附上", o1.get("ai", {}).get("summary_zh") == "新創可獲 5,000 美元" and "x:1" in cache["items"])
    o3 = json.loads(json.dumps(ob))
    o3["ai"] = dict(bad)                              # data.json 上殘留的切壞 ai 也不回補進快取
    cache = {"version": 1, "items": {}, "gone": {}}
    enrich.attach([o3], cache, "2026-12-10")
    check("attach：data.json 殘留的切壞 ai 不回補、不保留", "ai" not in o3 and not cache["items"])

    # p2. 硬切點在數字內（5,|000、1|.5、5,|…）不留「5,…」「1.…」；舊／新切壞的結果可辨認；同一筆最多重問 1 次
    def num_cut(text, r):
        """r 是 _trunc(text) 的結果：切點落在數字內，或結果以「數字,」「數字.」結尾。"""
        if not r.endswith("…"):
            return False
        body = r[:-1]
        if re.search(r"\d[,.]$", body):
            return True
        nxt = text[len(body):len(body) + 2]
        return bool(body and body[-1].isdigit() and (nxt[:1].isdigit() or (nxt[:1] in ",." and nxt[1:2].isdigit())))
    for label, text in (("千分位逗號", "Foo 新創方案提供高達約 5,000 美元的額度與其他權益說明文字文字"),
                        ("小數點", "新創方案優惠折扣高達 1.5 倍的額度與其他權益說明文字文字文字"),
                        ("數字中間", "新創方案優惠折扣高達 15000 美元的額度與其他權益說明文字文字文字")):
        bad_cuts = [k for k in range(4, len(text)) if num_cut(text, enrich._trunc(text, k))]
        check("截斷：%s附近任何長度都不留數字殘片" % label, not bad_cuts, [(k, enrich._trunc(text, k)) for k in bad_cuts])
    check("截斷：5,… 退到數字之前", enrich._trunc("可獲得 5,000 美元的額度加上更多更多其他權益說明", 7) == "可獲得…", enrich._trunc("可獲得 5,000 美元的額度加上更多更多其他權益說明", 7))
    check("截斷：1.… 退到數字之前", enrich._trunc("可獲得 1.5 倍的額度加上更多更多其他權益說明", 7) == "可獲得…", enrich._trunc("可獲得 1.5 倍的額度加上更多更多其他權益說明", 7))
    ob3 = {"id": "x:3", "category": "startup", "title": "Foo credits", "provider": "Foo", "value": "1.5x credits and $5,000",
           "region": ["global"], "status": "active", "description": "Get up to $5,000.", "eligibility": None,
           "requires_card": None, "extra": {}, "sources": [{"name": "sourcey", "ref": "foo/3"}]}
    h3 = enrich.item_hash(ob3)
    mk = lambda txt: {"title_zh": "Foo 額度", "summary_zh": txt, "tw": "unknown", "tw_reason": "未寫", "hash": h3}  # noqa: E731
    check("trunc_damaged：以「5,…」結尾、原文 5,000 → 判定切壞", enrich.trunc_damaged(mk("新創可獲 5,…"), ob3))
    check("trunc_damaged：以「1.…」結尾、原文 1.5 → 判定切壞", enrich.trunc_damaged(mk("可享 1.…"), ob3))
    check("trunc_damaged：以「5,」結尾（無省略號）也判定", enrich.trunc_damaged(mk("新創可獲 5,"), ob3))
    check("trunc_damaged：正常結尾不誤判", not enrich.trunc_damaged(mk("新創可獲 5,000 美元…"), ob3))
    o4 = json.loads(json.dumps(ob3))
    cache = {"version": 1, "items": {"x:3": mk("新創可獲 5,…")}, "gone": {}}
    enrich.STATS["trunc_damaged"] = enrich.STATS["trunc_kept"] = 0
    enrich.attach([o4], cache, "2026-12-10")
    check("重問上限：第一次判壞 → 丟快取、記 trunc_retry（hash、日期、次數 1）",
          "x:3" not in cache["items"] and "ai" not in o4 and cache.get("trunc_retry", {}).get("x:3") == {"hash": h3, "at": "2026-12-10", "n": 1}, cache)
    cache["items"]["x:3"] = mk("新創可獲 5,…")                 # 重問後模型的輸出又被切壞
    o5 = json.loads(json.dumps(ob3))
    enrich.attach([o5], cache, "2026-12-11")
    check("重問上限：重問過一次後仍符合 → 保留結果、不再丟、trunc_retry 次數不變",
          "x:3" in cache["items"] and o5.get("ai", {}).get("summary_zh") == "新創可獲 5,…" and cache["trunc_retry"]["x:3"]["n"] == 1
          and enrich.STATS["trunc_kept"] == 1, (cache, enrich.STATS))
    o6 = json.loads(json.dumps(ob3, ensure_ascii=False))
    o6["title"] = "Foo credits v2"                          # 內容變了（hash 不同）：舊標記不算，重新判
    cache2 = {"version": 1, "items": {"x:3": dict(mk("新創可獲 5,…"), hash=enrich.item_hash(o6))}, "gone": {},
              "trunc_retry": {"x:3": {"hash": h3, "at": "2026-12-10", "n": 1}}}
    enrich.attach([o6], cache2, "2026-12-12")
    check("重問上限：內容變了（hash 不同）標記失效、可再判一次", "x:3" not in cache2["items"] and cache2["trunc_retry"]["x:3"]["hash"] == enrich.item_hash(o6))
    cache3 = {"version": 1, "items": {}, "gone": {}, "trunc_retry": {"x:3": {"hash": h3, "at": "2026-12-10", "n": 1}, "x:9": {"hash": "z", "at": "2026-12-10", "n": 1}}}
    enrich.prune_cache(cache3, {"x:3"}, "2026-12-12")
    check("prune_cache：不在 data.json 的 id 清掉 trunc_retry 標記", list(cache3["trunc_retry"]) == ["x:3"], cache3)

    # j. 執行鎖：活著的 pid 持鎖 → 略過；死鎖自動清掉；結束後鎖檔消失
    d = fresh(work, snapshot)
    lock = d / ".enrich.lock"
    holder = subprocess.Popen(["sleep", "30"])
    try:
        lock.write_text(str(holder.pid))
        raw = (d / "data.json").read_bytes()
        p = run_cli(d, [], env_extra={"AIINTEL_OFFLINE": "1"})
        check("執行鎖：被活著的 pid 持有 → exit 0、印訊息、檔案不動",
              p.returncode == 0 and "另一個 enrich" in p.stdout and (d / "data.json").read_bytes() == raw, p.stdout)
        check("執行鎖：別人的鎖不被刪", lock.exists() and lock.read_text() == str(holder.pid))
    finally:
        holder.kill()
        holder.wait()
    p = run_cli(d, [], env_extra={"AIINTEL_OFFLINE": "1"})
    check("執行鎖：死 pid 的殘留鎖自動清掉並照常執行", p.returncode == 0 and "另一個 enrich" not in p.stdout and "加值：" in p.stdout, p.stdout)
    check("執行鎖：結束後鎖檔已刪", not lock.exists())

    if tmp and not a.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    elif not a.keep:
        shutil.rmtree(work, ignore_errors=True)

    ok = sum(1 for _, v in results if v)
    print("\n%d/%d 項通過" % (ok, len(results)))
    for n, v in results:
        if not v:
            print("  失敗：" + n)
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
