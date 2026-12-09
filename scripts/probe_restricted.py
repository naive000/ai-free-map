#!/usr/bin/env python3
"""服務條款禁止自動抓取的 5 個來源（使用者 2026-12-09 知情後決定試接）的實跑驗證與缺口探測。

用法：python3 scripts/probe_restricted.py [--only 104,cake,linkedin,competehub,yangmao]
      AIINTEL_OFFLINE=1 python3 scripts/probe_restricted.py     # 只讀 .cache，不連網，可重現

每個站一段（連網時每站每次最多 3 個請求、間隔 >= 3 秒、一般匿名請求＋專案的誠實 User-Agent，不登入、不帶 cookie）：
  104       robots.txt＋搜尋 API 各 1 個請求：預期 403（被擋 → 缺口，沒有轉接器）。
  cake      robots.txt＋/jobs/AI 各 1 個請求：預期 403 Cloudflare 挑戰（缺口，沒有轉接器）。
  linkedin  只讀 robots.txt（1 個請求）：對 * 是 Disallow: /（缺口；不再打任何職缺網址）。
  competehub／yangmao  跑轉接器本身；斷言：請求數 <= 3、連網時間隔 >= 3 秒、<= 30 筆、ref 不重複、
            description／eligibility／value 都是 None、沒有電話／email、url 是 http(s)、claim_deadline 不早於今天。
也附 robots.txt 解析器（fetch/restricted.py）的單元斷言（不連網）。
被擋的站如果哪天回 200 且不是挑戰頁，會印「狀態變了」提醒人工重看條款與 robots，不會自己去接。
被擋站的回應（狀態碼、前 300 字、robots 全文）存在 .cache/probe_restricted.json，離線時從這裡重放。
不寫 data/；任何斷言失敗以非 0 結束。"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fetch import restricted  # noqa: E402
from fetch.common import CACHE, OFFLINE, UA, cache_write, has_contact, now_iso, today  # noqa: E402
from fetch.sources import competehub, yangmao  # noqa: E402

PROBE_CACHE = CACHE / "probe_restricted.json"
FAILS = []


def check(name, ok, detail=""):
    print(("  ✓ " if ok else "  ✗ ") + name + ((" ：" + str(detail)) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def _load():
    try:
        return json.loads(PROBE_CACHE.read_text())
    except (OSError, ValueError):
        return {}


class Probe:
    """被擋站的探測：每站最多 3 個請求、間隔 >= 3 秒；回傳 (狀態碼, 前 300 字或 robots 全文, 是否 Cloudflare 挑戰)。"""

    def __init__(self, keep_body=False):
        self.n, self.last, self.keep_body = 0, None, keep_body

    def get(self, url):
        cache = _load()
        if OFFLINE:
            if url not in cache:
                raise RuntimeError(f"離線模式但沒有探測快取：{url}（先連網跑一次）")
            r = cache[url]
            return r["status"], r["body"], r["challenge"]
        assert self.n < restricted.MAX_REQUESTS, "超過每站 3 個請求"
        if self.last is not None:
            time.sleep(max(0.0, restricted.MIN_GAP - (time.monotonic() - self.last)))
        self.n += 1
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                status, body, hdr = r.status, r.read().decode("utf-8", "replace"), r.headers
        except urllib.error.HTTPError as e:
            status, body, hdr = e.code, e.read().decode("utf-8", "replace"), e.headers
        finally:
            self.last = time.monotonic()
        challenge = (hdr.get("cf-mitigated") or "") == "challenge" or restricted.looks_blocked(body)
        keep = body if self.keep_body else body[:300]
        cache[url] = {"status": status, "body": keep, "challenge": bool(challenge), "at": now_iso()}
        CACHE.mkdir(exist_ok=True)
        cache_write(PROBE_CACHE, json.dumps(cache, ensure_ascii=False).encode("utf-8"))
        return status, keep, bool(challenge)


def section_robots_unit():
    print("[robots 解析器單元斷言（不連網）]")
    cf = ("User-agent: *\nContent-Signal: search=yes\nAllow: /\n\nUser-agent: ClaudeBot\nDisallow: /\n\n"
          "User-Agent: *\nAllow: /\nDisallow: /api/\nDisallow: /admin/\n")
    check("CompeteHub 形式：* 組合併，/zh/competitions 可、/api/x 不可", restricted.robots_allows(cf, "/zh/competitions?page=2")
          and not restricted.robots_allows(cf, "/api/x"))
    check("點名的 ClaudeBot 不影響我們（我們的 agent 是 ai-intel-dashboard）", restricted.robots_allows(cf, "/zh/competitions"))
    check("若 User-agent 點名我們就只看那一組", not restricted.robots_allows(cf + "\nUser-agent: ai-intel-dashboard\nDisallow: /\n", "/zh/competitions"))
    ym = "User-agent: *\nAllow: /\nDisallow: /api/auth/\nDisallow: /account/\nDisallow: /*?ref=\nDisallow: /*?utm_\n"
    check("yangmao 形式：feed 可、帶 ?ref= 不可、/account/ 不可", restricted.robots_allows(ym, "/zh/deals/feed.json")
          and not restricted.robots_allows(ym, "/zh/deals/?ref=x") and not restricted.robots_allows(ym, "/account/me"))
    li = "User-agent: Googlebot\nAllow: /\n\nUser-agent: *\nDisallow: /\n"
    check("LinkedIn 形式：* Disallow: / → 職缺頁不可", not restricted.robots_allows(li, "/jobs/search?keywords=ai"))
    check("最長規則勝出、同長 Allow 勝出", restricted.robots_allows("User-agent: *\nDisallow: /a\nAllow: /a/b\n", "/a/b/c")
          and not restricted.robots_allows("User-agent: *\nDisallow: /a\nAllow: /a/b\n", "/a/c")
          and restricted.robots_allows("User-agent: *\nDisallow: /a\nAllow: /a\n", "/a"))
    check("空 Disallow 不限制", restricted.robots_allows("User-agent: *\nDisallow:\n", "/x"))
    check("$ 結尾", not restricted.robots_allows("User-agent: *\nDisallow: /*.pdf$\n", "/a/b.pdf")
          and restricted.robots_allows("User-agent: *\nDisallow: /*.pdf$\n", "/a/b.pdf?x=1"))
    check("挑戰頁判斷：短 HTML 含 Just a moment 算被擋、長 HTML 頁面不算",
          restricted.looks_blocked("<html><title>Just a moment...</title></html>")
          and not restricted.looks_blocked("<html><title>請登入</title>" + "x" * 40000 + "</html>"))


# ---------------------------------------------------------------------------------------------
# 以下單元斷言全部用假的 http_get／Site／快照，不連網、不碰 data/、不碰 .cache（除了本機 127.0.0.1 的轉址測試）
# ---------------------------------------------------------------------------------------------
import contextlib  # noqa: E402
import datetime as dt  # noqa: E402
import http.server  # noqa: E402
import threading  # noqa: E402

from fetch import common  # noqa: E402


@contextlib.contextmanager
def fake_http(pages):
    """restricted.http_get 換成假的：pages {url: 文字 | Exception}；記下每次呼叫的 (url, kw)，睡覺改成只記錄。"""
    calls, sleeps = [], []
    real_get, real_sleep = restricted.http_get, time.sleep

    def get(url, **kw):
        calls.append((url, kw))
        r = pages.get(url)
        if r is None:
            raise RuntimeError(f"GET {url} 失敗：HTTP Error 404: Not Found")
        if isinstance(r, Exception):
            raise r
        return r

    restricted.http_get, time.sleep = get, lambda x: sleeps.append(x)
    try:
        yield calls, sleeps
    finally:
        restricted.http_get, time.sleep = real_get, real_sleep


def robots_site(robots_text, **kw):
    """用假 http_get 建一個 Site 並跑 check_robots，回傳 (site, error 或 None)。"""
    site = restricted.Site("https://www.example.test", min_gap=kw.pop("min_gap", 3.0), **kw)
    with fake_http({"https://www.example.test/robots.txt": robots_text}):
        try:
            site.check_robots("/zh/list")
        except restricted.Blocked as e:
            return site, e
    return site, None


def section_robots_hardening():
    print("[robots／擋頁／轉址 加固（假 http_get，不連網）]")
    ua = common.UA
    check("UA 聯絡網址是公開 repo", "+https://github.com/naive000/ai-free-map" in ua and ua.startswith("ai-intel-dashboard/"), ua)
    # (a) BOM
    bom = "\ufeffUser-agent: *\nDisallow: /zh/list\n"
    check("BOM 開頭的 robots.txt 第一行仍生效", not restricted.robots_allows(bom, "/zh/list"))
    site, err = robots_site(bom)
    check("check_robots 讀到帶 BOM 的 Disallow → Blocked", isinstance(err, restricted.Blocked), err)
    # (b) User-agent 比對
    deny = lambda tok: not restricted.robots_allows(f"User-agent: {tok}\nDisallow: /\n", "/x")  # noqa: E731
    check("記號相等（含大小寫、空白）：AI-Intel-Dashboard", deny("AI-Intel-Dashboard") and deny("  ai-intel-dashboard  "))
    check("記號帶 /版本：ai-intel-dashboard/2.0 取到 / 為止", deny("ai-intel-dashboard/2.0"))
    check("記號是產品記號的前綴（>= 3）：ai-intel、ai-", deny("ai-intel") and deny("ai-"))
    check("前綴太短（ai）不算", not deny("ai"))
    check("記號比產品記號長（ai-intel-dashboard-pro）不算、別人的 bot 不算", not deny("ai-intel-dashboard-pro") and not deny("GPTBot"))
    check("空字串記號（User-agent: ／User-agent: /）不算", not deny("") and not deny("/"))
    check("* 本身不算點名，但 * 組仍適用", not restricted.robots_allows("User-agent: *\nDisallow: /\n", "/x"))
    # (c) Crawl-delay
    check("robots_crawl_delay：* 組 10 秒", restricted.robots_crawl_delay("User-agent: *\nCrawl-delay: 10\nAllow: /\n") == 10)
    check("robots_crawl_delay：點名我們的組優先、別的 bot 的不算",
          restricted.robots_crawl_delay("User-agent: bingbot\nCrawl-delay: 99\n\nUser-agent: ai-intel-dashboard\nCrawl-delay: 7\n") == 7
          and restricted.robots_crawl_delay("User-agent: bingbot\nCrawl-delay: 99\n\nUser-agent: *\nDisallow:\n") == 0)
    check("Crawl-delay 寫壞了（abc）忽略", restricted.robots_crawl_delay("User-agent: *\nCrawl-delay: abc\n") == 0)
    s10, e10 = robots_site("User-agent: *\nCrawl-delay: 10\n")
    check("Crawl-delay 10 → 請求間隔 max(3,10)=10", e10 is None and s10.min_gap == 10, (e10, s10.min_gap))
    s1, e1 = robots_site("User-agent: *\nCrawl-delay: 1\n")
    check("Crawl-delay 1 → 間隔仍是 3", e1 is None and s1.min_gap == 3, (e1, s1.min_gap))
    s30, e30 = robots_site("User-agent: *\nCrawl-delay: 30\n")
    check("Crawl-delay 30 剛好可接", e30 is None and s30.min_gap == 30)
    _, e31 = robots_site("User-agent: *\nCrawl-delay: 31\n")
    check("Crawl-delay 31 超過 30 秒 → Blocked", isinstance(e31, restricted.Blocked), e31)
    if not OFFLINE:
        site = restricted.Site("https://www.example.test", max_requests=5)
        with fake_http({"https://www.example.test/robots.txt": "User-agent: *\nCrawl-delay: 10\n",
                        "https://www.example.test/a": "<html>ok</html>"}) as (_, sleeps):
            site.check_robots("/a")
            site.get("https://www.example.test/a")
        check("連網模式：下一個請求前真的等到 Crawl-delay 的間隔", sleeps and max(sleeps) > 9, sleeps)
    # (d) looks_blocked 只對 HTML、只看 title 與前 3KB
    lb = restricted.looks_blocked
    check("robots.txt 文字（含 captcha／access denied 字樣）不判", not lb("User-agent: *\nDisallow: /captcha\n# access denied\n"))
    check("JSON 不判", not lb('{"title":"Just a moment","captcha":true}') and not lb('[{"a":"請登入"}]'))
    check("HTML <title>Just a moment...</title> 判被擋", lb("<!DOCTYPE html><html><head><title>Just a moment...</title></head></html>"))
    check("HTML 前 3KB 內有 cf-chl 判被擋", lb("<html><head>" + "<script src='/cdn-cgi/challenge-platform/cf-chl-x.js'></script>" + "</head></html>"))
    check("HTML 正常 title、挑戰字樣只在 3KB 之後 → 不判",
          not lb("<html><head><title>賽事列表</title></head><body>" + "x" * 4000 + "請登入 captcha</body></html>"))
    check("HTML title 是 Attention Required（即使 title 在 3KB 之後）→ 判被擋",
          lb("<html><head>" + "<meta name='a' content='b'>" * 200 + "<title>Attention Required! | Cloudflare</title></head></html>"))
    # (e) 轉址
    base = "https://www.example.test"
    robots_ok = "User-agent: *\nDisallow: /private\n"
    red = lambda loc: restricted.Redirected(base + "/a", 302, loc)  # noqa: E731

    def run_get(pages, url="/a", **kw):
        site = restricted.Site(base, min_gap=0, **kw)
        with fake_http(pages) as (calls, _):
            try:
                site.check_robots("/a")
                out = site.get(base + url)
                err = None
            except (restricted.Blocked, RuntimeError) as e:
                out, err = None, e
        return site, out, err, calls

    site, out, err, calls = run_get({base + "/robots.txt": robots_ok, base + "/a": red("/b"), base + "/b": "<html>b</html>"}, max_requests=4)
    check("同主機轉址：跟隨、轉址算一次請求（robots＋/a＋/b = 3）", out == "<html>b</html>" and site.requests == 3, (out, err, site.requests))
    check("每個請求都 retries=0、follow_redirects=False", all(k.get("retries") == 0 and k.get("follow_redirects") is False for _, k in calls), calls)
    chain = {base + "/robots.txt": robots_ok, base + "/a": red("/b"), base + "/b": restricted.Redirected(base + "/b", 301, "/c"),
             base + "/c": "<html>c</html>"}
    site, out, err, calls = run_get(chain)
    check("轉址吃預算：預設上限 3 個請求，robots＋/a＋/b 用完後不再打 /c（RuntimeError）",
          out is None and isinstance(err, RuntimeError) and not isinstance(err, restricted.Blocked)
          and not any(u.endswith("/c") for u, _ in calls) and site.requests == 3, (out, err, [u for u, _ in calls]))
    site, out, err, calls = run_get({base + "/robots.txt": robots_ok, base + "/a": red("/private/x")}, max_requests=6)
    check("轉址到 robots Disallow 的路徑 → Blocked，且沒去抓", isinstance(err, restricted.Blocked)
          and not any(u.endswith("/private/x") for u, _ in calls), err)
    site, out, err, calls = run_get({base + "/robots.txt": robots_ok, base + "/a": red("https://evil.test/x"),
                                     "https://evil.test/x": "<html>x</html>"}, max_requests=6)
    check("轉址到別的主機 → Blocked，且沒對那個主機發請求", isinstance(err, restricted.Blocked)
          and not any("evil.test" in u for u, _ in calls), err)
    bare = "https://example.test"
    site, out, err, calls = run_get({base + "/robots.txt": robots_ok, base + "/a": red(bare + "/b"),
                                     bare + "/robots.txt": "User-agent: *\nDisallow: /b\n", bare + "/b": "<html>b</html>"}, max_requests=6)
    check("www → 裸網域：同站允許，但要重新抓目的地主機的 robots（被擋就 Blocked）", isinstance(err, restricted.Blocked)
          and any(u == bare + "/robots.txt" for u, _ in calls), (err, [u for u, _ in calls]))
    site, out, err, calls = run_get({base + "/robots.txt": robots_ok, base + "/a": red(bare + "/b"),
                                     bare + "/robots.txt": "User-agent: *\nDisallow:\n", bare + "/b": "<html>b</html>"}, max_requests=6)
    check("www → 裸網域且目的地 robots 允許 → 取得內容（共 4 個請求）", out == "<html>b</html>" and site.requests == 4, (out, err, site.requests))
    site, out, err, calls = run_get({base + "/robots.txt": robots_ok, base + "/a": red("")}, max_requests=6)
    check("3xx 沒有 Location → Blocked", isinstance(err, restricted.Blocked), err)
    check("same_site：www／裸網域互通、子網域與他站不算",
          restricted.same_site("https://www.a.test/x", "https://a.test/y") and restricted.same_site("https://a.test", "http://www.a.test")
          and not restricted.same_site("https://a.test", "https://b.a.test") and not restricted.same_site("https://a.test", "https://b.test")
          and not restricted.same_site("https://a.test", "ftp://a.test"))
    # 真的 http_get(follow_redirects=False)：本機 server 回 302 → Redirected，不會跟去目的地
    hits = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            hits.append(self.path)
            if self.path == "/r":
                self.send_response(302)
                self.send_header("Location", "/dest")
                self.end_headers()
            else:
                self.send_response(404)
                self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    real_off = common.OFFLINE
    common.OFFLINE = False
    try:
        try:
            common.http_get(f"http://127.0.0.1:{srv.server_address[1]}/r", retries=0, follow_redirects=False)
            got = None
        except common.Redirected as e:
            got = e
    finally:
        common.OFFLINE = real_off
        srv.shutdown()
    check("http_get(follow_redirects=False) 遇到 302 丟 Redirected、沒去打目的地",
          got is not None and got.code == 302 and got.location == "/dest" and hits == ["/r"], (got, hits))


def prev_item(ref, deadline=None, approx=True, dropped_on=None, title="AI x"):
    ex = {"kind": "contest", "first_fetched": today()}
    if deadline and approx:
        ex["deadline_kind"] = "approx"
    if dropped_on:
        ex["dropped_on"] = dropped_on
    return common.make_item(source="competehub", ref=ref, category="hackathon", title=title, provider="Luma",
                            url=f"https://www.competehub.dev/zh/competitions/{ref}", fetched_at=now_iso(),
                            claim_deadline=deadline, region=["unknown"], tags=["contest"], extra=ex)


def comp(i, title="AI 黑客松", left="3 天后截止", **kw):
    return dict({"id": i, "title": title, "timeLeft": left, "source": "LUMA", "displayCity": "线上"}, **kw)


def flight_html(comps):
    text = '{"x":[' + ",".join('{"competition":' + json.dumps(c, ensure_ascii=False) + "}" for c in comps) + "]}"
    return "<html><script>self.__next_f.push([1," + json.dumps(text) + "])</script></html>"


@contextlib.contextmanager
def fake_snapshot(items):
    """previous_items 換成回傳 items（common 與各轉接器模組裡的名稱都換）。"""
    mods = [common, competehub, yangmao]
    real = [getattr(m, "previous_items", None) for m in mods]
    fn = lambda name, pred=None: [dict(i, extra=dict(i.get("extra") or {})) for i in items]  # noqa: E731
    for m in mods:
        if hasattr(m, "previous_items"):
            m.previous_items = fn
    try:
        yield
    finally:
        for m, r in zip(mods, real):
            if r is not None:
                m.previous_items = r


class FakeSite:
    pages = {}

    def __init__(self, base, **kw):
        self.log = []

    def check_robots(self, *paths):
        pass

    def get(self, url, **kw):
        FakeSite.log.append(url)
        return FakeSite.pages[url]


def run_fetch(mod, pages, snapshot):
    FakeSite.pages, FakeSite.log = pages, []
    real = mod.Site
    mod.Site = FakeSite
    try:
        with fake_snapshot(snapshot):
            return mod.fetch(now_iso()), None
    except RuntimeError as e:
        return None, e
    finally:
        mod.Site = real


def section_competehub_unit():
    print("[competehub 單元斷言（假頁面／假快照，不連網）]")
    t0 = dt.date.fromisoformat(today())
    d = lambda n: (t0 + dt.timedelta(days=n)).isoformat()  # noqa: E731
    f = now_iso()
    check("已结束／已結束／已截止 → 不收", all(competehub.to_item(comp("a", left=x), f) is None for x in ("已结束", "已結束", " 已结束 ", "已截止")))
    check("N 小时后截止：未滿 24 小時 → 明天（保守取較晚）、30 小時 → 後天",
          competehub.deadline_of("5 小时后截止") == d(1) and competehub.deadline_of("23 小時後截止") == d(1)
          and competehub.deadline_of("30 小时后截止") == d(2))
    it = competehub.to_item(comp("a", left="5 小时后截止"), f)
    check("小時型：item 有截止日、approx", it and it["claim_deadline"] == d(1) and it["extra"].get("deadline_kind") == "approx", it)
    check("天數型仍正確（3 天后／明天／今天）", competehub.deadline_of("3 天后截止") == d(3)
          and competehub.deadline_of("明天截止") == d(1) and competehub.deadline_of("今天截止") == d(0))
    odd = comp("a", left="剩余时间 3 天")
    it = competehub.to_item(odd, f)
    check("解析不了且沒有快照 → 截止日 None、沒有 deadline_kind", it and it["claim_deadline"] is None and "deadline_kind" not in it["extra"], it)
    it = competehub.to_item(odd, f, prev={"a": prev_item("a", d(6))})
    check("解析不了、快照有 approx 截止日 → 沿用", it and it["claim_deadline"] == d(6) and it["extra"].get("deadline_kind") == "approx", it)
    it = competehub.to_item(comp("a", left="2 个月后截止"), f, prev={"a": prev_item("a", d(40))})
    check("N 個月後（精度不夠）也沿用快照的截止日", it and it["claim_deadline"] == d(40), it)
    check("沒有的 ref 不會拿到別人的截止日", competehub.to_item(odd, f, prev={"zz": prev_item("zz", d(6))})["claim_deadline"] is None)
    pv = {"a": prev_item("a", d(4))}
    check("approx 穩定：新算 d(5) 與舊 d(4) 差 1 天 → 沿用舊值 d(4)", competehub.to_item(comp("a", left="5 天后截止"), f, pv)["claim_deadline"] == d(4))
    check("approx 穩定：新算 d(3) 與舊 d(4) 差 1 天 → 沿用舊值 d(4)", competehub.to_item(comp("a", left="3 天后截止"), f, pv)["claim_deadline"] == d(4))
    check("approx 穩定：新算 d(6) 與舊 d(4) 差 2 天 → 用新值", competehub.to_item(comp("a", left="6 天后截止"), f, pv)["claim_deadline"] == d(6))
    check("舊的不是 approx（沒有 deadline_kind）→ 不套用穩定、用新值",
          competehub.to_item(comp("a", left="5 天后截止"), f, {"a": prev_item("a", d(4), approx=False)})["claim_deadline"] == d(5))
    check("只用標題判斷 AI：標題無 AI、標籤／分類有 AI → 不收",
          competehub.to_item(comp("a", title="创意黑客松", displayCategory="AI Agent 挑战赛", tags=["机器学习/AI"]), f) is None)
    check("標題有 AI → 收", competehub.to_item(comp("a", title="创意 AI 黑客松"), f) is not None)
    # 分頁
    P1, P2 = competehub.LIST, competehub.LIST + "?page=2"
    out, err = run_fetch(competehub, {P1: flight_html([comp("a"), comp("b")]), P2: "<html>空白</html>"}, [])
    check("第 2 頁 0 筆：不報錯，回第 1 頁的結果", err is None and [i["sources"][0]["ref"] for i in out] == ["a", "b"], (err, out))
    out, err = run_fetch(competehub, {P1: "<html>空白</html>", P2: flight_html([comp("a")])}, [])
    check("第 1 頁 0 筆：格式變了 → RuntimeError", isinstance(err, RuntimeError), (err, out))
    out, err = run_fetch(competehub, {P1: flight_html([comp("a")]), P2: flight_html([comp("b")])}, [])
    check("兩頁都有資料：合併", err is None and [i["sources"][0]["ref"] for i in out] == ["a", "b"], (err, out))
    # carry_window：被篩掉的不沿用、真的掉出視窗的沿用
    snap = [prev_item("ended", d(2)), prev_item("nonai", d(2)), prev_item("native", d(2)), prev_item("gone", d(2)), prev_item("kept", d(2))]
    pages = {P1: flight_html([comp("kept"), comp("ended", left="已结束"), comp("nonai", title="创意黑客松"),
                              comp("native", source="DEVPOST")]), P2: "<html></html>"}
    out, err = run_fetch(competehub, pages, snap)
    refs = sorted(i["sources"][0]["ref"] for i in out)
    check("看到但被篩掉（已結束、非 AI、原生來源略過）的 ref 不沿用；沒看到的 gone 沿用；kept 照常", refs == ["gone", "kept"], (err, refs))
    gone = next((i for i in out or [] if i["sources"][0]["ref"] == "gone"), {})
    check("沿用項帶 dropped_on", (gone.get("extra") or {}).get("dropped_on") == today(), gone.get("extra"))


def section_yangmao_unit():
    print("[yangmao 單元斷言（假 feed／假快照，不連網）]")
    t0 = dt.date.fromisoformat(today())
    d = lambda n: (t0 + dt.timedelta(days=n)).isoformat()  # noqa: E731
    f = now_iso()

    def entry(slug, age=1, signup=None, ends=None):
        y = {k: v for k, v in {"signup_url": signup, "ends_at": ends}.items() if v}
        return {"url": f"https://yangmao.ai/zh/deals/{slug}", "title": f"Deal {slug}", "date_published": d(-age),
                "date_modified": d(-age), "_yangmao": y}

    it = yangmao.to_item(entry("a", signup="https://openai.com/x?utm_source=yangmao&ref=ym&plan=pro&utm_medium=feed#top"), f)
    check("signup_url 去掉 utm_*、ref，其餘查詢參數與錨點保留", it["url"] == "https://openai.com/x?plan=pro#top", it["url"])
    it = yangmao.to_item(entry("a", signup="https://openai.com/x?utm_source=yangmao&ref=ym"), f)
    check("全被去掉時不留 ?", it["url"] == "https://openai.com/x", it["url"])
    it = yangmao.to_item(entry("a"), f)
    check("沒有官方連結：用站方頁面、也沒有追蹤參數", it["url"] == "https://yangmao.ai/zh/deals/a" and "utm_" not in it["url"], it["url"])
    check("sources[].url 沒有 utm／ref", all("utm_" not in s["url"] and "ref=" not in s["url"]
                                          for s in yangmao.to_item(entry("a", signup="https://x.test/?utm_a=1"), f)["sources"]))
    # feed → carry
    old = common.make_item(source="yangmao", ref="stale", category="credit", title="Deal stale", provider="X",
                           url="https://yangmao.ai/zh/deals/stale", fetched_at=f, region=["unknown"], tags=["free-tier"],
                           extra={"published": d(-60), "first_fetched": today()})
    old2 = dict(old, sources=[dict(old["sources"][0], ref="away")], refs=["yangmao:away"])
    feed = json.dumps({"items": [entry("fresh", age=1), entry("stale", age=60)]})
    out, err = run_fetch(yangmao, {yangmao.FEED: feed}, [old, old2])
    refs = sorted(i["sources"][0]["ref"] for i in out or [])
    check("feed 裡看到但過了 FRESH_DAYS 被篩掉的 ref（stale）不沿用；沒出現在 feed 的（away）沿用", refs == ["away", "fresh"], (err, refs))


def report_gap(label, status, challenge):
    if status in (401, 403, 429) or challenge:
        print(f"  → 缺口：{label} 回 {status}{'（挑戰頁）' if challenge else ''}，不寫轉接器、不硬繞")
        return True
    print(f"  ⚠ 狀態變了：{label} 回 {status}、不是挑戰頁。請人工重看條款與 robots.txt 再決定，這支探測不會自己去接")
    return False


def section_104():
    print("[104 人力銀行]")
    p = Probe()
    st, body, ch = p.get("https://www.104.com.tw/robots.txt")
    print(f"  robots.txt：{st}，前 60 字：{' '.join(body.split())[:60]!r}")
    report_gap("robots.txt", st, ch)
    st2, body2, ch2 = p.get("https://www.104.com.tw/jobs/search/api/jobs?keyword=AI")
    print(f"  搜尋 API：{st2}，前 80 字：{body2[:80]!r}")
    report_gap("搜尋 API", st2, ch2)
    print(f"  本段請求數：{'0（離線重放）' if OFFLINE else p.n}")


def section_cake():
    print("[Cake]")
    p = Probe()
    st, body, ch = p.get("https://www.cake.me/robots.txt")
    print(f"  robots.txt：{st}，內容：{' '.join(body.split())[:80]!r}")
    check("cake robots.txt 對 * 沒有 Disallow（只有 Sitemap）", st == 200 and restricted.robots_allows(body, "/jobs/AI"))
    st2, body2, ch2 = p.get("https://www.cake.me/jobs/AI")
    print(f"  /jobs/AI：{st2}，Cloudflare 挑戰={ch2}")
    report_gap("/jobs/AI", st2, ch2)
    print(f"  本段請求數：{'0（離線重放）' if OFFLINE else p.n}")


def section_linkedin():
    print("[LinkedIn]")
    p = Probe(keep_body=True)
    st, body, ch = p.get("https://www.linkedin.com/robots.txt")
    ok = restricted.robots_allows(body, "/jobs/search?keywords=machine%20learning&location=Taiwan")
    print(f"  robots.txt：{st}，{len(body)} 字；對 * 允許 /jobs/search？{ok}；對 * 允許 /jobs-guest/？"
          f"{restricted.robots_allows(body, '/jobs-guest/jobs/api/seeMoreJobPostings/search')}")
    check("LinkedIn robots.txt 取得且 * 組存在", st == 200 and "User-agent: *" in body)
    if ok:
        print("  ⚠ 狀態變了：robots.txt 不再對 * Disallow 職缺頁。請人工重看條款再決定")
    else:
        print("  → 缺口：robots.txt 對 * 是 Disallow: /，不再打任何職缺網址（也不試 guest API）")
    print(f"  本段請求數：{'0（離線重放）' if OFFLINE else p.n}")


def strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from strings(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from strings(v)


def section_adapter(label, mod, floor=0):
    """跑轉接器，數它發出的請求（包 restricted.http_get 記時間）並檢查輸出。"""
    print(f"[{label}]")
    calls = []
    real = restricted.http_get

    def spy(url, **kw):
        calls.append((time.monotonic(), url, kw.get("retries")))
        return real(url, **kw)

    restricted.http_get = spy
    try:
        items = mod.fetch(now_iso())
    finally:
        restricted.http_get = real
    day = today()
    print(f"  {len(items)} 筆；請求 {len(calls)} 個：{[c[1].split('//', 1)[1][:60] for c in calls]}")
    check("請求數 <= 3（含 robots.txt）", len(calls) <= restricted.MAX_REQUESTS, len(calls))
    check("每個請求 retries=0（不自動重試）", all(c[2] == 0 for c in calls))
    if not OFFLINE and len(calls) > 1:
        # spy 記的是請求開始時間；請求本身有耗時，所以相鄰開始時間差 >= MIN_GAP 代表間隔必定 >= MIN_GAP
        gaps = [calls[i + 1][0] - calls[i][0] for i in range(len(calls) - 1)]
        check("連網時相鄰請求間隔 >= 3 秒", min(gaps) >= restricted.MIN_GAP - 0.05, [round(g, 2) for g in gaps])
    check_items(items, day, floor)
    return items


def check_items(items, day, floor=0):
    check(f"筆數 <= {restricted.MAX_ITEMS} 且 >= {floor}", floor <= len(items) <= restricted.MAX_ITEMS, len(items))
    refs = [it["sources"][0]["ref"] for it in items]
    check("ref 不重複", len(refs) == len(set(refs)))
    check("每筆有 title、http(s) url、sources[].url", all(it["title"] and it["url"].startswith("http")
                                                      and it["sources"][0]["url"].startswith("http") for it in items))
    check("description／eligibility／value 都是 None", all(it["description"] is None and it["eligibility"] is None
                                                       and it["value"] is None for it in items))
    check("claim_deadline 為 None 或不早於今天", all(it["claim_deadline"] is None or it["claim_deadline"] >= day for it in items))
    check("沒有電話／email 樣式", not any(has_contact(s) for it in items for s in strings(it)))
    check("extra 只有短字串", all(len(s) <= 80 or s.startswith("http") for it in items for s in strings(it["extra"])))


def replay_yangmao():
    """站方停更時轉接器回 0 筆，上面的逐筆斷言等於沒跑；這裡用同一份快取的 feed，假裝今天是站方最後更新那幾天，
    確認解析、篩選、欄位清理在有資料時也對。"""
    import hashlib
    key = CACHE / hashlib.sha1(yangmao.FEED.encode()).hexdigest()
    if not key.exists():
        print("  （沒有 feed 快取，略過重放）")
        return
    feed = yangmao.parse_feed(key.read_text())
    replay_day = "2026-06-26"
    items = [it for it in (yangmao.to_item(j, now_iso(), day=replay_day) for j in feed) if it]
    print(f"  重放：假裝今天是 {replay_day}，feed {len(feed)} 筆 → 新鮮 {len(items)} 筆（轉接器上限 {restricted.MAX_ITEMS} 由 fetch() 套用）")
    check_items(items[:restricted.MAX_ITEMS], replay_day, floor=1)
    check("重放：官方連結優先、sources[].url 是站方頁面", all(it["sources"][0]["url"].startswith("https://yangmao.ai/")
                                                  for it in items) and any(not it["url"].startswith("https://yangmao.ai/") for it in items))


SECTIONS = {"104": section_104, "cake": section_cake, "linkedin": section_linkedin,
            "competehub": lambda: section_adapter("CompeteHub", competehub, floor=1),
            "yangmao": lambda: (section_adapter("yangmao.ai", yangmao), replay_yangmao())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="逗號分隔：" + ",".join(SECTIONS))
    args = ap.parse_args()
    wanted = args.only.split(",") if args.only else list(SECTIONS)
    unknown = [w for w in wanted if w not in SECTIONS]
    if unknown:
        print("不認得：", unknown)
        return 2
    section_robots_unit()
    section_robots_hardening()
    section_competehub_unit()
    section_yangmao_unit()
    for w in wanted:
        SECTIONS[w]()
    print(f"\n{'全部通過' if not FAILS else '失敗 ' + str(len(FAILS)) + ' 項：' + '；'.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
