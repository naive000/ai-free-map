#!/usr/bin/env python3
"""連結檢查：每天抽查 active 項目的官方連結還點不點得開，壞的標記起來（畫面據此下架）。

獨立於 fetch.py：讀 <data-dir>/data.json，只多寫每筆 active item 的 `link` 與 meta.linkcheck，其他內容不動。
結果存在 <data-dir>/linkcheck.json（每個 url 一筆，輪替檢查）。

用法：
  python3 linkcheck.py [--data-dir data] [--max 400] [--dry-run] [--only-ids a,b,c]

判定（寧可放過，不可誤殺）：
  ok       最終 2xx／3xx
  broken   最終 404、410，或 DNS 查無此主機（NXDOMAIN）
  unknown  其他一切（401／403／405／429／5xx、逾時、連線重設、TLS 錯誤…多半是對方擋程式）
  fails    連續 broken 的檢查次數（同一天不重複加；ok 或 unknown 都歸零：中間夾了一次被擋或逾時，就不算連續）
  dead     fails >= 2（連續兩次檢查都是 broken；寧可放過，不可誤殺）

環境變數：
  AIINTEL_OFFLINE=1   不連網，只把狀態檔的結果附上去
  AIINTEL_TODAY       假裝今天（fetch.common.today）
  LINKCHECK_BUDGET    整體執行秒數上限（預設 300）
條款限制來源（ATTRIBUTION 標 tos_restricted）一律不檢查（禮貌規則見 fetch/restricted.py：我們對這類站只用誠實 UA、
>= 3 秒間隔、先看 robots，而這支用瀏覽器 UA、1 秒間隔、不看 robots，所以不碰）：
  - 項目的所有來源都是 tos_restricted（和 featured.tos_restricted_item 同一個判斷），或
  - 網址主機屬於這些來源的站（fetch.restricted.TOS_HOSTS：competehub.dev、yangmao.ai 及子網域）
  這些網址不排進檢查，item.link.state 一律 unchecked；啟動時把狀態檔裡這些網址的既有紀錄清掉（離線也清）。
整支腳本一定 exit 0，除非 data.json 讀不到。
"""
import argparse
import collections
import datetime as dt
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from fetch.common import BROWSER_UA, now_iso, run_lock, today
from fetch.restricted import is_tos_host, restricted_sources, tos_restricted_item

