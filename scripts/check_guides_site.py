#!/usr/bin/env python3
"""懶人包頁與候補表單檢查（M2-4／M2-4B）。用法：python3 scripts/check_guides_site.py

建一份完整 _site（暫存資料夾、不畫圖）與一份 turnstileSiteKey 有值的版本，再用合成的 guides 資料夾測各種狀態，檢查：
  1. 只有 status=published 的懶人包出現：guides/ 底下的檔案、列表頁的連結、其他狀態（awaiting_check／failed／guide 為 null／published 但內容壞掉）的標題都不出現；
     真實 guides/ 資料夾裡每個檔都是 published 的公開版（不含核對者理由），其餘狀態只在 .cache/guides/records/
     項目已不在公開清單（下架、過期、連結失效）的 published 懶人包：不列在 index、不進 sitemap，頁面是 noindex 的「此機會已結束」（不放標題、內容、官方連結）
  2. 頁面不含 .cache/guides/*.checkreq.json 的 quote（12 字以上，HTML 解跳脫、壓空白後比對；實際比對幾條會印出來，沒有 .cache 時是 0 條）；
     也不含 claims 的 reason、核對模型名稱、項目 id（這些常夾官方頁原文或內部資訊）
  3. 單篇頁內容：標題、一句話、誰能申請、能拿到什麼、截止、步驟、要準備什麼、常見卡關、官方連結、「AI 整理，以官方公告為準」、核對日期、
     「由另一個 AI 逐條對照官方頁核對」、可摺疊的 claims（text＋verdict）；canonical／og:url 在 siteUrl 底下，換網址後舊網址不留
  4. sitemap 含 guides/ 與每個 published 頁
  5. 候補表單：turnstileSiteKey 為空時是停用的「候補登記即將開放」、沒有送出用的 JS、沒有 Turnstile；有 key 時 HTML 也是停用，
     由 guides/waitlist.js 探測 ../api/waitlist 後才啟用（Playwright 實測：沒後端、後端 ready:false 都維持停用；後端 ready 才能送出，送出失敗不顯示成功）
  6. 公開輸出掃描（check_site_public）仍通過
"""
import html
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import build_site, check_site_public, guides_site, static_serve, check_waitlist  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("  PASS " if cond else "  FAIL ") + name + (("  " + str(extra)[:300]) if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def norm(s):
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def text_of(page):
    return norm(re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>", " ", page, flags=re.S)))


def guide(slug, status, title, **kw):
    g = {"title_zh": title, "one_liner": title + "的一句話", "who": "誰能申請" + slug, "value": "能拿到" + slug, "deadline": "2099-01-01",
         "steps": ["步驟一" + slug, "步驟二" + slug, "步驟三" + slug], "documents": ["文件" + slug], "pitfalls": ["卡關" + slug],
         "claims": [{"text": "事實A" + slug, "verdict": "supported", "reason": "官方頁寫 the secret official wording " + slug},
                    {"text": "事實B" + slug, "verdict": "supported", "reason": "官方頁寫 another official wording " + slug}]}
    g.update(kw.get("guide", {}))
    d = {"id": "startup:test:" + slug, "slug": slug, "status": status, "guide": g,
         "check": {"verdict": "pass" if status == "published" else "fail", "checked_at": "2026-12-09", "checker_model": "SECRET-MODEL-NAME",
                   "official_url": "https://example.com/official/" + slug}}
    d.update(kw.get("top", {}))
    return d


def main():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        real_published = guides_site.load_published(ROOT / "guides")
        print(f"真實 guides：published {len(real_published)} 份")

        # ---- 合成的 guides：各種狀態 ----
        gd = td / "g"
        gd.mkdir()
        cases = {
            "aaaaaaaaaaaa": guide("aaaaaaaaaaaa", "published", "已上架一號"),
            "bbbbbbbbbbbb": guide("bbbbbbbbbbbb", "published", "已上架二號"),
            "999999999999": guide("999999999999", "published", "項目已下架不能出現"),
            "cccccccccccc": guide("cccccccccccc", "awaiting_check", "待核對不能出現"),
            "dddddddddddd": guide("dddddddddddd", "failed", "核對失敗不能出現"),
            "eeeeeeeeeeee": guide("eeeeeeeeeeee", "failed", "x", top={"guide": None}),
            "ffffffffffff": guide("ffffffffffff", "published", "發布但沒過核對不能出現"),
        }
        cases["ffffffffffff"]["check"]["verdict"] = "fail"
        LIVE_ITEMS = [{"slug": "aaaaaaaaaaaa", "category": "grant", "provider": "甲機構"}, {"slug": "bbbbbbbbbbbb", "category": "hackathon", "provider": "乙機構"}]
        for s, d in cases.items():
            (gd / f"{s}.json").write_text(json.dumps(d, ensure_ascii=False))
        (gd / "queue.json").write_text('{"items": []}')
        (gd / "usage.json").write_text("{}")
        (gd / "not-a-slug.json").write_text(json.dumps(guide("not-a-slug", "published", "檔名不合不能出現")))
        site_url = "https://example.test/base/"
        for label, key in (("key 空", ""), ("key 有值", "1x00000000000000000000AA")):
            out = td / ("s_" + ("e" if not key else "k"))
            (out / "i").mkdir(parents=True)
            (out / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n<url><loc>' + site_url + "</loc></url>\n</urlset>\n")
            # 公開項目只有 aaaa、bbbb；9999 的項目不在公開清單（已下架）
            res = guides_site.build(out, site_url, "測試站", LIVE_ITEMS, None, guides_dir=gd, turnstile_key=key, contact_email="help@example.org" if key else "")
            files = {p.name for p in (out / "guides").iterdir()}
            want = {"aaaaaaaaaaaa.html", "bbbbbbbbbbbb.html", "999999999999.html", "index.html"} | ({"waitlist.js"} if key else set())
            check(f"[{label}] 合成資料：guides/ 只有 published 的頁面（項目已下架的是「已結束」頁）", files == want and res["ended"] == ["999999999999"], sorted(files))
            allhtml = "".join(p.read_text() for p in (out / "guides").glob("*.html"))
            check(f"[{label}] 非 published 的標題都不出現", not any(t in allhtml for t in ("待核對", "核對失敗", "發布但沒過", "檔名不合")))
            ended = (out / "guides" / "999999999999.html").read_text()
            et = text_of(ended)
            check(f"[{label}] 項目已下架的懶人包：頁面是 noindex 的「此機會已結束」，沒有標題、內容、官方連結、canonical",
                  "noindex" in ended and "<h1>此機會已結束</h1>" in ended and "項目已下架不能出現" not in ended and "步驟一999999999999" not in et
                  and "example.com/official/999999999999" not in ended and "前往官方公告" not in ended and 'rel="canonical"' not in ended and "誰能申請999999999999" not in et)
            check(f"[{label}] 項目已下架的懶人包：不列在 index、不進 sitemap", "999999999999" not in (out / "guides" / "index.html").read_text()
                  and "999999999999" not in (out / "sitemap.xml").read_text())
            idx = (out / "guides" / "index.html").read_text()
            check(f"[{label}] 列表只連到 published 且項目仍公開的兩頁", sorted(re.findall(r'<h2><a href="([0-9a-f]{12})"', idx)) == ["aaaaaaaaaaaa", "bbbbbbbbbbbb"])
            sm = (out / "sitemap.xml").read_text()
            check(f"[{label}] sitemap 補上 guides/ 與兩頁，且沒有其他狀態的頁", sm.count("<url>") == 4 and site_url + "guides/</loc>" in sm and
                  site_url + "guides/aaaaaaaaaaaa</loc>" in sm and "cccccccccccc" not in sm and "dddddddddddd" not in sm)
        # 單篇頁內容
        pg = (td / "s_e" / "guides" / "aaaaaaaaaaaa.html").read_text()
        tx = text_of(pg)
        need = ["已上架一號", "已上架一號的一句話", "誰能申請aaaaaaaaaaaa", "能拿到aaaaaaaaaaaa", "2099-01-01", "步驟一aaaaaaaaaaaa", "步驟三aaaaaaaaaaaa", "文件aaaaaaaaaaaa", "卡關aaaaaaaaaaaa",
                "AI 整理，以官方公告為準", "2026-12-09", "由另一個 AI 逐條對照官方頁核對", "事實Aaaaaaaaaaaaa", "與官方頁相符", "申請步驟", "要準備什麼", "常見卡關"]
        miss = [n for n in need if n not in tx]
        check("單篇頁：標題、一句話、誰能申請、能拿到什麼、截止、步驟、文件、卡關、免責、核對日期、核對方式、claims＋verdict 都在", not miss, miss)
        check("單篇頁：官方連結按鈕（新分頁、noopener）", 'href="https://example.com/official/aaaaaaaaaaaa"' in pg and "前往官方公告" in pg and 'rel="noopener noreferrer"' in pg)
        check("單篇頁：claims 放在可摺疊的 <details>（預設收合）", re.search(r"<details class=\"gd-claims\">", pg) is not None)
        check("單篇頁：canonical／og:url 在 siteUrl 底下", f'rel="canonical" href="{site_url}guides/aaaaaaaaaaaa"' in pg and f'og:url" content="{site_url}guides/aaaaaaaaaaaa"' in pg)
        leak = [w for w in ("secret official wording", "another official wording", "SECRET-MODEL-NAME", "startup:test:") if w in pg]
        check("單篇頁：不含 claims 的 reason、核對模型名稱、項目 id", not leak, leak)

        # ---- 完整站（真實資料）----
        site_a = td / "site_a"
        build_site.build(site_a, token="", images=False)
        site_b = td / "site_b"
        orig = build_site.load_site
        build_site.load_site = lambda: {**orig(), "turnstileSiteKey": "1x00000000000000000000AA", "contactEmail": "help@example.org"}
        try:
            build_site.build(site_b, token="", images=False)
        finally:
            build_site.load_site = orig
        site_c = td / "site_c"
        build_site.build(site_c, token="", images=False, site_url="https://example.org/root/")
        cfg_url = json.loads((ROOT / "web" / "site.json").read_text())["siteUrl"].rstrip("/") + "/"
        pub = {d["slug"] for d in real_published}
        lite_slugs = {i["slug"] for i in json.loads((site_a / "data" / "lite.json").read_text())["items"]}
        live = pub & lite_slugs          # 項目還在公開清單的才列在 index／sitemap；其餘是「此機會已結束」頁
        # 1. 只有 published（公開版）；其他狀態的完整紀錄只在 .cache/guides/records/（沒有 .cache 時是空的）
        all_json = {}
        for p in sorted((ROOT / "guides").glob("*.json")):
            if p.name not in ("queue.json", "usage.json"):
                all_json[p.stem] = json.loads(p.read_text())
        check(f"真實 guides/：{len(all_json)} 個檔全部是 published 的公開版、不含核對者理由（reason／reasons／ai）",
              all(d.get("status") == "published" for d in all_json.values())
              and not any("reason" in p.read_text() for p in (ROOT / "guides").glob("*.json")), [s for s, d in all_json.items() if d.get("status") != "published"])
        rec_json = {}
        rdir = ROOT / ".cache" / "guides" / "records"
        for p in sorted(rdir.glob("*.json")) if rdir.exists() else []:
            rec_json[p.stem] = json.loads(p.read_text())
        not_pub = {s for s, d in rec_json.items() if d.get("status") != "published"}
        for label, site in (("key 空", site_a), ("key 有值", site_b)):
            files = {p.stem for p in (site / "guides").glob("*.html")}
            check(f"[{label}] 真實資料：guides/*.html 剛好是 published 的 {len(pub)} 份＋index", files == pub | {"index"}, (files ^ (pub | {"index"})))
            allhtml = "".join(p.read_text() for p in (site / "guides").glob("*.html"))
            titles = [d["guide"]["title_zh"] for s, d in rec_json.items() if s in not_pub and isinstance(d.get("guide"), dict) and d["guide"].get("title_zh")]
            leaked = [t for t in titles if html.escape(t, quote=True) in allhtml]
            print(f"  （[{label}] 比對 .cache/guides/records 裡 {len(titles)} 份非 published 的標題；0 表示這台沒有 .cache）")
            check(f"[{label}] 真實資料：非 published 的標題都不出現", not leaked, leaked)
            idx = (site / "guides" / "index.html").read_text()
            check(f"[{label}] 列表連結＝published 且項目仍公開（{len(live)} 份）", set(re.findall(r'<h2><a href="([0-9a-f]{12})"', idx)) == live)
            check(f"[{label}] 項目已不公開的 published（{len(pub - live)} 份）：頁面是 noindex 的「此機會已結束」",
                  all("noindex" in (site / "guides" / f"{s}.html").read_text() and "<h1>此機會已結束</h1>" in (site / "guides" / f"{s}.html").read_text() for s in pub - live))
        # 2. 不含 quote
        def rendered_text(gj):
            """頁面實際渲染的欄位（不含 claims 的 reason）。"""
            g = gj.get("guide") or {}
            out = [g.get(k) for k in ("title_zh", "one_liner", "who", "value", "deadline")]
            for k in ("steps", "documents", "pitfalls"):
                out += list(g.get(k) or [])
            out += [c.get("text") for c in g.get("claims") or [] if isinstance(c, dict)]
            return norm("\n".join(x for x in out if isinstance(x, str)))
        quotes, verbatim = [], []   # verbatim：quote 的原句本來就寫在公開 guides/<slug>.json 的正文或 claim text 裡（寫手自己抄的）
        for p in sorted((ROOT / ".cache" / "guides").glob("*.checkreq.json")):
            try:
                req = json.loads(p.read_text())
            except json.JSONDecodeError:
                continue
            gj = all_json.get(req.get("slug")) or {}
            body = rendered_text(gj) if gj.get("status") == "published" else ""   # 沒上架的：整份都不該出現在任何頁面
            for c in req.get("claims") or []:
                q = norm(c.get("quote") or "")
                if len(q) < 12:
                    continue
                (verbatim if q in body else quotes).append((req.get("slug"), q))
        pages = [(p, norm(p.read_text()), text_of(p.read_text())) for p in (site_b / "guides").iterdir() if p.suffix in (".html", ".js")]
        hit = [q[:30] for _s, q in quotes if any(q in raw or q in txt for _, raw, txt in pages)]
        print(f"  （比對了 {len(quotes)} 條 quote（12 字以上，含未上架的懶人包）；0 條表示這台沒有 .cache/guides/*.checkreq.json）")
        check("頁面不含 checkreq 的 quote（12 字以上；原句已在公開 JSON 正文裡的除外，見下方警告）", not hit and len(quotes) + len(verbatim) > 0, hit)
        if verbatim:
            by = {}
            for s, q in verbatim:
                by[s] = by.get(s, 0) + 1
            print(f"  ⚠ 警告：{len(verbatim)} 條 quote 的原句逐字出現在頁面上，因為該懶人包公開的正文／claim text 自己就逐字寫了官方句子（guides/<slug>.json 本來就公開）：{by}")
            print("    字面上不符「頁面不含任何 12 字以上 quote」；頁面本身沒有多渲染任何 quote 欄位，要消除得改懶人包內容（寫手改寫），由主 session 決定。")
        reasons = [norm(a.get("reason") or "") for d in rec_json.values() for a in (d.get("check") or {}).get("ai") or [] if isinstance(a, dict) and len(norm(a.get("reason") or "")) >= 10]
        rhit = [r[:30] for r in reasons if any(r in raw for _, raw, _t in pages)]
        print(f"  （比對了 {len(reasons)} 條核對者理由；0 表示這台沒有 .cache/guides/records）")
        check(f"頁面不含核對者的 reason（{len(reasons)} 條）", not rhit, rhit)
        mhit = [m for d in real_published for m in [(d.get("check") or {}).get("checker_model"), (d.get("check") or {}).get("writer_model"), d["id"]] if m and any(m in raw for _, raw, _t in pages)]
        check("頁面不含核對／寫作模型名稱、項目 id", not mhit, mhit)
        # 3. 真實頁：canonical、換網址
        for s in sorted(live)[:2]:
            t = (site_a / "guides" / f"{s}.html").read_text()
            check(f"真實頁 {s}：h1、canonical、og、前往官方、免責、核對日期", all(x in t for x in ("<h1>", f'rel="canonical" href="{cfg_url}guides/{s}"', 'property="og:image"', "前往官方公告", "AI 整理，以官方公告為準", "由另一個 AI 逐條對照官方頁核對", "核對日期")))
        leaks = [p.name for p in (site_c / "guides").glob("*") if "naive000.github.io" in p.read_text()]
        sm_c = (site_c / "sitemap.xml").read_text()
        check("換 siteUrl：guides 頁與 sitemap 都不留舊網址、canonical 用新網址", not leaks and "naive000.github.io" not in sm_c and "https://example.org/root/guides/</loc>" in sm_c
              and all(f'href="https://example.org/root/guides/{s}"' in (site_c / "guides" / f"{s}.html").read_text() for s in live), leaks)
        # 4. sitemap
        sm = (site_a / "sitemap.xml").read_text()
        check("sitemap 含 guides/ 與每個 published 頁", f"<loc>{cfg_url}guides/</loc>" in sm and all(f"<loc>{cfg_url}guides/{s}</loc>" in sm for s in live) and not any(f"guides/{s}" in sm for s in not_pub | (pub - live)))
        # 4b. 項目已不在公開清單的懶人包：全站掃描（check_site_public）也要認得「此機會已結束」頁；改壞要被抓到
        gd2 = td / "g2"
        gd2.mkdir()
        for p in (ROOT / "guides").glob("*.json"):
            (gd2 / p.name).write_text(p.read_text())
        (gd2 / "abcdefabcdef.json").write_text(json.dumps(guide("abcdefabcdef", "published", "之後才下架的懶人包標題"), ensure_ascii=False))   # 項目不在 lite.json
        site_e = td / "site_e"
        orig_lp = guides_site.load_published
        guides_site.load_published = lambda d=None: orig_lp(gd2)      # build_site.build 用預設資料夾；這次換成多一份「已結束」的
        try:
            build_site.build(site_e, token="", images=False)
        finally:
            guides_site.load_published = orig_lp
        sdata = __import__("server").build_data()
        ep = site_e / "guides" / "abcdefabcdef.html"
        check("有已結束懶人包的全站：頁面是「此機會已結束」＋noindex，沒有標題；不在 index 與 sitemap",
              ep.exists() and "noindex" in ep.read_text() and "之後才下架" not in ep.read_text() and "abcdefabcdef" not in (site_e / "sitemap.xml").read_text()
              and "abcdefabcdef" not in (site_e / "guides" / "index.html").read_text())
        check("有已結束懶人包的全站：公開掃描通過", check_site_public.scan(site_e, sdata, guides_dir=gd2) == [])
        ok_txt = ep.read_text()
        ep.write_text(ok_txt.replace('<meta name="robots" content="noindex">', ""))
        check("掃描抓得到：已結束頁沒有 noindex", any("abcdefabcdef" in e for e in check_site_public.scan(site_e, sdata, guides_dir=gd2)))
        ep.write_text(ok_txt)
        sm_e = site_e / "sitemap.xml"
        sm_ok = sm_e.read_text()
        sm_e.write_text(sm_ok.replace("</urlset>", f"<url><loc>{cfg_url}guides/abcdefabcdef</loc></url>\n</urlset>"))
        check("掃描抓得到：已結束的懶人包被放進 sitemap", any("sitemap" in e for e in check_site_public.scan(site_e, sdata, guides_dir=gd2)))
        sm_e.write_text(sm_ok)
        # 5. 表單
        ia, ib = (site_a / "guides" / "index.html").read_text(), (site_b / "guides" / "index.html").read_text()
        check("key 空：表單停用、顯示「候補登記即將開放」、沒有送出用 JS 與 Turnstile", '<fieldset id="wl-fs" disabled>' in ia and "候補登記即將開放" in ia and 'data-sitekey=""' in ia
              and "waitlist.js" not in ia and not (site_a / "guides" / "waitlist.js").exists() and "challenges.cloudflare.com" not in "".join(p.read_text() for p in (site_a / "guides").iterdir()))
        check("表單沒有 action（不會自己送出）、有 email＋勾選＋送出、說明「不會寄其他東西，可隨時要求刪除」", "<form" in ia and not re.search(r"<form[^>]* action=", ia) and 'type="email"' in ia and ia.count('name="interest"') >= 4
              and "送出候補登記" in ia and "不會寄其他東西，可隨時要求刪除" in ia and "付費版上線會通知你" in ia)
        wj = (site_b / "guides" / "waitlist.js").read_text() if (site_b / "guides" / "waitlist.js").exists() else ""
        check("key 有值：靜態 HTML 仍是停用（由 JS 探測後端才啟用）、有 sitekey 與 waitlist.js", '<fieldset id="wl-fs" disabled>' in ib and 'data-sitekey="1x00000000000000000000AA"' in ib and 'src="waitlist.js"' in ib
              and 'data-state="soon"' in ib and "候補登記即將開放" in ib)
        check("waitlist.js：先 GET 探測、ready 才啟用、200 且 ok:true 才顯示成功", "method: 'GET'" in wj and "d.ready !== true" in wj and "x.status === 200 && x.body && x.body.ok === true" in wj)
        check("waitlist.js：Turnstile widget 帶 action 'waitlist'（後端會檢查 action 與 hostname）", "action: 'waitlist'" in wj)
        check("key 有值：寫出要求刪除的聯絡信箱（mailto）", 'href="mailto:help@example.org"' in ib)
        guides_site.build(td / "nocontact", "https://x/", "x", LIVE_ITEMS, None, guides_dir=gd, turnstile_key="1x00000000000000000000AA")
        inc = (td / "nocontact" / "guides" / "index.html").read_text()
        check("key 有值但沒有聯絡信箱：表單不開放（沒有 sitekey、沒有 waitlist.js）", 'data-sitekey=""' in inc and "waitlist.js" not in inc
              and not (td / "nocontact" / "guides" / "waitlist.js").exists())
        try:
            guides_site.build(td / "bad2", "https://x/", "x", LIVE_ITEMS, None, guides_dir=gd, contact_email='a"@x.com')
            check("contactEmail 格式不對要 raise", False)
        except ValueError:
            check("contactEmail 格式不對要 raise", True)
        try:
            guides_site.build(td / "bad", "https://x/", "x", LIVE_ITEMS, None, guides_dir=gd, turnstile_key='"><script>')
            check("turnstileSiteKey 含怪字元要 raise", False)
        except ValueError:
            check("turnstileSiteKey 含怪字元要 raise", True)
        # 5b. 瀏覽器實測表單狀態
        browser_checks(site_a, site_b)
        # 5c. 候補登記後端（Pages Function）的行為：hostname 等於自己或在 ALLOWED_HOSTS、action、測試 secret（需要 node，沒有就略過）
        check("waitlist.js 行為測試（mock D1 與 siteverify）", check_waitlist.main() == 0)
        # 6. 公開掃描
        check("公開輸出掃描（含 guides 頁、sitemap）通過", check_site_public.main([str(site_a)]) == 0)
        check("換網址版也通過掃描", check_site_public.scan(site_c, __import__("server").build_data(), site_url="https://example.org/root/") == [])
    print(f"\n{'✗ 失敗 ' + str(len(FAILS)) + ' 項' if FAILS else '✓ 全部通過'}")
    return 1 if FAILS else 0


def serve(root):
    """乾淨網址的靜態伺服器（/x 找 x.html、/x.html 308 到 /x，同 Cloudflare Pages；見 scripts/static_serve.py）。"""
    return static_serve.serve(root)[0]


FAKE_TURNSTILE = "window.turnstile={render:function(el,o){setTimeout(function(){o.callback('TEST-TOKEN')},0);return 1},reset:function(){}};"


def fs_disabled(pg):
    return pg.evaluate("document.getElementById('wl-fs').disabled")


def browser_checks(site_a, site_b):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("  （沒有 playwright：略過瀏覽器實測）")
        return
    sa, sb = serve(site_a), serve(site_b)
    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            def new_page(srv, backend=None, post_status=200, post_body=None):
                ctx = br.new_context()
                pg = ctx.new_page()
                reqs = {"turnstile": 0, "post": []}
                def ts(route):
                    reqs["turnstile"] += 1
                    route.fulfill(status=200, content_type="application/javascript", body=FAKE_TURNSTILE)
                pg.route("https://challenges.cloudflare.com/**", ts)
                if backend is not None:
                    def api(route):
                        r = route.request
                        if r.method == "GET":
                            route.fulfill(status=200, content_type="application/json", body=json.dumps(backend))
                        else:
                            reqs["post"].append(json.loads(r.post_data))
                            route.fulfill(status=post_status, content_type="application/json", body=json.dumps(post_body or {"ok": True}))
                    pg.route("**/api/waitlist", api)
                pg.goto(f"http://127.0.0.1:{srv_port(srv)}/guides/")
                pg.wait_for_timeout(600)
                return ctx, pg, reqs
            srv_port = lambda s: s.server_address[1]  # noqa: E731
            # a. key 空
            srv = sa
            ctx, pg, reqs = new_page(sa)
            check("瀏覽器：key 空 → 表單停用、顯示即將開放、沒載 Turnstile", fs_disabled(pg) and "候補登記即將開放" in pg.locator("#wl-status").inner_text() and reqs["turnstile"] == 0)
            ctx.close()
            # b. key 有值但沒後端（GitHub Pages：GET /api/waitlist 是 404）
            srv = sb
            ctx, pg, reqs = new_page(sb)
            check("瀏覽器：key 有值但沒後端（404）→ 仍停用、即將開放、沒載 Turnstile", fs_disabled(pg) and "候補登記即將開放" in pg.locator("#wl-status").inner_text() and reqs["turnstile"] == 0)
            ctx.close()
            # c. 後端在但沒設好
            ctx, pg, reqs = new_page(sb, backend={"waitlist": "open", "ready": False})
            check("瀏覽器：後端 ready:false → 仍停用", fs_disabled(pg) and "候補登記即將開放" in pg.locator("#wl-status").inner_text() and reqs["turnstile"] == 0)
            ctx.close()
            # d. 後端 ready：可送出
            ctx, pg, reqs = new_page(sb, backend={"waitlist": "open", "ready": True})
            enabled = not fs_disabled(pg)
            pg.fill("input[name=email]", "test+1@example.com")
            pg.check("input[name=interest][value=cloud]")
            pg.click("button[type=submit]")
            pg.wait_for_timeout(500)
            body = reqs["post"][0] if reqs["post"] else {}
            check("瀏覽器：後端 ready → 啟用、送出帶 email／interest／Turnstile token，成功訊息", enabled and body.get("email") == "test+1@example.com" and body.get("interest") == ["cloud"]
                  and body.get("turnstile") == "TEST-TOKEN" and "登記好了" in pg.locator("#wl-status").inner_text(), (enabled, body, pg.locator("#wl-status").inner_text()))
            ctx.close()
            # e. 後端回 400：不顯示成功
            ctx, pg, reqs = new_page(sb, backend={"waitlist": "open", "ready": True}, post_status=400, post_body={"error": "Email 格式不對"})
            pg.fill("input[name=email]", "bad")
            pg.click("button[type=submit]")
            pg.wait_for_timeout(500)
            st = pg.locator("#wl-status").inner_text()
            check("瀏覽器：後端回 400 → 顯示錯誤、不顯示成功", "Email 格式不對" in st and "登記好了" not in st, st)
            ctx.close()
            br.close()
    finally:
        sa.shutdown()
        sb.shutdown()


if __name__ == "__main__":
    sys.exit(main())
