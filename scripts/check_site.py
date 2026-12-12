#!/usr/bin/env python3
"""唯讀版建置檢查：建到暫存資料夾（不碰 _site/）。用法：python3 scripts/check_site.py"""
import gzip
import html
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from PIL import Image  # noqa: E402

import server  # noqa: E402
from fetch.restricted import restricted_sources, tos_restricted_item  # noqa: E402
from scripts import build_site as bs  # noqa: E402
from scripts import check_site_public, gen_s2t_js, make_share  # noqa: E402

OK = FAIL = 0


def broken_links(site, prefix):
    """站內相對連結（href／src）在「網站掛在 prefix 底下」時解不解得到檔案。網址不帶 .html：/x 找 x.html、/dir/ 找 dir/index.html（Cloudflare／GitHub Pages 的規則）。
    回傳壞掉的 [(頁面, 連結)]。"""
    from urllib.parse import urljoin, urlsplit
    bad = []
    for p in sorted(site.rglob("*.html")):
        rel = p.relative_to(site).as_posix()
        page = prefix + (rel[: -len("index.html")] if rel.endswith("index.html") else rel[: -len(".html")])   # 頁面對外網址（不帶 .html）
        for m in re.finditer(r'(?:href|src)="([^"]*)"', p.read_text()):
            u = html.unescape(m.group(1))
            if not u or re.match(r"[a-z][a-z0-9+.-]*:|//|#", u, re.I):
                continue
            path = urlsplit(urljoin(page, u)).path
            if path.endswith(".html"):   # 站內連結不帶 .html（Cloudflare Pages 會 308 轉走）
                bad.append((rel, u))
                continue
            if not path.startswith(prefix):
                bad.append((rel, u))
                continue
            sub = path[len(prefix):]
            f = site / sub
            if not (sub == "" or sub.endswith("/")) and (f.is_file() or (site / (sub + ".html")).is_file()):
                continue
            if (sub == "" or sub.endswith("/")) and (site / sub / "index.html").is_file():
                continue
            bad.append((rel, u))
    return bad


def check(name, cond, detail=""):
    global OK, FAIL
    if cond:
        OK += 1
        print(f"✓ {name}")
    else:
        FAIL += 1
        print(f"✗ {name} {detail}")


def metas(page):
    return {m.group(1): html.unescape(m.group(2)) for m in re.finditer(r'<meta (?:property|name)="([^"]+)" content="([^"]*)"', page)}