ROOT = Path(__file__).resolve().parent
TIMEOUT = 12
WORKERS = 8
HOST_GAP = 1.0            # 同主機兩次請求的最小間隔（秒）
MAX_REDIRECTS = 5
BUDGET = float(os.environ.get("LINKCHECK_BUDGET") or 300)   # GitHub Actions 的 job 有時限，與 enrich 的預算合計要留餘裕
GONE_KEEP_DAYS = 30
DEAD_FAILS = 2
HEADERS = {"User-Agent": BROWSER_UA, "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
           "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


# ---------- 小工具 ----------
def atomic_write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n")
    os.replace(tmp, path)


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def is_http(u):
    return isinstance(u, str) and u.lower().startswith(("http://", "https://"))


def host_of(u):
    return urllib.parse.urlsplit(u).netloc.lower()


def safe_url(u):
    """網址含空白或非 ASCII 字元時轉成可送出的形式（已編碼的 %xx 不動）。"""
    p = urllib.parse.urlsplit(u.strip())
    try:
        host = p.hostname.encode("idna").decode("ascii") if p.hostname else ""
    except UnicodeError:
        host = p.hostname or ""
    netloc = host + (":%d" % p.port if p.port else "")
    if p.username:
        netloc = p.username + (":" + p.password if p.password else "") + "@" + netloc
    q = lambda s, extra="": urllib.parse.quote(s, safe="%/:@!$&'()*+,;=-._~" + extra)
    return urllib.parse.urlunsplit((p.scheme, netloc, q(p.path), q(p.query, "?"), q(p.fragment)))


# ---------- 請求 ----------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None            # 轉址自己跟，才能逐跳限速


_OPENER = urllib.request.build_opener(_NoRedirect)
_host_locks, _last_req = {}, {}
_guard = threading.Lock()


def _host_lock(host):
    with _guard:
        return _host_locks.setdefault(host, threading.Lock())


def _one_request(method, url):
    """送一次請求（同主機一次只有一個、且與上一次請求間隔 >= HOST_GAP）。回傳 (code, location)。"""
    host = host_of(url)
    with _host_lock(host):
        wait = _last_req.get(host, 0) + HOST_GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            req = urllib.request.Request(url, method=method, headers=HEADERS)
            try:
                with _OPENER.open(req, timeout=TIMEOUT) as r:
                    if method == "GET":
                        r.read(2048)
                    return r.status, None
            except urllib.error.HTTPError as e:
                loc = e.headers.get("Location") if e.headers else None
                e.close()
                return e.code, loc
        finally:
            _last_req[host] = time.monotonic()


def fetch_final(method, url):
    """跟隨轉址（最多 5 次）。回傳最終狀態碼；轉址太多或沒有 Location 的 3xx 以 3xx／None 處理。"""
    cur = url
    for _ in range(MAX_REDIRECTS + 1):
        code, loc = _one_request(method, cur)
        if 300 <= code < 400 and loc:
            cur = safe_url(urllib.parse.urljoin(cur, loc))
            if not is_http(cur):
                return None
            continue
        return code
    return None                # 轉址超過上限


def _is_nxdomain(e):
    r = getattr(e, "reason", e)
    return isinstance(r, socket.gaierror) and r.errno == socket.EAI_NONAME


def probe(url):
    """回傳 (code 或 None, state)。任何例外都歸 unknown（NXDOMAIN 除外）。"""
    try:
        u = safe_url(url)
        try:
            code = fetch_final("HEAD", u)
            need_get = code is None or code >= 400
        except Exception as e:  # noqa: BLE001
            if _is_nxdomain(e):
                return None, "broken"
            if isinstance(e, (TimeoutError, socket.timeout)) or isinstance(getattr(e, "reason", None), (TimeoutError, socket.timeout)):
                return None, "unknown"      # 逾時不再多等一輪 GET
            code, need_get = None, True
        if need_get:
            try:
                code = fetch_final("GET", u)
            except Exception as e:  # noqa: BLE001
                if _is_nxdomain(e):
                    return None, "broken"
                return None, "unknown"
        return code, classify(code)
    except Exception:  # noqa: BLE001
        return None, "unknown"


def classify(code):
    if code is None:
        return "unknown"
    if 200 <= code < 400:
        return "ok"
    if code in (404, 410):
        return "broken"
    return "unknown"


# ---------- 排程 ----------
def run_checks(urls, deadline, results=None):
    """urls 依優先序。同主機排同一條佇列、同時只有一個請求；到 deadline 就不再開新的。回傳 {url: (code, state)}。
    results 由呼叫端建立並傳入（dict）：每個 url 檢查完就寫進去，所以中途丟例外時呼叫端手上的 results 仍是已完成的部分。"""
    queues = collections.OrderedDict()
    for u in urls:
        queues.setdefault(host_of(u), collections.deque()).append(u)
    busy, ready_at = set(), {}
    results = {} if results is None else results
    cond = threading.Condition()

    def take():
        with cond:
            while True:
                now = time.monotonic()
                if now >= deadline:
                    return None
                soonest, left = None, False
                for h, q in queues.items():
                    if not q:
                        continue
                    left = True
                    if h in busy:
                        continue
                    t = ready_at.get(h, 0)
                    if t <= now:
                        busy.add(h)
                        return h, q.popleft()
                    soonest = t if soonest is None else min(soonest, t)
                if not left:
                    return None
                wait = (soonest - now) if soonest is not None else 0.5
                cond.wait(min(max(wait, 0.05), 1.0))

    def worker():
        while True:
            got = take()
            if got is None:
                return
            h, u = got
            try:
                res = probe(u)
            except Exception:  # noqa: BLE001
                res = (None, "unknown")
            with cond:
                results[u] = res
                busy.discard(h)
                ready_at[h] = time.monotonic() + HOST_GAP
                cond.notify_all()

    ths = [threading.Thread(target=worker, daemon=True) for _ in range(min(WORKERS, max(1, len(urls))))]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    return results


# ---------- 狀態與附加 ----------
def pick_urls(active_urls, urls_state, today_s, limit, force=False):
    """優先序：從沒檢查過 → 上次 broken／unknown → checked_at 最舊。當天已檢查過的略過（force 除外）。"""
    never, bad, rest = [], [], []
    for u in active_urls:
        rec = urls_state.get(u)
        if not rec:
            never.append(u)
            continue
        if rec.get("checked_at") == today_s and not force:
            continue
        (bad if rec.get("state") in ("broken", "unknown") else rest).append(u)
    bad.sort(key=lambda u: urls_state[u].get("checked_at") or "")
    rest.sort(key=lambda u: urls_state[u].get("checked_at") or "")
    return (never + bad + rest)[:max(limit, 0)]


def apply_result(rec, code, state, today_s):
    """更新單一 url 的紀錄。fails＝連續 broken 的檢查次數：broken 才加（同一天不重複）、ok 與 unknown 都歸零。"""
    rec = dict(rec or {})
    fails = int(rec.get("fails") or 0)
    first_fail = rec.get("first_fail")
    last_fail = rec.get("last_fail")
    if state == "broken":
        if last_fail != today_s:
            fails += 1
            last_fail = today_s
        first_fail = first_fail or today_s
    else:                          # ok、unknown：連續中斷，歸零
        fails, first_fail, last_fail = 0, None, None
    rec.update({"code": code, "state": state, "checked_at": today_s, "fails": fails,
                "first_fail": first_fail, "last_fail": last_fail})
    return rec


def restricted_urls(items, tos):
    """不檢查的網址集合：網址主機是條款限制來源的站，或「用這個網址的項目全都只有 tos_restricted 來源」。
    tos：tos_restricted 來源名稱集合（featured 的 restricted_sources(data)）。"""
    by_url = collections.defaultdict(list)
    for it in items:
        if is_http(it.get("url")):
            by_url[it["url"]].append(it)
    return {u for u, its in by_url.items() if is_tos_host(u) or all(tos_restricted_item(i, tos) for i in its)}


def purge_restricted(state, skip_urls):
    """清掉狀態檔裡不該有的紀錄：條款限制來源主機的網址，與目前不檢查的網址。回傳清掉幾筆。"""
    n = 0
    for key in ("urls", "gone"):
        for u in [u for u in state.get(key, {}) if is_tos_host(u) or u in skip_urls]:
            del state[key][u]
            n += 1
    return n


def attach(items, urls_state, skip_urls=()):
    """替 active item 附 link；非 active 移除舊 link；skip_urls（不檢查的網址）一律 unchecked。回傳 dead 的 item 清單。"""
    dead = []
    for it in items:
        if it.get("status") != "active":
            it.pop("link", None)
            continue
        rec = urls_state.get(it.get("url")) if is_http(it.get("url")) and it["url"] not in skip_urls else None
        if rec:
            d = int(rec.get("fails") or 0) >= DEAD_FAILS
            it["link"] = {"state": rec.get("state") or "unknown", "checked_at": rec.get("checked_at"), "dead": d}
            if d:
                dead.append(it)
        else:
            it["link"] = {"state": "unchecked", "checked_at": None, "dead": False}
    return dead


def prune_state(state, all_urls, today_s):
    gone = state.setdefault("gone", {})
    t0 = dt.date.fromisoformat(today_s)
    for u in list(state["urls"]):
        if u in all_urls:
            gone.pop(u, None)
            continue
        since = gone.setdefault(u, today_s)
        try:
            if (t0 - dt.date.fromisoformat(since)).days > GONE_KEEP_DAYS:
                del state["urls"][u]
                del gone[u]
        except ValueError:
            gone[u] = today_s
    for u in list(gone):
        if u not in state["urls"]:
            del gone[u]


def main(argv=None):
    ap = argparse.ArgumentParser(description="連結檢查：標記打不開的官方連結")
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--max", type=int, default=400, help="單次最多檢查幾個 url（預設 400）")
    ap.add_argument("--dry-run", action="store_true", help="只印會檢查幾個與主機分布，不連網、不寫檔")
    ap.add_argument("--only-ids", default="", help="只檢查這些 item id 的 url（逗號分隔；忽略當天已檢查）")
    args = ap.parse_args(argv)

    ddir = Path(args.data_dir)
    if args.dry_run:                     # dry-run 不寫檔，不必搶鎖
        return _main(args)
    with run_lock(ddir / ".linkcheck.lock") as got:
        if not got:
            print("連結檢查：另一個 linkcheck 行程正在執行（%s），這次略過" % (ddir / ".linkcheck.lock"))
            return 0
        return _main(args)


def _main(args):
    ddir = Path(args.data_dir)
    data_path, state_path = ddir / "data.json", ddir / "linkcheck.json"
    try:
        data = json.loads(data_path.read_text())
        items = data["items"]
    except Exception as e:  # noqa: BLE001
        print("讀不到 %s：%s" % (data_path, e), file=sys.stderr)
        return 1
    today_s = today()

    state = load_json(state_path, {})
    if not isinstance(state.get("urls"), dict) or state.get("version") != 1:
        state = {"version": 1, "urls": {}}
    state.setdefault("gone", {})

    tos = restricted_sources(data)
    skip = restricted_urls(items, tos)
    purged = purge_restricted(state, skip)
    if purged and not args.dry_run:
        print("連結檢查：清掉條款限制來源的 %d 筆舊檢查紀錄" % purged)

    only = {x for x in args.only_ids.split(",") if x}
    seen, active_urls = set(), []
    for it in items:
        if it.get("status") == "active" and is_http(it.get("url")) and (not only or it.get("id") in only):
            if it["url"] not in seen and it["url"] not in skip:
                seen.add(it["url"])
                active_urls.append(it["url"])
    queue = pick_urls(active_urls, state["urls"], today_s, args.max, force=bool(only))

    if args.dry_run:
        hosts = collections.Counter(host_of(u) for u in queue)
        print("[dry-run] 會檢查 %d 個 url（active url 共 %d 個；從沒檢查過 %d 個）" % (
            len(queue), len(active_urls), sum(1 for u in active_urls if u not in state["urls"])))
        print("[dry-run] 主機分布前 10：")
        for h, n in hosts.most_common(10):
            print("  %4d  %s" % (n, h))
        est = max((n for n in hosts.values()), default=0) * HOST_GAP
        print("[dry-run] 同主機限速下，最忙的主機至少要 %.0f 秒（上限 %.0f 秒）" % (est, BUDGET))
        return 0

    run = collections.Counter()
    offline = os.environ.get("AIINTEL_OFFLINE") == "1"
    if offline:
        print("連結檢查：AIINTEL_OFFLINE=1，只附上狀態檔結果（不連網）")
    elif queue:
        t0 = time.monotonic()
        results = {}                     # 由這裡建立並傳進去：run_checks 中途出錯時，已完成的部分還在這個 dict 裡
        try:
            run_checks(queue, t0 + BUDGET, results)
        except Exception as e:  # noqa: BLE001
            print("警告：檢查過程出錯（%s: %s），已完成的部分照存" % (type(e).__name__, e), file=sys.stderr)
        results = dict(results)          # 例外時背景執行緒可能還在寫：先拷貝一份再處理
        for u, (code, st) in results.items():
            state["urls"][u] = apply_result(state["urls"].get(u), code, st, today_s)
            run[st] += 1
        skipped = len(queue) - len(results)
        if skipped:
            print("提醒：時間到或中斷，%d 個 url 留到下次" % skipped)

    # 檢查期間 data.json 可能被別的流程改過：重讀再附加
    try:
        data = json.loads(data_path.read_text())
        items = data["items"]
    except Exception:  # noqa: BLE001
        pass
    tos = restricted_sources(data)
    skip = restricted_urls(items, tos)
    purged += purge_restricted(state, skip)
    prune_state(state, {it.get("url") for it in items}, today_s)
    dead = attach(items, state["urls"], skip)

    act = {it["url"] for it in items if it.get("status") == "active" and is_http(it.get("url"))}
    snap = collections.Counter(state["urls"][u].get("state") for u in act if u in state["urls"])
    data.setdefault("meta", {})["linkcheck"] = {
        "checked": sum(run.values()), "ok": snap["ok"], "broken": snap["broken"], "unknown": snap["unknown"],
        "dead": len(dead), "unchecked": sum(1 for u in act if u not in state["urls"]), "at": now_iso()}
    if not offline or purged:               # 離線不寫檢查結果，但清掉條款限制來源的舊紀錄要存
        atomic_write(state_path, state)
    atomic_write(data_path, data)

    print("連結檢查：這次 %d 個｜正常 %d、壞 %d、被擋或逾時 %d｜已判定失效 %d 筆" % (
        sum(run.values()), run["ok"], run["broken"], run["unknown"], len(dead)))
    for it in dead[:20]:
        print("  失效 %s  %s" % (it.get("id"), it.get("url")))
    if len(dead) > 20:
        print("  …另有 %d 筆" % (len(dead) - 20))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print("連結檢查：非預期錯誤 %s: %s（不影響每日流程）" % (type(e).__name__, e), file=sys.stderr)
        sys.exit(0)
