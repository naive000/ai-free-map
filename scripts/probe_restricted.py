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
    check("挑戰頁判斷：短文字含 Just a moment 算被擋、長頁面不算",
          restricted.looks_blocked("<title>Just a moment...</title>") and not restricted.looks_blocked("請登入 " + "x" * 40000))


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
    for w in wanted:
        SECTIONS[w]()
    print(f"\n{'全部通過' if not FAILS else '失敗 ' + str(len(FAILS)) + ' 項：' + '；'.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