def main():
    with tempfile.TemporaryDirectory() as td:
        a = Path(td) / "a"
        cache = Path(td) / "cache"   # 預覽圖快取放暫存資料夾，不寫 repo 的 .cache/share
        cache.mkdir()
        (cache / "stale0000000000.png").write_bytes(b"x")   # 沒用到的舊圖：建置後要被清掉
        (cache / "keep.txt").write_text("not a png")         # 非 .png：不能動
        bs.build(a, token="", cache_dir=cache)
        site_url_cfg = json.loads((ROOT / "web/site.json").read_text())["siteUrl"].rstrip("/") + "/"
        lite = json.loads((a / "data/lite.json").read_text())
        full = server.build_data()
        bs.add_slugs(full["items"])
        pub = [i for i in full["items"] if bs.is_public(i)]
        nonpub = [i for i in full["items"] if not bs.is_public(i)]
        items = lite["items"]
        allowed = set(bs.PUBLIC_KEYS) | {"sources", "ai"}
        check("lite.json 頂層是 {meta, items}", set(lite) == {"meta", "items"})
        check("lite 每筆只含白名單鍵（合約）", all(set(i) <= allowed for i in items), str({k for i in items for k in i} - allowed))
        check("lite 白名單鍵都有出現（id/slug/category/title 必有）", all({"id", "slug", "category", "title"} <= set(i) for i in items))
        check("lite sources 只留 name", all(set(s) <= {"name"} for i in items for s in i.get("sources", [])))
        check("lite ai 只留白名單鍵（沒有 tw_reason／model／hash；tw_src 是官方頁判讀標記）", all(set(i["ai"]) <= {"title_zh", "summary_zh", "tw", "tw_src", "needs_company", "needs_card"} for i in items if "ai" in i))
        check("lite meta 只含白名單鍵、帶 total、bulk_days、sources、warnings", set(lite["meta"]) <= set(bs.PUBLIC_META_KEYS) | {"total", "bulk_days", "sources", "warnings"} and lite["meta"]["total"] == len(items)
              and {"bulk_days", "sources", "warnings"} <= set(lite["meta"]), str(sorted(lite["meta"])))
        msrc = lite["meta"]["sources"]
        check("lite meta.sources：每個來源只有 name／status(ok|fail|stale)／last_ok，筆數與錯誤訊息不公開", len(msrc) == len(full["meta"]["sources"]) > 0
              and all(set(s) == {"name", "status", "last_ok"} and s["status"] in ("ok", "fail", "stale") for s in msrc), str(msrc[:2]))
        fake = [{"name": "good", "status": "ok", "count": 9, "ms": 3, "at": "2026-12-09T21:26:45Z"},
                {"name": "kept", "status": "failed", "error": "HTTP 500 secret detail", "count": 0, "at": "2026-12-09T21:26:45Z", "last_ok": "2026-12-08T21:00:00Z", "used_snapshot": 5},
                {"name": "lost", "status": "failed", "error": "boom", "count": 0, "at": "2026-12-09T21:26:45Z"}]
        check("public_sources：ok／沿用上一份(stale)／失敗(fail) 對應正確，日期只留 YYYY-MM-DD，沒有 count／error",
              bs.public_sources(fake) == [{"name": "good", "status": "ok", "last_ok": "2026-12-09"}, {"name": "kept", "status": "stale", "last_ok": "2026-12-08"},
                                          {"name": "lost", "status": "fail", "last_ok": None}], str(bs.public_sources(fake)))
        check("public_warning：冒號後的明細（項目 id、標題）與「跑 python3」維運指示都剝掉",
              bs.public_warning("有 2 筆文字欄位含電話或 email 樣式（個資疑慮）：grant:secret:one、grant:secret:two") == "有 2 筆文字欄位含電話或 email 樣式（個資疑慮）"
              and bs.public_warning("重複率 9.0%（疑似重複 5 筆），超過門檻 5%；跑 python3 scripts/dupes.py 看清單") == "重複率 9.0%（疑似重複 5 筆），超過門檻 5%"
              and bs.public_warning({"msg": "來源 x 筆數從 100 掉到 10，少了 90%"}) == "來源 x 筆數從 100 掉到 10，少了 90%")
        w_all = lite["meta"]["warnings"]
        check("lite meta.warnings 都是不含明細的短字串", isinstance(w_all, list) and all(isinstance(w, str) and "：" not in w and len(w) <= 200 for w in w_all), str(w_all))
        slugs = [i["slug"] for i in full["items"]]
        check("每筆有 slug 且不重複", len(slugs) == len(set(slugs)) == len(full["items"]) and all(re.fullmatch(r"[0-9a-f]{12}", s) for s in slugs))
        check("lite 只有公開項目（active 且連結沒失效），筆數一致", {i["id"] for i in items} == {i["id"] for i in pub} and len(items) == len(pub) < len(full["items"]),
              f"{len(items)} / {len(pub)} / {len(full['items'])}")
        check("沒有 data.json", not list(a.rglob("data.json")))
        bad_meta = json.loads((a / "data/lite.json").read_text())
        bad_meta["meta"]["sources"][0]["error"] = "HTTP 500"        # 掃描要抓得到白名單外的來源欄位與帶明細的警告
        bad_meta["meta"]["warnings"] = ["有 1 筆含個資：grant:secret:one"]
        (a / "data/lite.json").write_text(json.dumps(bad_meta, ensure_ascii=False, separators=(",", ":")))
        e2 = check_site_public.scan(a, full)
        check("掃描抓得到：meta.sources 多出 error 鍵、meta.warnings 帶冒號後的明細", any("meta.sources" in x for x in e2) and any("meta.warnings" in x for x in e2), "; ".join(e2[:3]))
        (a / "data/lite.json").write_text(json.dumps(lite, ensure_ascii=False, separators=(",", ":")))
        gz = len(gzip.compress((a / "data/lite.json").read_bytes(), 9))
        check(f"lite.json gzip ≤ LITE_GZIP_LIMIT（{gz / 1024:.0f} / {bs.LITE_GZIP_LIMIT / 1024:.0f} KB）", gz <= bs.LITE_GZIP_LIMIT)
        restricted = restricted_sources(full)
        stats = {}
        errs = check_site_public.scan(a, full, restricted=restricted, stats=stats)
        check("公開輸出掃描（scripts/check_site_public.py）通過", not errs, "; ".join(errs[:3]))
        check("公開輸出掃描不是空轉：description／eligibility／tw_reason 各比對了數百筆以上", stats.get("description", 0) > 500 and stats.get("eligibility", 0) > 200 and stats.get("tw_reason", 0) > 200, str(stats))
        home = json.loads((a / "data/home.json").read_text())
        hm, hitems, hh = home["meta"], home["items"], home["meta"].get("home", {})
        check("home.json 頂層是 {meta, items}", set(home) == {"meta", "items"})
        check("home.json meta 只含約定鍵（必要欄位＋bulk_days＋home）", set(hm) <= set(bs.HOME_META_KEYS) | {"bulk_days", "home"} and {"generated_at", "today", "featured", "bulk_days", "home"} <= set(hm), str(sorted(hm)))
        check("home.json meta.home 有筆數（base、cats、soon7、due14、fresh、fresh_n）", {"base", "cats", "soon7", "due14", "fresh", "fresh_n"} <= set(hh) and sum(hh.get("cats", {}).values()) == hh.get("base"), str(hh))
        check("home.json 每筆只含白名單鍵、有 id/slug/category/title", all(set(i) <= allowed and {"id", "slug", "category", "title"} <= set(i) for i in hitems))
        lite_by_id = {i["id"]: i for i in items}
        check("home.json 的項目都在 lite.json 裡、內容與 lite 相同", all(lite_by_id.get(i["id"]) == i for i in hitems))
        check("home.json 含全部今日精選（meta.featured）、與 lite 的 featured 一致", set(hm["featured"]) <= {i["id"] for i in hitems} and hm["featured"] == lite["meta"]["featured"])
        check("featured 只含公開項目", set(lite["meta"]["featured"]) <= set(lite_by_id))
        hg = len(gzip.compress((a / "data/home.json").read_bytes(), 9))
        check(f"home.json gzip ≤ HOME_GZIP_LIMIT（{hg / 1024:.1f} / {bs.HOME_GZIP_LIMIT / 1024:.0f} KB）", hg <= bs.HOME_GZIP_LIMIT)
        check("home.json 本週新增前 N 筆、即將截止都在（fresh_n ≤ HOME_FRESH_N；有即將截止就有項目）",
              hh["fresh_n"] <= bs.HOME_FRESH_N and hh["fresh_n"] <= hh["fresh"] and (hh["due14"] == 0 or any(i.get("claim_deadline") for i in hitems)))
        check("lite／home 的 meta 沒有 home 欄位污染 lite", "home" not in lite["meta"])
        check("bulk_days 算在全部項目上（lite 與 home 一致、等於 bs.bulk_days(全部)）", lite["meta"]["bulk_days"] == hm["bulk_days"] == bs.bulk_days(full["items"]))
        active = [i for i in pub if not tos_restricted_item(i, restricted)]
        miss = [i["slug"] for i in pub if not (a / "i" / f"{i['slug']}.html").exists()] + [i["slug"] for i in active if not (a / "i" / f"{i['slug']}.png").exists()]
        check(f"每個公開項目（{len(pub)}）都有 .html；非條款限制的（{len(active)}）都有 .png", not miss, str(miss[:3]))
        bad_in = [i["slug"] for i in nonpub if not (a / "i" / f"{i['slug']}.html").exists() or (a / "i" / f"{i['slug']}.png").exists()]
        check(f"非公開（{len(nonpub)}）也有 .html（已下架頁）、沒有 .png", not bad_in, str(bad_in[:3]))
        gone_bad = []
        for i in random.sample(nonpub, min(8, len(nonpub))):
            p = (a / "i" / f"{i['slug']}.html").read_text()
            m = metas(p)
            if "noindex" not in p or "已下架" not in p or 'rel="canonical"' in p or i["id"] in p or html.escape(i["title"], quote=True) in p \
                    or 'href="../"' not in p or not m.get("og:image", "").endswith("share/default.png") or "http-equiv" in p:
                gone_bad.append(i["slug"])
        check("已下架頁：noindex、顯示已下架、回首頁、沒有 canonical／id／標題／轉址、og:image 是 default.png", not gone_bad, str(gone_bad))
        bad, nojs = [], []
        for i in random.sample([x for x in active if not tos_restricted_item(x, restricted)], 6):
            page = (a / "i" / f"{i['slug']}.html").read_text()
            m = metas(page)
            ai = i.get("ai") or {}
            title = ai.get("title_zh") or i["title"]
            need = ["description", "og:title", "og:description", "og:image", "og:image:width", "og:image:height", "og:url", "og:type", "og:site_name", "twitter:card"]
            if any(k not in m or not m[k] for k in need) or 'rel="canonical"' not in page or 'http-equiv="refresh"' in page \
                    or 'lang="zh-Hant"' not in page or 'charset="utf-8"' not in page or 'name="viewport"' not in page \
                    or (m["og:image:width"], m["og:image:height"]) != ("1200", "630") or "noindex" in page \
                    or not m["og:image"].endswith(f"i/{i['slug']}.png") or not m["og:url"].endswith(f"i/{i['slug']}") or m["og:url"] != next(re.finditer(r'rel="canonical" href="([^"]*)"', page)).group(1):
                bad.append(i["slug"])
            body = re.sub(r"<script.*?</script>", "", page, flags=re.S)   # 不算 script：內容要直接在 HTML 裡
            text = html.unescape(re.sub(r"<[^>]+>", " ", body))
            checks = [html.escape(title, quote=True) in body, "AI 整理，以官方為準" in text, 'href="../"' in body, "回到列表" in text, "最後確認" in text, i["last_seen_at"][:10] in text,
                      "截止日" in text, "地區" in text, "要公司嗎" in text, "要信用卡嗎" in text, "限學生嗎" in text, "來源" in text,
                      f'href="{html.escape(i["url"], quote=True)}"' in body and "前往官方" in text, "能拿到什麼" in text, "台灣人拿得到嗎" in text]
            if ai.get("summary_zh"):
                checks.append(html.escape(ai["summary_zh"], quote=True) in body)
            if not all(checks):
                nojs.append((i["slug"], [n for n, c in enumerate(checks) if not c]))
        check("隨機 6 個內容頁 meta／og／canonical 齊全、不轉址、沒有 noindex", not bad, str(bad))
        check("隨機 6 個內容頁：不靠 JS 就有標題、重點、能拿到什麼、截止日、地區、門檻、來源、最後確認、官方連結、免責、回列表", not nojs, str(nojs))
        for prefix in ("/", "/ai-free-map/"):
            bl = broken_links(a, prefix)
            check(f"站內相對連結（index／tool／i／guides 全部頁面）在 {prefix} 底下都解得到檔案，且沒有帶 .html 的連結", not bl, str(bl[:3]))
        rs = [i for i in pub if tos_restricted_item(i, restricted)]
        rs_bad = []
        for i in rs[:5]:
            page = (a / "i" / f"{i['slug']}.html").read_text()
            text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>", "", page, flags=re.S)))
            if "能拿到什麼" in text or "台灣人拿得到嗎" in text or "要公司嗎" in text or html.escape(i["title"], quote=True) not in page or "前往官方" not in text \
                    or ((i.get("ai") or {}).get("summary_zh") and i["ai"]["summary_zh"] in page) \
                    or (a / "i" / f"{i['slug']}.png").exists() or not metas(page).get("og:image", "").endswith("share/default.png"):
                rs_bad.append(i["slug"])
        check(f"條款限制來源（{len(rs)} 筆）的內容頁只有名稱、日期、連結（沒有價值、門檻、AI 摘要），沒有專屬預覽圖、og:image 是 default.png", not rs_bad and len(rs) > 0, str(rs_bad))
        sm = (a / "sitemap.xml").read_text()
        check("sitemap.xml：首頁＋公開內容頁，lastmod 是 last_seen_at", sm.count("<url>") - sm.count("/guides/") == len(pub) + 1 and all(
            f"<loc>{site_url_cfg}i/{i['slug']}</loc><lastmod>{i['last_seen_at'][:10]}</lastmod>" in sm for i in random.sample(pub, 5)) and f"<loc>{site_url_cfg}</loc>" in sm)
        check("sitemap.xml 沒有非公開項目", not any(f"/i/{i['slug']}" in sm for i in random.sample(nonpub, min(10, len(nonpub)))))
        check("robots.txt 指向 sitemap", (a / "robots.txt").read_text().strip().endswith(f"Sitemap: {site_url_cfg}sitemap.xml"))
        nf = (a / "404.html").read_text() if (a / "404.html").exists() else ""
        check("404.html：noindex、樣式與回首頁連結都是 siteUrl 開頭的絕對網址（任何深度的網址都能顯示）", 'content="noindex"' in nf and f'href="{site_url_cfg}"' in nf
              and f'href="{site_url_cfg}ledger.css"' in nf and 'href="../' not in nf)
        sizes = {Image.open(a / "i" / f"{i['slug']}.png").size for i in random.sample(active, min(5, len(active)))}
        check("png 尺寸 1200x630", sizes == {(1200, 630)}, str(sizes))
        check("share/default.png 存在且 1200x630", (a / "share/default.png").exists() and Image.open(a / "share/default.png").size == (1200, 630))
        check("token 為空時沒有 beacon", all("cloudflareinsights" not in p.read_text() for p in list(a.glob("*.html")) + list((a / "i").glob("*.html"))))
        idx = (a / "index.html").read_text()
        check("index.html 有 data-static", idx.count('data-static="1"') == 1)
        check("index.html 有 preload data/home.json（提早抓首屏資料）", idx.count(bs.HOME_PRELOAD.strip()) == 1 and idx.index(bs.HOME_PRELOAD.strip()) < idx.index('rel="stylesheet"'))
        site_url = json.loads((ROOT / "web/site.json").read_text())["siteUrl"].rstrip("/") + "/"
        im = metas(idx)
        check("index.html 的 og:image／og:url 依 site.json 的 siteUrl 填入", im.get("og:image") == site_url + "share/default.png" and im.get("og:url") == site_url,
              str((im.get("og:image"), im.get("og:url"))))
        pngs = {p.name for p in cache.glob("*.png")}
        check("預覽圖快取：清掉沒用到的 .png、不碰非 .png、只剩這次用到的（≤ active 數）",
              "stale0000000000.png" not in pngs and (cache / "keep.txt").exists() and 0 < len(pngs) <= len(active)
              and pngs == {make_share.cache_name(i) for i in active}, f"{len(pngs)} 張 / {len(active)} active")
        probe = dict(active[0])
        check("預覽圖 hash 不受 last_seen_at 影響（快取不會每天失效）",
              make_share.item_hash(probe) == make_share.item_hash({**probe, "last_seen_at": "2099-01-01"}) != make_share.item_hash({**probe, "provider": (probe.get("provider") or "") + "x"}))
        check("web/s2t.js 與 s2t_table.py 同步", (ROOT / "web/s2t.js").exists() and (ROOT / "web/s2t.js").read_text() == gen_s2t_js.render())
        if (ROOT / "web/tool.html").exists():
            check("tool.html 有 data-static", (a / "tool.html").read_text().count('data-static="1"') == 1)

        # escape／連結（直接測 render 函式；傳入的是 public_item 形狀）
        evil = {"id": "x:<b>\"&'中文", "slug": "0" * 12, "title": '<script>alert("x")</script>', "value": 'v"<i>', "category": "credit",
                "provider": 'P"<b>', "url": 'javascript:alert(1)', "last_seen_at": "2026-12-10", "first_seen_at": "2026-12-01",
                "ai": {"summary_zh": '摘要 "引號" <script>&', "title_zh": '中文 "標題" <img src=x onerror=alert(1)>'}}
        page = bs.render_item_page(evil, "https://example.com/p/")
        check("escape：標題與引號不會原樣出現", "<script>alert" not in page and "<img src=x" not in page and '"x")' not in page.replace("&quot;", ""))
        check("escape：title 內已跳脫", "&lt;img src=x onerror=alert(1)&gt;｜AI 情報儀表板</title>" in page)
        check("escape：description 屬性不被引號截斷", 'content="摘要 &quot;引號&quot; &lt;script&gt;&amp;"' in page)
        check("官方連結只接受 http(s)：javascript: 不會變成連結", 'href="javascript' not in page and "前往官方" not in page)
        okp = bs.render_item_page({**evil, "url": "https://example.com/a?b=1&c=\"2\""}, "https://example.com/p/")
        check("http(s) 官方連結會跳脫並加 rel=noopener", 'href="https://example.com/a?b=1&amp;c=&quot;2&quot;" target="_blank" rel="noopener noreferrer"' in okp)
        check("內容頁沒有轉址與 JS 導向", "http-equiv" not in page and "location.replace" not in page)
        tp = bs.render_item_page(evil, "https://example.com/p/", token="abc123")
        check("有 beacon：插在 </body> 前、頁面仍不轉址", tp.count("cloudflareinsights") == 1 and "http-equiv" not in tp and "location.replace" not in tp)
        check("og:image 用 siteUrl", 'content="https://example.com/p/i/' + "0" * 12 + '.png"' in page and 'rel="canonical" href="https://example.com/p/i/' + "0" * 12 + '"' in page)
        gp_ = bs.render_gone_page("https://example.com/p/")
        check("render_gone_page：noindex、og:image 是 default.png、回首頁", "noindex" in gp_ and 'content="https://example.com/p/share/default.png"' in gp_ and 'href="../"' in gp_ and "canonical" not in gp_)

        # 換網址只改 web/site.json 的 siteUrl：sitemap、robots、canonical、og、site.json 都跟著變，舊網址不留
        old_host = "naive000.github.io"
        d2 = Path(td) / "u2"
        bs.build(d2, token="", images=False, site_url="https://example.org/root/")
        leaks = []
        for rel_ in ["sitemap.xml", "robots.txt", "index.html", "site.json"] + [f"i/{i['slug']}.html" for i in random.sample(pub, 5)] + [f"i/{i['slug']}.html" for i in nonpub[:3]]:
            t_ = (d2 / rel_).read_text()
            if old_host in t_:
                leaks.append(rel_)
        sm2 = (d2 / "sitemap.xml").read_text()
        pg2 = (d2 / "i" / f"{pub[0]['slug']}.html").read_text()
        check("換 siteUrl：sitemap／robots／index／site.json／內容頁都不留舊網址", not leaks, str(leaks))
        check("換 siteUrl：sitemap、robots、canonical、og:image 都用新網址", "<loc>https://example.org/root/</loc>" in sm2 and "Sitemap: https://example.org/root/sitemap.xml" in (d2 / "robots.txt").read_text()
              and f'rel="canonical" href="https://example.org/root/i/{pub[0]["slug"]}"' in pg2 and f'content="https://example.org/root/i/{pub[0]["slug"]}.png"' in pg2
              and json.loads((d2 / "site.json").read_text())["siteUrl"] == "https://example.org/root/")
        check("換 siteUrl 後公開輸出掃描仍通過", not check_site_public.scan(d2, full, site_url="https://example.org/root/", restricted=restricted))

        # 掃描器要真的會抓：在暫存複本注入違規，應該各自被抓到
        def tamper(name, fn):
            t = Path(td) / ("t_" + name)
            shutil.copytree(d2, t)
            fn(t)
            return check_site_public.scan(t, full, site_url="https://example.org/root/", restricted=restricted)

        def inject_lite(t, f):
            p = t / "data/lite.json"
            d = json.loads(p.read_text())
            f(d)
            p.write_text(json.dumps(d, ensure_ascii=False))
        reason = next(i for i in full["items"] if len((i.get("ai") or {}).get("tw_reason") or "") >= 25)
        desc_item = next(i for i in pub if len(i.get("description") or "") >= 60 and (i.get("description") or "")[:60] not in (i.get("value") or ""))
        pub0 = d2 / "i" / f"{pub[0]['slug']}.html"
        norm = lambda s: re.sub(r"\s+", " ", s.strip())  # noqa: E731
        esc_item = next(i for i in pub if len(norm(i.get("description") or "")) >= 80 and html.escape(norm(i["description"])[-60:], quote=True) != norm(i["description"])[-60:]
                        and norm(i["description"])[-60:] not in (i.get("value") or ""))   # 結尾 60 字含 & " < > ' 的 description：跳脫後和原文不同
        negs = {
            "data.json 存在": tamper("a", lambda t: (t / "data/data.json").write_text("{}")),
            "項目多了 description": tamper("b", lambda t: inject_lite(t, lambda d: d["items"][0].update(description="x"))),
            "項目多了 status": tamper("c", lambda t: inject_lite(t, lambda d: d["items"][0].update(status="active"))),
            "ai 多了 tw_reason": tamper("d", lambda t: inject_lite(t, lambda d: next(i for i in d["items"] if "ai" in i)["ai"].update(tw_reason="x"))),
            "sources 多了 ref": tamper("e", lambda t: inject_lite(t, lambda d: d["items"][0].update(sources=[{"name": "a", "ref": "1"}]))),
            "多了非公開項目": tamper("f", lambda t: inject_lite(t, lambda d: d["items"].append({"id": nonpub[0]["id"], "slug": nonpub[0]["slug"], "category": "credit", "title": "t"}))),
            "頁面含 tw_reason 的值": tamper("g", lambda t: (t / "i" / f"{pub[0]['slug']}.html").write_text(pub0.read_text() + "<p>" + reason["ai"]["tw_reason"] + "</p>")),
            "頁面含 description（HTML 跳脫後）": tamper("m", lambda t: (t / "i" / f"{pub[0]['slug']}.html").write_text(pub0.read_text() + "<p>" + html.escape(norm(esc_item["description"]), quote=True) + "</p>")),
            "lite.json 含 description（JSON 跳脫後）": tamper("n", lambda t: inject_lite(t, lambda d: d["items"][0].update(tags=[norm(esc_item["description"])]))),
            "頁面含 description 的值": tamper("h", lambda t: (t / "i" / f"{pub[0]['slug']}.html").write_text(pub0.read_text() + "<p>" + desc_item["description"] + "</p>")),
            "頁面含非公開 id": tamper("i", lambda t: (t / "i" / f"{pub[0]['slug']}.html").write_text(pub0.read_text() + "<!--" + nonpub[0]["id"] + "-->")),
            "內容頁轉址": tamper("j", lambda t: (t / "i" / f"{pub[0]['slug']}.html").write_text(pub0.read_text().replace("</head>", '<meta http-equiv="refresh" content="0; url=../"></head>'))),
            "sitemap 多一筆非公開": tamper("k", lambda t: (t / "sitemap.xml").write_text((t / "sitemap.xml").read_text().replace("</urlset>", f"<url><loc>https://example.org/root/i/{nonpub[0]['slug']}</loc></url></urlset>"))),
            "多了未登記的 JSON": tamper("l", lambda t: (t / "data/extra.json").write_text("{}")),
        }
        check(f"掃描器抓得到違規（注入 {len(negs)} 種都要報錯）", all(negs.values()), str([k for k, v in negs.items() if not v]))

        # 沒有 Pillow：只在要畫圖時才需要
        code = ("import sys; sys.modules['PIL'] = None; sys.path.insert(0, %r)\n"
                "from scripts import build_site as bs\n"
                "bs.build(%r, token='', images=False)\n"
                "try:\n    bs.build(%r, token='')\nexcept RuntimeError as e:\n    print('ERR', e)\n") % (str(ROOT), str(Path(td) / "np"), str(Path(td) / "np2"))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=td)
        check("沒有 Pillow：build_site 能 import、images=False 能建；要畫圖時 raise 說明 Pillow",
              r.returncode == 0 and "ERR" in r.stdout and "Pillow" in r.stdout and (Path(td) / "np/index.html").exists(), (r.stderr or r.stdout)[-200:])

        # beacon
        b = Path(td) / "b"
        # 已從資料移除的項目：分享索引裡有就仍產生導回首頁的分享頁
        gone_id = "credit:removed-example:已移除的測試項目"
        idx_path = Path(td) / "share_index.json"
        n_add = bs.update_share_index([{"id": gone_id}] + [{"id": i["id"]} for i in full["items"][:3]], idx_path)
        check("分享索引會記下新 slug", n_add == 4 and bs.update_share_index([{"id": gone_id}], idx_path) == 0)
        r = Path(td) / "r"
        bs.build(r, token="", images=False, share_index=idx_path)
        gp = r / "i" / f"{bs.slug_of(gone_id)}.html"
        check("已移除項目（只在分享索引裡）仍有已下架頁：noindex、不含 id、沒有 png", gp.exists() and "noindex" in gp.read_text() and "已下架" in gp.read_text()
              and gone_id not in gp.read_text() and "已移除的測試項目" not in gp.read_text() and not (r / "i" / f"{bs.slug_of(gone_id)}.png").exists())
        check("已下架頁的 slug 不在 sitemap", bs.slug_of(gone_id) not in (r / "sitemap.xml").read_text())
        bs.build(b, token="abc123", images=False)
        tag = '<script defer src="https://static.cloudflareinsights.com/beacon.min.js" data-cf-beacon=\'{"token": "abc123", "spa": true}\'></script></body>'
        pages = [b / "index.html"] + ([b / "tool.html"] if (b / "tool.html").exists() else []) + list((b / "i").glob("*.html"))
        check(f"假 token：index/tool/分享頁（{len(pages)}）都有正確 beacon", all(p.read_text().count(tag) == 1 for p in pages))
        for t in ("bad token", 'a"b', "a'b<", "abc-1"):
            try:
                bs.build(Path(td) / "c", token=t, images=False)
                check(f"不合法 token {t!r} 會 raise", False)
            except ValueError:
                check(f"不合法 token {t!r} 會 raise", True)
    print(f"\n{'✓' if not FAIL else '✗'} {OK} 項通過，{FAIL} 項失敗")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
