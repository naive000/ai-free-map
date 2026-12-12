#!/usr/bin/env python3
"""端到端實測：起 server（不 pull/不 push）→ Playwright 逐分頁截圖、搜尋、篩選、開詳情、存覆核 → 收掉 server。

用法：python3 scripts/smoke.py [--port 7899] [--keep-review]
截圖存 docs/screenshots/（不進版控）。預設會把 review.json 還原成測試前的內容。
"""
import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "docs" / "screenshots"


def wait_up(url, sec=15):
    for _ in range(sec * 10):
        try:
            urllib.request.urlopen(url + "healthz", timeout=1)
            return
        except Exception:  # noqa: BLE001
            time.sleep(0.1)
    raise SystemExit("server 沒起來")


def static_checks(b, port, ok):
    """GitHub Pages 唯讀版：build_site 輸出 → 靜態 http.server → 不打 /api、不能覆核、分流存 localStorage。"""
    import tempfile
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_site
    with tempfile.TemporaryDirectory() as tmp:
        out, _ = build_site.build(Path(tmp) / "site")
        import server
        from fetch.restricted import restricted_sources
        from scripts import check_site_public
        sdata = server.build_data()
        errs = check_site_public.scan(out, sdata, restricted=restricted_sources(sdata))
        ok("唯讀版輸出的公開掃描（沒有 data.json、白名單外欄位、非公開項目、description／tw_reason 的值）", not errs, "; ".join(errs[:3]))
        st = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "static_serve.py"), str(port), "--bind", "127.0.0.1", "-d", str(out)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            surl = f"http://127.0.0.1:{port}/"
            for _ in range(100):
                try:
                    urllib.request.urlopen(surl, timeout=1)
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.1)
            pg = b.new_page(viewport={"width": 1366, "height": 900})
            errors, api = [], []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("request", lambda r: "/api/" in r.url and api.append(r.url))
            pg.goto(surl + "tool")
            pg.wait_for_selector(".td-hero", timeout=10000)
            pg.screenshot(path=str(SHOTS / "static-today.png"), full_page=True)
            pg.click('[data-view="cards"]')
            pg.wait_for_selector(".card")
            pg.locator(".card").first.click()
            pg.wait_for_selector("dialog[open]")
            facts = pg.locator("#dFacts").inner_text()
            ok("唯讀版：詳情不能覆核、改列覆核狀態與最後確認",
               not pg.locator("#dSave").is_visible() and "覆核狀態" in facts and "最後確認" in facts)
            pg.screenshot(path=str(SHOTS / "static-detail.png"))
            href = pg.locator("#dReport").get_attribute("href") or ""
            ok("唯讀版：詳情有「回報有誤」連結（GitHub issue）", href.startswith("https://github.com/naive000/ai-free-map/issues/new?title=")
               and "回報有誤" in pg.locator("#dReport").inner_text() and "body=" in href, href[:100])
            ok("唯讀版：詳情有原文標題、AI 判讀標示（不含判讀理由）、來源與連結檢查", pg.locator("#dTitle").inner_text() != "" and "AI 判讀，以官方為準" in pg.locator("#dFlags").inner_text()
               and "來源" in facts and "連結檢查" in facts, pg.locator("#dFlags").inner_text().replace("\n", " "))
            pg.keyboard.press("Escape")
            first_card = pg.locator(".card").first
            zh = pg.evaluate("id => ITEMS.find((x) => x.id === id).ai?.title_zh", first_card.get_attribute("data-id"))
            ok("唯讀版：卡片顯示中文標題（title_zh）與台灣可否標籤", bool(zh) and zh in first_card.locator(".c-title").inner_text() and first_card.locator(".pill.tw").count() == 1, str(zh))
            ok("唯讀版：頁尾有 AI 免責聲明", "資格判讀與中文摘要由 AI 產生" in pg.locator("footer.foot").inner_text())
            pg.click('[data-view="inbox"]')
            pg.wait_for_selector(".ib .rw")
            first = pg.locator(".rw.on").get_attribute("data-id")
            pg.locator("body").click(position={"x": 5, "y": 5})
            pg.keyboard.press("y")
            pg.wait_for_timeout(500)
            tri = pg.evaluate("JSON.parse(localStorage.getItem('aiintel:triage') || '{}')")
            ok("唯讀版：收件匣按 y → 存進 localStorage", tri.get(first, {}).get("decision") == "take", first)
            pg.reload()
            pg.wait_for_selector(".ib .rw")
            pg.click('[data-view="today"]')
            pg.wait_for_selector(".td-hero")
            ok("唯讀版：重新整理後分流還在", "1我收下" in pg.locator(".td-pills").inner_text().replace("\n", "").replace(" ", ""))
            ok("唯讀版：沒有呼叫 /api", not api, "; ".join(api[:3]))
            ok("唯讀版：沒有 JS 錯誤", not errors, "; ".join(errors[:2]))
            n_src = pg.evaluate("(DATA.meta.sources || []).length")
            foot = pg.locator("#foot .srcrow").inner_text()
            ok("唯讀版：meta.sources 帶進公開檔，頁尾列出每個來源的狀態（沒有 undefined）", n_src > 0 and pg.locator("#foot .srcrow span").count() == n_src and "undefined" not in foot and "NaN" not in foot, f"{n_src} 個；{foot[:80]}")
            pg.click('[data-view="cards"]')
            pg.wait_for_selector(".card")
            ok("唯讀版：公開檔沒有的欄位不顯示誤導的值（沒有「消失」統計、沒有「最近驗證」排序、沒有 AA 分）",
               pg.locator('#stats [data-quick="gone"]').count() == 0 and pg.locator('#stats [data-quick="soon"]').count() == 1
               and pg.locator('#sort option[value="verified"]').count() == 0 and pg.locator("#sort option[value=value]").inner_text().startswith("獎金")
               and pg.locator(".card .pill.score").count() == 0 and pg.locator(".card .dot").count() == 0)
            pg.close()
            # 注入失敗的來源與警告：來源失敗警告與來源狀態要顯示出來（真實資料通常全部 ok、警告是空的，光靠真實資料測不到）
            pw = b.new_page(viewport={"width": 1366, "height": 900})
            werr = []
            pw.on("pageerror", lambda e: werr.append(str(e)))

            def inject(route):
                resp = route.fetch()
                d = resp.json()
                d["meta"]["sources"] = [{"name": "srcok", "status": "ok", "last_ok": "2026-12-10"}, {"name": "srcstale", "status": "stale", "last_ok": "2026-12-08"},
                                        {"name": "srcfail", "status": "fail", "last_ok": None}]
                d["meta"]["warnings"] = ["來源 srcwarn 筆數從 100 掉到 10，少了 90%"]
                route.fulfill(status=200, content_type="application/json", body=json.dumps(d))
            pw.route("**/data/lite.json", inject)
            pw.goto(surl + "tool")
            pw.wait_for_selector(".td-hero", timeout=10000)
            ban, ft = pw.locator("#banner").inner_text(), pw.locator("#foot .srcrow").inner_text()
            ok("唯讀版：來源失敗警告與品質警告顯示在橫幅（失敗的來源名稱、警告文字）", pw.locator("#banner").is_visible() and "2 個來源這次抓取失敗" in ban and "srcstale" in ban and "srcfail" in ban
               and "srcok" not in ban and "來源 srcwarn 筆數從 100 掉到 10" in ban, ban)
            ok("唯讀版：頁尾來源狀態（正常／失敗沿用日期／失敗沒有可沿用）", "srcok" in ft and "srcstale 失敗（沿用 2026-12-08）" in ft.replace("\n", " ") and "srcfail 失敗" in ft and "undefined" not in ft, ft)
            pw.click('[data-view="cards"]')
            pw.wait_for_selector(".card")
            pw.locator(".card").first.click()
            pw.wait_for_selector("dialog[open]")
            fx = pw.locator("#dFacts").inner_text()
            ok("唯讀版：詳情的連結檢查、覆核狀態標「線上版不提供」，不顯示「尚未檢查」「待確認」；沒有 AA 評分、有最後確認",
               "線上版不提供" in fx and "尚未檢查" not in fx and "待確認" not in fx and "AA 評分" not in fx and "最後確認" in fx, fx[-200:])
            ok("唯讀版（注入來源失敗）：沒有 JS 錯誤", not werr, "; ".join(werr[:2]))
            pw.close()
            ledger_static_checks(b, surl, ok)
            ledger_me_checks(b, surl, ok, tag="唯讀版", shots=False)
            ledger_me_static_checks(b, surl, ok)
            content_page_checks(b, surl, out, ok)
        finally:
            st.terminate()
            st.wait(timeout=5)


def ai_checks(b, url, ok):
    """（url 傳進來的是工具版 tool.html 的網址）AI 加值欄位的畫面：中文標題與一句話、台灣可否標籤、預設隱藏規則與偏好開關、連結失效、今日精選、中文搜尋、手機版面。"""
    from urllib.parse import quote
    pg = b.new_page(viewport={"width": 1366, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(url)
    pg.wait_for_selector(".td-hero", timeout=10000)
    n_ai = pg.evaluate("ITEMS.filter((it) => it.ai).length")
    ok("AI 欄位：資料裡有 ai 項目（後續檢查的前提）", n_ai > 0 and pg.evaluate("(DATA.meta.featured || []).length") > 0, f"ai {n_ai} 筆")

    # ===== 今日精選（先測，偏好還是預設） =====
    exp = pg.evaluate("""() => { const by = new Map(ITEMS.map((x) => [x.id, x]));
        return DATA.meta.featured.map((i) => by.get(i)).filter((it) => it && it.status === 'active' && !it.link?.dead
          && it.ai?.tw !== 'no' && !it.student_only && it.review?.status !== 'broken' && !['skip', 'done'].includes(decOf(it))).map((it) => it.id); }""")
    got = pg.locator('[data-sec="featured"] .tl').evaluate_all("a => a.map(x => x.dataset.id)")
    ok("今天首頁有「今日精選」區，筆數 1–12", pg.locator('[data-sec="featured"]').count() == 1 and 1 <= len(got) <= 12, f"{len(got)} 筆")
    ok("今日精選：順序與 meta.featured（扣掉被隱藏的）一致", got == exp and len(got) > 0, f"{len(got)}/{len(exp)}")
    bad = pg.evaluate("""(ids) => ids.filter((id) => { const it = ITEMS.find((x) => x.id === id);
        return it.student_only || it.ai?.tw === 'no' || it.link?.dead || it.status !== 'active'; })""", got)
    ok("今日精選：沒有限學生、台灣不可、連結失效的", not bad, str(bad))
    first_sec = pg.locator("#viewRoot .td-sec").first.get_attribute("data-sec")
    hint = pg.locator('[data-sec="featured"] .hint').inner_text()
    ok("今日精選：在最上方、標題旁有「自動挑選」說明", first_sec == "featured" and "自動挑選：新、快截止、金額高、台灣能拿" in hint, f"{first_sec}｜{hint}")
    row = pg.locator('[data-sec="featured"] .tl').first
    t0 = pg.evaluate("id => titleOf(ITEMS.find((x) => x.id === id))", got[0])
    sub = row.locator(".sub").inner_text()
    ok("今日精選：列出中文標題與台灣可否", t0 in row.locator(".tt").inner_text() and ("台灣可" in sub or "台灣不可" in sub or "資格未寫明" in sub), f"{t0}｜{sub}")
    pg.screenshot(path=str(SHOTS / "today-featured.png"), full_page=True)
    hidden = pg.evaluate("() => { const f = DATA.meta.featured; DATA.meta.featured = []; render(); const n = document.querySelectorAll('[data-sec=\"featured\"]').length; DATA.meta.featured = f; render(); return n; }")
    ok("今日精選：一筆都沒有時整區不顯示", hidden == 0)
    pg.evaluate("() => { const ids = new Set(DATA.meta.featured); DATA.meta.featured = DATA.meta.featured.concat(ITEMS.filter((x) => !ids.has(x.id) && x.status === 'active').slice(0, 5).map((x) => x.id)); render(); }")
    ok("今日精選：超過 12 筆也只列 12 筆", pg.locator('[data-sec="featured"] .tl').count() <= 12)
    pg.reload()
    pg.wait_for_selector(".td-hero")

    # ===== 卡片：中文標題、一句話、標籤、來源 =====
    pick = pg.evaluate("""() => { const it = ITEMS.find((x) => x.status === 'active' && x.ai && !/[\\u4e00-\\u9fff]/.test(x.title) && baseFilter(x)
        && x.ai.tw !== 'no' && x.ai.title_zh && x.ai.summary_zh && x.sources.length);
        return it && { id: it.id, cat: it.category, title: it.title, zh: it.ai.title_zh, sum: it.ai.summary_zh, reason: it.ai.tw_reason,
          tw: it.ai.tw, seen: it.last_seen_at, src: srcLabel(it.sources[0].name) }; }""")
    ok("找得到「原文是英文且有 title_zh」的項目", bool(pick))
    pg.click('[data-view="cards"]')
    pg.click(f'[data-tab="{pick["cat"]}"]')
    pg.fill("#q", pick["title"][:30])
    pg.wait_for_timeout(400)
    card = pg.locator(f'.card[data-id="{pick["id"]}"]')
    ok("卡片標題顯示中文（title_zh），不是原文", card.count() == 1 and pick["zh"] in card.locator(".c-title").inner_text()
       and pick["title"] not in card.locator(".c-title").inner_text(), pick["zh"])
    ok("卡片顯示一句話重點（summary_zh）", pick["sum"] in card.locator(".c-sum").inner_text())
    tw_pill = card.locator(".pill.tw")
    ok("卡片有台灣可否標籤，且有「AI」記號與提示", tw_pill.count() == 1 and tw_pill.inner_text().replace("\n", "").startswith({"yes": "台灣可", "unknown": "資格未寫明"}[pick["tw"]])
       and "AI" in tw_pill.inner_text() and "AI 判讀" in (tw_pill.get_attribute("title") or ""), tw_pill.inner_text())
    ok("卡片小字顯示來源名稱（對 meta.attribution 取顯示名稱）", pick["src"] in card.locator(".c-src").inner_text(), pick["src"])
    pg.screenshot(path=str(SHOTS / "card-ai.png"))
    syn = pg.evaluate("""() => { const base = ITEMS.find((x) => x.ai && x.category === 'credit');
        const c1 = card({ ...base, ai: undefined, requires_card: null });
        const c2 = card({ ...base, requires_card: true, ai: { ...base.ai, needs_card: true, needs_company: true } });
        const c3 = card({ ...base, requires_card: null, ai: { ...base.ai, needs_card: true } });
        const n = (h, w) => h.split(w).length - 1;
        return { noai: c1.includes('資格未寫明') && !c1.includes('ai-mark'), card2: n(c2, '需綁卡'), co: n(c2, '需公司'), card3: n(c3, '需綁卡') }; }""")
    ok("沒有 ai → 標「資格未寫明」且沒有 AI 記號", syn["noai"])
    ok("需綁卡只出現一個（requires_card 與 needs_card 同時為真也一樣）、需公司有標", syn["card2"] == 1 and syn["card3"] == 1 and syn["co"] == 1, str(syn))

    # ===== 詳情 =====
    card.click()
    pg.wait_for_selector("dialog[open]")
    d_title, d_orig = pg.locator("#dTitle").inner_text(), pg.locator("#dOrig").inner_text()
    ok("詳情：標題是中文、小字「原文標題：…」", d_title == pick["zh"] and d_orig == "原文標題：" + pick["title"], f"{d_title}｜{d_orig}")
    flags = pg.locator("#dFlags").inner_text()
    ok("詳情：台灣可否標籤、「AI 判讀」字樣、不顯示判讀理由", {"yes": "台灣可", "unknown": "資格未寫明"}[pick["tw"]] in flags
       and "依據" not in flags and (not pick["reason"] or pick["reason"] not in flags) and "AI 判讀，以官方為準" in flags, flags.replace("\n", " "))   # 判讀理由（tw_reason）不顯示
    facts = pg.locator("#dFacts").inner_text()
    ok("詳情：最後確認日、來源名稱、連結檢查", "最後確認" in facts and pick["seen"] in facts and pick["src"] in facts and "連結檢查" in facts
       and any(w in facts for w in ("正常", "被擋無法確認", "尚未檢查")), facts.replace("\n", " ")[-200:])
    href = pg.locator("#dReport").get_attribute("href") or ""
    ok("詳情：「回報有誤」連結（GitHub issue、標題帶 [回報]、內文含 id 與官方連結）",
       href.startswith("https://github.com/naive000/ai-free-map/issues/new?title=") and quote("[回報] ", safe="") in href
       and quote(pick["id"], safe="") in href and "body=" in href and pg.locator("#dReport").get_attribute("target") == "_blank"
       and "回報有誤" in pg.locator("#dReport").inner_text(), href[:140])
    pg.screenshot(path=str(SHOTS / "detail-ai.png"))
    pg.keyboard.press("Escape")
    ok("頁尾有 AI 免責聲明", "資格判讀與中文摘要由 AI 產生，可能有誤，申請前請以官方頁面為準。" in pg.locator("footer.foot").inner_text())
    tos = pg.evaluate("() => (DATA.meta.attribution || []).filter((a) => a.tos_restricted).map((a) => a.name)")
    foot = pg.locator("footer.foot").inner_text()
    ok("頁尾授權列表：tos_restricted 來源都帶出「服務條款禁止自動抓取／轉載（使用者知情決定收錄…）」",
       bool(tos) and all(n in foot for n in tos) and foot.count("服務條款禁止自動抓取／轉載（使用者知情決定收錄，只列名稱、日期、連結）") == len(tos), str(tos))

    # ===== own-summary 來源：公開資料沒有原文（description／eligibility 是 null），畫面靠 AI 一句話，不能有空白區塊或 "null" =====
    own = pg.evaluate("""() => { const own = new Set((DATA.meta.attribution || []).filter((a) => a.usage === 'own-summary').map((a) => a.source));
        const it = ITEMS.find((x) => x.status === 'active' && x.ai?.summary_zh && x.sources.length === 1 && own.has(x.sources[0].name)
          && x.description == null && x.eligibility == null && !x.extra?.curated && baseFilter(x));
        return it && { id: it.id, cat: it.category, sum: it.ai.summary_zh, title: it.ai.title_zh }; }""")
    ok("資料裡有 own-summary 來源、description／eligibility 為 null、且有 AI 一句話的項目（後續檢查的前提）", bool(own))
    if own:
        pg.evaluate("id => { S.view = 'cards'; S.tab = ITEMS.find((x) => x.id === id).category; S.q = ''; render(); }", own["id"])
        pg.wait_for_timeout(300)
        pg.evaluate("id => { S.q = titleOf(ITEMS.find((x) => x.id === id)).slice(0, 12); render(); }", own["id"])
        pg.wait_for_timeout(300)
        oc = pg.locator(f'.card[data-id="{own["id"]}"]')
        card_txt = oc.inner_text() if oc.count() else ""
        ok("own-summary 卡片：沒有 description 也顯示中文一句話，且沒有 null／undefined", oc.count() == 1 and own["sum"] in oc.locator(".c-sum").inner_text()
           and "null" not in card_txt and "undefined" not in card_txt, card_txt[:120])
        pg.evaluate("id => openDetail(id)", own["id"])
        pg.wait_for_selector("dialog[open]")
        dlg = pg.locator("dialog[open]").inner_text()
        ok("own-summary 詳情：中文一句話顯示、description 區塊隱藏（沒有空白段落）、沒有 null／undefined",
           own["sum"] in pg.locator("#dSum").inner_text() and pg.locator("#dSum").is_visible() and not pg.locator("#dDesc").is_visible()
           and "null" not in dlg and "undefined" not in dlg, dlg[:160].replace("\n", " "))
        pg.screenshot(path=str(SHOTS / "detail-own-summary.png"))
        pg.keyboard.press("Escape")
        pg.evaluate("tab => { S.view = 'cards'; S.tab = tab; S.q = ''; render(); }", pick["cat"])   # 還原成後面「中文搜尋」預期的分頁

    # ===== 中文搜尋 =====
    zh_q = pg.evaluate("""(it) => { const run = (it.ai.title_zh.match(/[\\u4e00-\\u9fff]{3,}/g) || []).find((r) => !it.title.includes(r.slice(0, 3)));
        return run ? run.slice(0, 3) : ''; }""", pg.evaluate("id => ITEMS.find((x) => x.id === id)", pick["id"]))
    if not zh_q:
        zh_q = pick["zh"][:2]
    pg.fill("#q", zh_q)
    pg.wait_for_timeout(400)
    while pg.locator("#more").is_visible():
        pg.click("#more")
        pg.wait_for_timeout(100)
    ok("搜尋中文關鍵字（取自 title_zh）找得到那筆", pg.locator(f'.card[data-id="{pick["id"]}"]').count() == 1, f"「{zh_q}」")
    sq = pg.evaluate("""(it) => { const w = ((it.ai.summary_zh.match(/[\\u4e00-\\u9fff]{3,}/g) || [''])[0]).slice(0, 3); S.q = w; S.tab = it.category; return [w, filtered().some((x) => x.id === it.id)]; }""",
                     pg.evaluate("id => ITEMS.find((x) => x.id === id)", pick["id"]))
    ok("搜尋也比對 summary_zh", sq[1] is True, f"「{sq[0]}」")
    pg.fill("#q", "")

    # ===== 台灣不可：預設隱藏、偏好開關 =====
    no = pg.evaluate("""() => { const it = ITEMS.find((x) => x.ai?.tw === 'no' && x.status === 'active' && !x.link?.dead && !x.student_only && x.review?.status !== 'broken');
        return it && { id: it.id, cat: it.category, title: it.ai.title_zh }; }""")
    ok("資料裡有 ai.tw=no 的有效項目（後續檢查的前提）", bool(no))
    leak = pg.evaluate("ITEMS.filter((it) => it.ai?.tw === 'no' && (baseFilter(it) || isLive(it))).length")
    ok("預設：所有列表（卡片、今天、收件匣、名錄、問一句的篩選）都沒有 ai.tw=no", leak == 0, f"{leak} 筆")
    tab_total = pg.evaluate("CATS.reduce((n, c) => n + ITEMS.filter((it) => it.category === c.key && baseFilter(it)).length, 0)")
    pg.click('[data-view="cards"]')
    pg.click(f'[data-tab="{no["cat"]}"]')
    pg.fill("#q", no["title"][:6])
    pg.wait_for_timeout(300)
    ok("預設：台灣不可的項目不在卡片分頁", pg.locator(f'.card[data-id="{no["id"]}"]').count() == 0)
    pg.fill("#q", "")
    pg.click("#prefBtn")
    pg.wait_for_selector("#prefs[open]")
    pg.check('#prefBody [data-pg="notw"]')
    pg.keyboard.press("Escape")
    pg.click(f'[data-tab="{no["cat"]}"]')
    pg.fill("#q", no["title"][:6])
    pg.wait_for_timeout(300)
    while pg.locator("#more").is_visible():
        pg.click("#more")
        pg.wait_for_timeout(100)
    c_no = pg.locator(f'.card[data-id="{no["id"]}"]')
    ok("偏好打開「顯示台灣不可申請的項目」→ 看得到，且標「台灣不可」", c_no.count() == 1 and "台灣不可" in c_no.locator(".pill.tw").inner_text(), no["title"])
    tab_total_on = pg.evaluate("CATS.reduce((n, c) => n + ITEMS.filter((it) => it.category === c.key && baseFilter(it)).length, 0)")
    ok("偏好打開後計數變多", tab_total_on > tab_total, f"{tab_total} → {tab_total_on}")
    pg.screenshot(path=str(SHOTS / "card-notw.png"))
    pg.reload()
    pg.wait_for_selector(".card")
    ok("重新整理後偏好保留（開關仍打開）", pg.evaluate("PREF.showNoTw") is True and "1" in pg.locator("#prefN").inner_text())
    pg.click("#prefBtn")
    pg.uncheck('#prefBody [data-pg="notw"]')
    pg.keyboard.press("Escape")
    pg.click(f'[data-tab="{no["cat"]}"]')
    pg.fill("#q", no["title"][:6])
    pg.wait_for_timeout(300)
    ok("關掉偏好後又消失", pg.locator(f'.card[data-id="{no["id"]}"]').count() == 0 and pg.evaluate("PREF.showNoTw") is False)
    pg.fill("#q", "")

    # ===== 連結失效：列表下架、直接開網址仍能看 =====
    dead = pg.evaluate("""() => { const it = ITEMS.find((x) => x.status === 'active' && x.ai && x.ai.tw !== 'no' && !x.student_only && x.review?.status !== 'broken' && baseFilter(x));
        return { id: it.id, cat: it.category, zh: titleOf(it) }; }""")
    pg.evaluate("""(id) => { ITEMS.find((x) => x.id === id).link = { state: 'broken', checked_at: TODAY, dead: true }; S.tab = ITEMS.find((x) => x.id === id).category; render(); }""", dead["id"])
    ok("link.dead=true → 卡片列表看不到", pg.evaluate("(id) => !filtered().some((x) => x.id === id) && !isLive(ITEMS.find((x) => x.id === id))", dead["id"])
       and pg.locator(f'.card[data-id="{dead["id"]}"]').count() == 0)
    pg.evaluate("(id) => { location.hash = '#item?id=' + encodeURIComponent(id); }", dead["id"])
    pg.wait_for_selector("dialog[open]")
    dtxt = pg.locator("#detail").inner_text()
    ok("link.dead=true → 直接用網址開詳情仍看得到，標「連結失效」", dead["zh"] in pg.locator("#dTitle").inner_text() and "連結失效" in dtxt and pg.locator(".dead-note").count() == 1)
    pg.screenshot(path=str(SHOTS / "detail-dead.png"))
    pg.keyboard.press("Escape")
    pg.evaluate("(id) => { ITEMS.find((x) => x.id === id).link = { state: 'ok', checked_at: TODAY, dead: false }; history.replaceState(null, '', '#today'); render(); }", dead["id"])
    ok("AI 欄位畫面：沒有 JS 錯誤（桌面）", not errors, "; ".join(errors[:2]))
    pg.close()

    # ===== 手機寬度：新標籤不撐爆卡片，長中文標題換行 =====
    m = b.new_page(viewport={"width": 375, "height": 812}, device_scale_factor=2, is_mobile=True)
    merr = []
    m.on("pageerror", lambda e: merr.append(str(e)))
    m.goto(url + "#hackathon")
    m.wait_for_selector(".card")
    m.evaluate("() => { PREF.showNoTw = true; savePrefs(); }")
    for tab in ("hackathon", "grant", "credit"):
        m.goto(url + "#" + tab)
        m.wait_for_selector(".card")
        m.evaluate("() => { document.querySelectorAll('.card .c-title')[0].textContent = '這是一個非常非常非常長的中文標題測試用來確認卡片會換行而不是撐爆整個版面或出現水平捲動'.repeat(2); }")
        over = m.evaluate("() => [...document.querySelectorAll('.card')].filter((c) => c.scrollWidth > c.clientWidth + 1).length")
        sw = m.evaluate("document.documentElement.scrollWidth")
        ok(f"手機寬度：{tab} 卡片（含新標籤）不水平捲動、沒有卡片被撐爆", sw <= 375 and over == 0, f"scrollWidth={sw}、被撐爆 {over} 張")
    m.screenshot(path=str(SHOTS / "mobile-card-ai.png"))
    m.evaluate("() => { PREF.showNoTw = false; savePrefs(); }")
    m.goto(url + "#today")
    m.wait_for_selector('[data-sec="featured"]')
    sw = m.evaluate("document.documentElement.scrollWidth")
    ok("手機寬度：今天首頁含「今日精選」不水平捲動", sw <= 375, f"scrollWidth={sw}")
    m.screenshot(path=str(SHOTS / "mobile-today-featured.png"), full_page=True)
    ok("AI 欄位畫面：沒有 JS 錯誤（手機）", not merr, "; ".join(merr[:2]))
    m.close()



# ===================== 帳本首頁（web/index.html + ledger.js） =====================
CONTRAST_JS = """(sels) => {
  const parse = (c) => { const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return null;
    const p = m[1].split(/[,\\/\\s]+/).filter(Boolean).map(Number); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const over = (f, b) => ({ r: f.r * f.a + b.r * (1 - f.a), g: f.g * f.a + b.g * (1 - f.a), b: f.b * f.a + b.b * (1 - f.a), a: 1 });
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const bgOf = (el) => { const st = []; for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor); if (c && c.a > 0) { st.push(c); if (c.a >= 1) break; } }
    let bg = { r: 255, g: 255, b: 255, a: 1 }; for (let i = st.length - 1; i >= 0; i--) bg = over(st[i], bg); return bg; };
  const out = [];
  for (const sel of sels) {
    const el = [...document.querySelectorAll(sel)].find((e) => e.offsetParent !== null && (e.textContent || e.placeholder || '').trim());
    if (!el) { out.push({ sel, missing: true }); continue; }
    const cs = getComputedStyle(el), bg = bgOf(el), fg = over(parse(cs.color), bg);
    const a = lum(fg), b = lum(bg), r = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    out.push({ sel, ratio: Math.round(r * 100) / 100, fg: cs.color, bg: `rgb(${Math.round(bg.r)},${Math.round(bg.g)},${Math.round(bg.b)})`, size: cs.fontSize });
  }
  return out; }"""
CONTRAST_SELS = [
    ".row:not(.lead) .ttl a",            # 標題
    ".row:not(.lead) .sum",              # 一句話重點
    ".row:not(.lead) .tile",             # 類型小標
    ".row .tw.yes .twl", ".row .tw.unk .twl", ".legend .tw.no",   # 台灣可否狀態字
    ".row .due.urgent", ".row .due:not(.urgent):not(.none)", ".row .due.none",   # 截止
    ".row .rq.yes", ".row .rq.no", ".row .rq.unk",                # 公司／卡
    ".row .val", ".row .rg", ".row .stamp", ".row .tw abbr.ai",
    ".row.lead .ttl a", ".row.lead .sum", ".row.lead .tile", ".row.lead .twl",
    ".row.open .sum", ".row.open .detail .lede", ".row.open .detail dt", ".row.open .detail dd",
    ".row.open .btn.primary", ".row.open .btn:not(.primary):not(.ghost)", ".row.open .btn.ghost",   # 按鈕字
    ".cols span:nth-child(4)", ".grp h2 .gt", ".grp h2 .gn", ".grp h2 .gnote",
    ".status .res", "#st-upd", ".status kbd", ".intro p", ".legend", ".tbtn.all", ".tbtn.c-mint", ".qbtn", ".fld", ".fld select",
    "#q", ".clear", ".rail h2", ".rail h2 small", ".dstamp b", ".dstamp span:last-child", ".dt", ".cat .cn", ".cat .cc",
    ".sig .sd", ".sig .sk", ".sig a", ".cat-note", ".foot p", ".foot a", ".foot .upd",
]


def contrast_report(pg, ok, label):
    rep = pg.evaluate(CONTRAST_JS, CONTRAST_SELS)
    got = [r for r in rep if not r.get("missing")]
    low = sorted(got, key=lambda r: r["ratio"])[:3]
    worst = low[0] if low else {"ratio": 0, "sel": "-"}
    missing = [r["sel"] for r in rep if r.get("missing")]
    ok(f"對比度（{label}）：{len(got)} 種元素的字色對有效背景都 ≥ 4.5:1",
       len(got) >= 40 and all(r["ratio"] >= 4.5 for r in got),
       f"最低 {worst['ratio']}（{worst['sel']}，{worst.get('fg')} on {worst.get('bg')}）；未量到：{missing}")
    return worst["ratio"], [r for r in got if r["ratio"] < 4.5]


def pressed_pill_contrast(pg, ok, label):
    """快速切換 pill 按下去（反白）的字色對比：臨時把第一顆設成 aria-pressed=true 量完還原。"""
    pg.evaluate("() => document.querySelector('.qbtn').setAttribute('aria-pressed', 'true')")
    rep = pg.evaluate(CONTRAST_JS, [".qbtn[aria-pressed=true]"])
    pg.evaluate("() => document.querySelector('.qbtn').setAttribute('aria-pressed', 'false')")
    ok(f"對比度（{label}）：快速切換 pill 按下去的字 ≥ 4.5:1", rep and not rep[0].get("missing") and rep[0]["ratio"] >= 4.5, str(rep))


def ledger_checks(b, url, ok):
    """帳本首頁（本機 server）：區塊、展開、深連結、鍵盤、篩選、搜尋、網址狀態、回報、分享、深淺色、手機版、對比度。"""
    import re
    from urllib.parse import quote
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark", permissions=["clipboard-read", "clipboard-write"])
    pg = ctx.new_page()
    errors, hosts = [], set()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: m.type == "error" and errors.append("console: " + m.text))
    pg.on("request", lambda r: hosts.add(r.url.split("/")[2]) if r.url.startswith("http") else None)
    pg.goto(url)
    pg.wait_for_selector("body[data-ready]", timeout=10000)
    pg.wait_for_selector("body[data-sig-ready]", timeout=10000)
    L = "window.__ledger"
    ok("帳本：/tool（不帶 .html）由 server 正常供檔，且有連回首頁的連結", urllib.request.urlopen(url + "tool", timeout=5).status == 200
       and 'href="./"' in urllib.request.urlopen(url + "tool", timeout=5).read().decode())
    head = pg.evaluate("""() => ({ lang: document.documentElement.lang, desc: !!document.querySelector('meta[name=description]')?.content,
        og: ['og:title', 'og:description', 'og:image', 'og:type'].every((k) => !!document.querySelector(`meta[property="${k}"]`)?.content),
        img: document.querySelector('meta[property="og:image"]').content, tc: document.querySelector('meta[name="twitter:card"]')?.content,
        title: document.title })""")
    ok("帳本：<head> 有 description、og:title/description/image/type、twitter:card=summary_large_image",
       head["lang"] == "zh-Hant" and head["desc"] and head["og"] and head["tc"] == "summary_large_image" and head["img"].endswith("share/default.png"), str(head))
    ok("帳本：名稱是「AI 情報儀表板」、沒有設計稿的品牌名、沒有外部 CDN／字型請求",
       "AI 情報儀表板" in pg.locator(".brand").inner_text() and "白拿羅盤" not in pg.content() and "情報站" not in pg.locator("body").inner_text()
       and hosts <= {url.split("/")[2]}, str(hosts))

    # ---- 區塊 ----
    exp = pg.evaluate(f"""() => {{ const L = {L}; return L.meta.featured.map((i) => L.byId.get(i)).filter((it) => it && it._live && it._tw !== 'no').map((it) => it.id); }}""")
    got = pg.locator("#featured .row").evaluate_all("a => a.map(x => x.dataset.id)")
    stamps = pg.locator("#featured .row .stamp").all_inner_texts()
    ok("精選：順序同 meta.featured、編號 01..NN 連號、第一筆是頭條", got == exp and stamps == [f"{i:02d}" for i in range(1, len(exp) + 1)]
       and pg.locator("#featured .row").first.get_attribute("class").count("lead") == 1, f"{len(got)} 筆 {stamps[:3]}")
    fresh = pg.evaluate(f"""() => [...document.querySelectorAll('#new .row')].map((r) => {{ const it = {L}.byId.get(r.dataset.id); return [it.first_seen_at, it._feat]; }})""")
    ok("本週新增：有資料、都在 meta.today 前 7 天內、不含精選",
       len(fresh) > 0 and all(f >= pg.evaluate(f"(() => {{ const t = new Date({L}.meta.today + 'T00:00:00Z'); t.setUTCDate(t.getUTCDate() - 7); return t.toISOString().slice(0, 10); }})()") and not ft for f, ft in fresh), f"{len(fresh)} 筆")
    due = pg.evaluate(f"""() => [...document.querySelectorAll('#due .dg a')].map((a) => {{ const it = {L}.byId.get(decodeURIComponent(a.getAttribute('href').slice(1))); return it._days; }})""")
    ok("即將截止：側欄迷你時間軸有資料、都在 14 天內且未過期", len(due) > 0 and all(d is not None and 0 <= d <= 14 for d in due) and pg.locator("#due .dnode").count() > 0, f"{len(due)} 筆")
    cats = pg.locator("#cats .cat").evaluate_all("a => a.map(x => [x.dataset.type, +x.querySelector('.cc').textContent])")
    base_n = pg.evaluate(f"{L}.base().length")
    ok("分類入口：6 個類型、筆數加總＝有效項目數", len(cats) == 6 and sum(n for _, n in cats) == base_n, f"{cats} / {base_n}")
    sig = pg.locator("#signals .sig li").count()
    sig_n = len(json.loads((ROOT / "data" / "signals.json").read_text())["items"])
    ok("AI 動態：列出前 6 則（含日期、種類字、連結）", sig == min(6, sig_n) and pg.locator("#signals .sig li a").first.get_attribute("href").startswith("http"), f"{sig} 則")
    pg.screenshot(path=str(SHOTS / "ledger-desktop.png"))

    # ---- 列的內容 ----
    # 挑第一筆有 AI 判讀的精選（離線時少數項目可能暫缺 ai，那種列沒有 AI 記號與一句話）
    ai_idx = pg.evaluate(f"""() => [...document.querySelectorAll('#featured .row')].findIndex((r) => {L}.byId.get(r.dataset.id)?.ai?.summary_zh)""")
    r2 = pg.locator("#featured .row").nth(max(ai_idx, 0))
    ok("每列：類型小標（寫字）、中文標題、一句話重點、台灣可否（形狀＋文字＋AI 記號）、截止、價值、公司／卡",
       all(r2.locator(c).count() >= 1 for c in (".tile", ".ttl a", ".sum", ".tw svg", ".tw .twl", ".tw abbr.ai", ".due", ".val", ".req .rq"))
       and r2.locator(".tile").inner_text().strip() != "")
    t0 = pg.evaluate(f"""() => {{ const r = document.querySelector('#featured .row'); const it = {L}.byId.get(r.dataset.id); return [(it.ai?.title_zh || it.title), r.querySelector('.ttl a').textContent]; }}""")
    ok("每列：標題用 ai.title_zh（沒有才用 title）", t0[0] == t0[1], str(t0))
    ok("頁首：有白話說明一行與台灣可否圖例（可以／不可／未確認＋AI）",
       "每天自動整理可以免費拿的 AI 額度" in pg.locator(".intro").inner_text() and all(w in pg.locator(".legend").inner_text() for w in ("可以", "不可", "未確認", "AI"))
       and pg.locator(".legend svg").count() == 3)
    ok("頁尾：免責聲明、資料來源連結、「工具版」連結", "AI 判讀，以官方為準" in pg.locator("footer").inner_text() and pg.locator("footer a[href^=http]").count() >= 3
       and pg.locator('footer a[href="tool"]').count() == 1)

    # ---- 展開與 Esc ----
    row = pg.locator("#featured .row").nth(2)
    row.locator(".line").click(position={"x": 400, "y": 10})
    ok("點列就地展開：價值／截止／地區／要公司／要信用卡／最後確認／來源＋四個按鈕", row.locator(".detail").is_visible()
       and all(w in row.locator(".detail").inner_text() for w in ("價值", "截止", "地區", "要公司", "要信用卡", "最後確認", "來源", "前往官方", "複製連結", "分享", "回報有誤"))
       and "AI 判讀，以官方為準" in row.locator(".detail").inner_text() and row.locator(".xp").get_attribute("aria-expanded") == "true")
    ok("展開：一句話重點完整顯示（lede）", row.locator(".lede").count() == 1 and pg.evaluate("e => e.scrollHeight <= e.clientHeight + 1", row.locator(".lede").element_handle()))
    pg.screenshot(path=str(SHOTS / "ledger-expand.png"))
    go = row.locator(".detail a.btn.primary")
    ok("展開：前往官方是新分頁且只允許 http(s)", go.get_attribute("target") == "_blank" and go.get_attribute("href").startswith("http") and "noopener" in go.get_attribute("rel"))
    pg.keyboard.press("Escape")
    ok("Esc 收合展開的列", not row.locator(".detail").is_visible() and "open" not in row.get_attribute("class"))

    # ---- 鍵盤 ----
    pg.locator("body").click(position={"x": 5, "y": 5})
    pg.keyboard.press("j")
    f1 = pg.evaluate("document.activeElement.closest('.row')?.dataset.id")
    pg.keyboard.press("j")
    f2 = pg.evaluate("document.activeElement.closest('.row')?.dataset.id")
    pg.keyboard.press("k")
    f3 = pg.evaluate("document.activeElement.closest('.row')?.dataset.id")
    ok("鍵盤 j／k：往下兩列、往上一列", f1 == got[0] and f2 == got[1] and f3 == got[0], f"{f1[:20]} {f2[:20]} {f3[:20]}")
    pg.keyboard.press("o")
    ok("鍵盤 o：展開目前列", pg.locator(f'#ledger .row[data-id="{got[0]}"] .detail').is_visible())
    pg.keyboard.press("o")
    ok("鍵盤 o：再按一次收合", not pg.locator(f'#ledger .row[data-id="{got[0]}"] .detail').is_visible())
    pg.keyboard.press("/")
    ok("鍵盤 /：跳到搜尋框", pg.evaluate("document.activeElement.id") == "q")
    pg.keyboard.press("Escape")
    pg.locator("body").click(position={"x": 5, "y": 5})

    # ---- 篩選 ----
    def total():
        return int(re.search(r"顯示 (\d+)／", pg.locator("#res").inner_text()).group(1))

    def rows_ok(js):
        return pg.evaluate(f"""() => [...document.querySelectorAll('#ledger .row')].every((r) => {{ const it = {L}.byId.get(r.dataset.id); return ({js}); }})""")
    n0 = total()
    pg.click('.tbtn[data-type="hackathon"]')
    ok("篩選：類型（比賽）", 0 < total() < n0 and rows_ok("it.category === 'hackathon'") and "type=hackathon" in pg.url, f"{total()} 筆")
    pg.click('.tbtn[data-type=""]')
    pg.select_option("#f-rg", "taiwan")
    ok("篩選：地區（台灣）", 0 < total() < n0 and rows_ok("(it.region || []).includes('taiwan')"), f"{total()} 筆")
    pg.select_option("#f-rg", "europe")
    ok("篩選：地區群組（歐洲含英國）", total() > 0 and rows_ok("(it.region || []).some((x) => ['europe', 'uk'].includes(x))"), f"{total()} 筆")
    pg.select_option("#f-rg", "")
    pg.select_option("#f-due", "7")
    ok("篩選：截止 7 天內", 0 < total() < n0 and rows_ok("it._days !== null && it._days <= 7"), f"{total()} 筆")
    pg.select_option("#f-due", "30")
    n30 = total()
    ok("篩選：截止 30 天內（比 7 天多）", rows_ok("it._days !== null && it._days <= 30") and n30 > 0, f"{n30} 筆")
    pg.select_option("#f-due", "none")
    ok("篩選：無截止日", total() > 0 and rows_ok("it._days === null"), f"{total()} 筆")
    pg.select_option("#f-due", "")
    pg.select_option("#f-amt", "any")
    ok("篩選：有標金額", 0 < total() < n0 and rows_ok("it._amt > 0"), f"{total()} 筆")
    pg.select_option("#f-amt", "10k")
    ok("篩選：金額 US$1 萬以上", 0 < total() and rows_ok("it._amt >= 10000"), f"{total()} 筆")
    pg.select_option("#f-amt", "")
    pg.select_option("#f-tw", "yes")
    ok("篩選：台灣可否＝可以", 0 < total() < n0 and rows_ok("it._tw === 'yes'"), f"{total()} 筆")
    pg.select_option("#f-tw", "unk")
    ok("篩選：台灣可否＝未確認", total() > 0 and rows_ok("it._tw === 'unk'"), f"{total()} 筆")
    pg.select_option("#f-tw", "no")
    n_no = total()
    ok("篩選：台灣可否＝不可（選了才看得到）", n_no > 0 and rows_ok("it._tw === 'no'") and pg.locator("#ledger .row .tw.no").count() > 0, f"{n_no} 筆")
    pg.select_option("#f-tw", "all")
    ok("篩選：台灣可否＝全部（含不可）", total() == n0 + n_no and n_no > 0, f"{total()} = {n0}+{n_no}")
    pg.select_option("#f-tw", "")
    ok("台灣不可：預設首頁與列表不顯示", total() == n0 and pg.locator("#ledger .row .tw.no").count() == 0
       and pg.evaluate(f"{L}.base().every((it) => it._tw !== 'no')"), f"{n0} 筆")
    pg.select_option("#f-sort", "due")
    ds = pg.evaluate(f"""() => [...document.querySelectorAll('#more .row')].map((r) => {{ const d = {L}.byId.get(r.dataset.id)._days; return d === null ? 9999 : d; }})""")
    ok("排序：截止最近（其他區由近到遠）", ds == sorted(ds) and len(ds) > 1, str(ds[:5]))
    pg.select_option("#f-sort", "amt")
    am = pg.evaluate(f"""() => [...document.querySelectorAll('#more .row')].map((r) => {L}.byId.get(r.dataset.id)._amt)""")
    ok("排序：金額最高（其他區由大到小）", am == sorted(am, reverse=True) and am[0] > 0, str(am[:5]))
    pg.select_option("#f-sort", "new")
    nw = pg.evaluate(f"""() => [...document.querySelectorAll('#more .row')].map((r) => {L}.byId.get(r.dataset.id).first_seen_at)""")
    ok("排序：最新收錄", nw == sorted(nw, reverse=True), str(nw[:3]))
    pg.select_option("#f-sort", "pick")

    # ---- 分類入口點了會篩 ----
    pg.click('#cats .cat[data-type="credit"]')
    ok("分類入口：點了套用類型篩選（並標示按下）", rows_ok("it.category === 'credit'") and pg.locator('.tbtn[data-type="credit"]').get_attribute("aria-pressed") == "true"
       and pg.locator('#cats .cat[data-type="credit"]').get_attribute("aria-pressed") == "true")
    pg.click('#cats .cat[data-type="credit"]')
    ok("分類入口：再點一次取消", total() == n0)

    # ---- 快速切換 pill（台灣可以／7 天內截止／免綁卡／免公司）----
    pressed = lambda q: pg.get_attribute(f'.qbtn[data-q="{q}"]', "aria-pressed") == "true"  # noqa: E731
    ok("快速 pill：四顆都在、預設都沒按下", pg.locator(".qbtn").count() == 4 and not any(pressed(q) for q in ("tw", "due7", "nocard", "nocomp")))
    pg.click('.qbtn[data-q="tw"]')
    ok("快速 pill「台灣可以」：套用 tw=yes（下拉同步、全部是可以、寫進網址）、再點取消",
       pressed("tw") and pg.input_value("#f-tw") == "yes" and "tw=yes" in pg.url and 0 < total() < n0 and rows_ok("it._tw === 'yes'"))
    pg.click('.qbtn[data-q="tw"]')
    ok("快速 pill「台灣可以」：再點一次取消", not pressed("tw") and pg.input_value("#f-tw") == "" and "tw=" not in pg.url and total() == n0)
    pg.click('.qbtn[data-q="due7"]')
    ok("快速 pill「7 天內截止」：套用 due=7（下拉同步、全部 ≤7 天）", pressed("due7") and pg.input_value("#f-due") == "7" and "due=7" in pg.url and 0 < total() < n0
       and rows_ok("it._days !== null && it._days <= 7"))
    pg.click('.qbtn[data-q="due7"]')
    pg.click('.qbtn[data-q="nocard"]')
    n_nc = total()
    NOCARD_JS = "(it.requires_card === false || (it.requires_card !== true && it.ai?.needs_card === false))"   # 只算「確定不用」；官方沒寫（未知）的不算
    ok("快速 pill「免綁卡」：只留確定不用卡的（requires_card===false 或 ai.needs_card===false）、未知不算、寫進網址 nocard=1", pressed("nocard") and "nocard=1" in pg.url and 0 < n_nc < n0
       and rows_ok(NOCARD_JS) and "只列確定" in pg.get_attribute('.qbtn[data-q="nocard"]', "title"))
    pg.click('.qbtn[data-q="nocomp"]')
    ok("快速 pill「免公司」與「免綁卡」可疊加：ai.needs_company===false（未知不算）、筆數變少", pressed("nocomp") and "nocomp=1" in pg.url and 0 < total() < n_nc
       and rows_ok(NOCARD_JS + " && it.ai?.needs_company === false") and "只列確定" in pg.get_attribute('.qbtn[data-q="nocomp"]', "title"))
    pg.reload()
    pg.wait_for_selector("body[data-ready]")
    ok("快速 pill：網址參數重新整理還在（nocard、nocomp 都按下）", pressed("nocard") and pressed("nocomp") and "?nocard=1&nocomp=1" in pg.url and pg.locator("#fcount").inner_text() == "2")
    pg.click(".adv .clear")
    ok("清除條件：快速 pill 也一併取消", not any(pressed(q) for q in ("tw", "due7", "nocard", "nocomp")) and total() == n0 and "?" not in pg.url)

    # ---- 搜尋 ----
    kw = pg.evaluate(f"""() => {{ const it = {L}.base().find((x) => x.ai?.title_zh && x.provider && /[一-鿿]/.test(x.ai.title_zh) && x.ai.title_zh.replace(/[^一-鿿]/g, '').length >= 4);
        return [it.ai.title_zh.replace(/[^一-鿿]/g, '').slice(0, 2), it.provider.split(/\\s+/)[0]]; }}""")
    expect_n = lambda terms: pg.evaluate(f"""(terms) => {{ const T = {L}.labels; return {L}.base().filter((it) => {{ const h = {L}.toTrad([it.ai?.title_zh, it.title, it.provider, it.ai?.summary_zh, it.value, (it.tags || []).join(' '),
        T.CAT[it.category]?.full, T.CAT[it.category]?.label, (it.region || []).map((r) => (T.REGION_LABEL[r] || '') + ' ' + (T.REGION_SHORT[r] || '')).join(' ')].join(' ')).toLowerCase(); return terms.every((t) => h.includes(t)); }}).length; }}""", terms)
    pg.fill("#q", kw[0])
    pg.wait_for_timeout(400)
    ok("中文搜尋：單一關鍵字（比對中文標題、重點等）", total() == expect_n([kw[0].lower()]) and total() > 0, f"{kw[0]} → {total()} 筆")
    pg.fill("#q", f"{kw[0]}  {kw[1].upper()}")
    pg.wait_for_timeout(400)
    ok("中文搜尋：兩個關鍵字（空白分隔＝AND）＋不分大小寫", total() == expect_n([kw[0].lower(), kw[1].lower()]) and 0 < total(), f"{kw[0]} {kw[1].upper()} → {total()} 筆")
    ok("搜尋寫進網址", "q=" in pg.url, pg.url[-60:])
    # 多關鍵字：全部命中的排前面；另有「部分符合」區塊，全部命中為 0 時退而顯示命中最多關鍵字的（含說明字樣）
    pg.fill("#q", f"{kw[0]} zzqq不存在")
    pg.wait_for_timeout(400)
    ok("搜尋部分符合：關鍵字之一不存在 → 完全符合 0 筆、改列部分符合並說明", total() == 0 and pg.locator("#partial").is_visible() and pg.locator("#partial .row").count() > 0
       and "找不到完全符合的，以下是部分符合" in pg.locator("#partial").inner_text() and not pg.locator("#empty-all").is_visible(), pg.locator("#res").inner_text())
    ok("搜尋部分符合：每一筆至少命中一個關鍵字", pg.evaluate(f"""() => [...document.querySelectorAll('#partial .row')].every((r) => {L}.byId.get(r.dataset.id)._hay.includes({json.dumps(kw[0].lower())}))"""))
    pg.fill("#q", f"{kw[0]} {kw[1]} zzqq")
    pg.wait_for_timeout(400)
    h3 = pg.evaluate("""() => [...document.querySelectorAll('#partial .row')].slice(0, 8).map((r) => window.__ledger.byId.get(r.dataset.id)._qh)""")
    ok("搜尋部分符合：命中關鍵字多的排前面（依命中數由多到少）", len(h3) > 0 and h3 == sorted(h3, reverse=True) and h3[0] >= 2, str(h3))
    pg.fill("#q", "gemini 免費額度")
    pg.wait_for_timeout(400)
    ttl = pg.evaluate("() => [...document.querySelectorAll('#ledger .row .ttl a')].map((a) => a.textContent)")
    ok("搜尋「gemini 免費額度」：Google Gemini API 免費方案找得到（部分符合也列出）", any("Gemini API" in t for t in ttl), str(ttl[:5]))
    pg.fill("#q", "免费")
    pg.wait_for_timeout(400)
    n_s, = [total()]
    pg.fill("#q", "免費")
    pg.wait_for_timeout(400)
    ok("搜尋簡繁統一：「免费」與「免費」結果數相同（且 > 0）", n_s == total() > 0, f"免费 {n_s} / 免費 {total()}")
    pg.fill("#q", "比賽")
    pg.wait_for_timeout(400)
    ok("搜尋比對類型中文名：「比賽」> 0", total() > 0, f"{total()} 筆")
    pg.fill("#q", "台灣")
    pg.wait_for_timeout(400)
    n_tw_rg = pg.evaluate(f"{L}.base().filter((it) => (it.region || []).includes('taiwan')).length")
    ok("搜尋比對地區中文名：「台灣」結果數 ≥ 地區為台灣的有效筆數", total() >= n_tw_rg > 0, f"{total()} ≥ {n_tw_rg}")
    pg.fill("#q", "zzqq不存在的關鍵字")
    pg.wait_for_timeout(400)
    ok("篩到空：顯示空狀態與「清除篩選」", pg.locator("#empty-all").is_visible() and pg.locator("#empty-all [data-reset]").is_visible() and pg.locator("#ledger .row").count() == 0)
    pg.click("#empty-all [data-reset]")
    ok("清除篩選：回到全部、搜尋框清空、網址乾淨", total() == n0 and pg.input_value("#q") == "" and "?" not in pg.url)

    # ---- 網址狀態：重新整理還在 ----
    pg.select_option("#f-rg", "taiwan")
    pg.select_option("#f-due", "30")
    pg.fill("#q", "ai")
    pg.wait_for_timeout(400)
    n_f = total()
    qs = pg.evaluate("location.search")
    pg.reload()
    pg.wait_for_selector("body[data-ready]")
    ok("篩選寫進網址、重新整理還在", all(w in qs for w in ("rg=taiwan", "due=30", "q=ai")) and pg.input_value("#f-rg") == "taiwan"
       and pg.input_value("#f-due") == "30" and pg.input_value("#q") == "ai" and total() == n_f and pg.locator(".fld select.set").count() == 2, qs)
    pg.screenshot(path=str(SHOTS / "ledger-filter.png"))
    pg.goto(url)
    pg.wait_for_selector("body[data-ready]")

    # ---- 深連結 #<id> ----
    deep = pg.evaluate(f"""() => {{ const L = {L}.compute(); return [L.more[75].id, {L}.items.find((it) => it.status === 'gone')?.id, {L}.items.find((it) => it._live && it._tw === 'no')?.id]; }}""")
    pg.goto(url + "#" + quote(deep[0], safe=""))
    pg.wait_for_selector("body[data-ready]")
    pg.wait_for_selector(f'#ledger .row.open')
    r = pg.locator("#ledger .row.open")
    box = r.bounding_box()
    ok("深連結 #<id>：自動展開、捲到可視範圍、閃一下（排在分頁之後也找得到）", r.count() == 1 and r.get_attribute("data-id") == deep[0]
       and 0 <= box["y"] < 500 and "hit" in r.get_attribute("class") and r.locator(".detail").is_visible(), f"y={box['y']:.0f}")
    pg.goto(url + "#" + quote(deep[2], safe=""))
    pg.wait_for_selector("#ledger .row.open")
    ok("深連結：台灣不可的項目也能打開（自動放寬台灣可否篩選）", pg.locator("#ledger .row.open").evaluate_all("rs => rs.map((r) => r.dataset.id)").count(deep[2]) == 1
       and pg.locator("#ledger .row.open .line .tw.no").count() >= 1)
    pg.goto(url + "#" + quote(deep[1], safe=""))
    pg.wait_for_selector("body[data-ready]")
    ok("深連結：已消失的項目 → 「這筆已下架或過期」", "這筆已下架或過期" in pg.locator("#notice-slot").inner_text() and deep[1] not in pg.locator("#ledger .row").evaluate_all("rs => rs.map((r) => r.dataset.id)"))
    pg.goto(url + "#nope%2Fnot-exist")
    pg.wait_for_selector("body[data-ready]")
    ok("深連結：完全找不到的 id → 「找不到這筆，可能已移除」（和已下架的提示分開）",
       "找不到這筆，可能已移除" in pg.locator("#notice-slot").inner_text() and "已下架" not in pg.locator("#notice-slot").inner_text())
    pg.goto(url)
    pg.wait_for_selector("body[data-ready]")
    pg.focus(".skip")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(200)
    ok("skip link「跳到今日精選」：不會當成項目 id（沒有下架／找不到提示）、網址是 #featured", pg.locator("#notice-slot").inner_text().strip() == "" and pg.evaluate("location.hash") == "#featured")
    relax = pg.evaluate(f"""() => [{L}.items.find((it) => it._live && it._tw !== 'no' && it.category === 'hackathon')?.id, {L}.items.find((it) => it._live && it._tw !== 'no' && it.category === 'credit')?.id]""")
    pg.goto(url + "?type=credit#" + quote(relax[0], safe=""))
    pg.wait_for_selector("#ledger .row.open")
    ok("深連結放寬篩選：?type=credit 開比賽項目 → 畫面清成全部、網址同步（沒有 type=、保留 #id）",
       pg.evaluate(f"{L}.S.type") == "" and "type=" not in pg.evaluate("location.search") and pg.evaluate("decodeURIComponent(location.hash.slice(1))") == relax[0]
       and pg.locator('.tbtn[data-type=""]').get_attribute("aria-pressed") == "true", pg.url[-80:])
    pg.goto(url + "?type=credit#" + quote(relax[1], safe=""))
    pg.wait_for_selector("#ledger .row.open")
    ok("深連結沒放寬：?type=credit 開額度項目 → 篩選與網址維持", pg.evaluate(f"{L}.S.type") == "credit" and "type=credit" in pg.evaluate("location.search"))
    pg.goto(url)
    pg.wait_for_selector("body[data-ready]")
    pg.click('#due .dg a >> nth=0')
    ok("側欄即將截止：點了展開該筆", pg.locator("#ledger .row.open").count() == 1)

    # ---- 截止與過期用看的人當天日期（Asia/Taipei），取 max(meta.today, 瀏覽器日期) ----
    for when, label in (("2030-01-01T12:00:00+08:00", "遠在 meta.today 之後"), ("2020-01-01T12:00:00+08:00", "早於 meta.today")):
        ck = ctx.new_page()
        ck.clock.set_fixed_time(when)
        ck.goto(url)
        ck.wait_for_selector("body[data-ready]")
        r = ck.evaluate(f"""() => ({{ today: {L}.today(), meta: {L}.meta.today, expired: {L}.base().filter((it) => it.claim_deadline && it.claim_deadline.slice(0, 10) < {L}.today()).length,
            due: document.querySelectorAll('#due .dg a').length, base: {L}.base().length }})""")
        if when.startswith("2030"):
            ok(f"看的人日期 {label}：用瀏覽器的台灣當地日期、已過期的不顯示（列表與側欄）", r["today"] == "2030-01-01" and r["expired"] == 0 and r["due"] == 0 and r["base"] > 0, str(r))
        else:
            ok(f"看的人日期 {label}：不倒退，仍用 meta.today", r["today"] == r["meta"] and r["base"] > 0, str(r))
        ck.close()

    # ---- 回報有誤 ----
    FORM = {"siteName": "AI 情報儀表板", "siteUrl": "https://example.test/base", "reportForm": {"url": "https://docs.google.com/forms/d/e/FAKEFORM/viewform",
            "entries": {"id": "entry.111", "title": "entry.222", "link": "entry.333"}}, "cfBeaconToken": ""}
    pg.route("**/site.json", lambda rt: rt.fulfill(status=200, content_type="application/json", body=json.dumps(FORM)))
    pg.goto(url)
    pg.wait_for_selector("body[data-ready]")
    pg.locator("#featured .row").nth(1).locator(".line").click(position={"x": 400, "y": 10})
    info = pg.evaluate(f"""() => {{ const r = document.querySelectorAll('#featured .row')[1]; const it = {L}.byId.get(r.dataset.id);
        const a = r.querySelector('a[data-report]'); return {{ href: a.getAttribute('href'), target: a.target, id: it.id, title: {L}.titleOf(it), share: {L}.shareUrl(it) }}; }}""")
    exp_href = (FORM["reportForm"]["url"] + "?usp=pp_url&entry.111=" + quote(info["id"], safe="") + "&entry.222=" + quote(info["title"], safe="")
                + "&entry.333=" + quote(info["share"], safe=""))
    ok("回報有誤：有表單網址時 → 預填 id／標題／分享網址、新分頁", info["href"] == exp_href and info["target"] == "_blank", info["href"][:140])
    ok("分享網址：沒有 slug（本機版）→ siteUrl 加 #id（補上結尾斜線）", info["share"] == "https://example.test/base/#" + quote(info["id"], safe="") and "i/" not in info["share"], info["share"])
    FORM["reportForm"]["entries"]["link"] = ""
    pg.unroute("**/site.json")
    pg.route("**/site.json", lambda rt: rt.fulfill(status=200, content_type="application/json", body=json.dumps(FORM)))
    pg.reload(); pg.wait_for_selector("body[data-ready]")
    pg.locator("#featured .row").nth(1).locator(".line").click(position={"x": 400, "y": 10})
    h2 = pg.locator("#featured .row").nth(1).locator("a[data-report]").get_attribute("href")
    ok("回報有誤：entries 某欄為空 → 略過該參數", "entry.333" not in h2 and "entry.111=" in h2 and "entry.222=" in h2, h2[-80:])
    FORM["reportForm"]["url"] = ""
    pg.unroute("**/site.json")
    pg.route("**/site.json", lambda rt: rt.fulfill(status=200, content_type="application/json", body=json.dumps(FORM)))
    pg.reload(); pg.wait_for_selector("body[data-ready]")
    pg.locator("#featured .row").nth(1).locator(".line").click(position={"x": 400, "y": 10})
    h3 = pg.locator("#featured .row").nth(1).locator("a[data-report]").get_attribute("href")
    ok("回報有誤：表單 url 為空 → 退回 GitHub issue 預填", h3.startswith("https://github.com/naive000/ai-free-map/issues/new?title=") and "body=" in h3, h3[:100])
    pg.unroute("**/site.json")
    pg.route("**/site.json", lambda rt: rt.fulfill(status=404, body="{}"))
    pg.reload(); pg.wait_for_selector("body[data-ready]")
    ok("site.json 讀不到 → 用預設值（分享網址仍是 https://naive000.github.io/ai-free-map/）", pg.evaluate(f"{L}.site.siteUrl") == "https://naive000.github.io/ai-free-map/")
    pg.unroute("**/site.json")

    # ---- 複製連結與分享 ----
    pg.goto(url)
    pg.wait_for_selector("body[data-ready]")
    rw = pg.locator("#featured .row").nth(3)
    rw.locator(".line").click(position={"x": 400, "y": 10})
    rid, want = pg.evaluate(f"""() => {{ const r = document.querySelectorAll('#featured .row')[3]; return [r.dataset.id, {L}.shareUrl({L}.byId.get(r.dataset.id))]; }}""")
    rw.locator("[data-copy]").click()
    clip = pg.evaluate("navigator.clipboard.readText()")
    ok("複製連結：剪貼簿是分享網址（本機版＝siteUrl#id）", clip == want and clip.endswith("#" + quote(rid, safe="")) and "已複製" in rw.locator("[data-copy]").inner_text(), clip[:90])
    pg.evaluate("() => { window.__shared = null; navigator.share = (d) => { window.__shared = d; return Promise.resolve(); }; }")
    rw.locator("[data-share]").click()
    sh = pg.evaluate("window.__shared")
    ok("分享：支援 navigator.share 時用它（帶標題與分享網址）", sh and sh["url"] == want and "AI 情報儀表板" in sh["title"], str(sh)[:100])
    pg.evaluate("() => { navigator.share = undefined; navigator.clipboard.writeText('x'); }")
    rw.locator("[data-share]").click()
    pg.wait_for_timeout(200)
    ok("分享：不支援 navigator.share 時改複製連結", pg.evaluate("navigator.clipboard.readText()") == want)

    # ---- 深淺色 ----
    ok("深淺色：跟隨系統（dark 情境預設是深色）", pg.evaluate("document.documentElement.hasAttribute('data-dark')") and pg.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(19, 19, 19)")
    low_dark, bad_dark = contrast_report(pg, ok, "深色")
    pressed_pill_contrast(pg, ok, "深色")
    pg.locator("#featured .row").nth(2).locator(".line").click(position={"x": 400, "y": 10})
    for cls in ("mint", "yellow", "pink", "bone", "coral", "sky"):   # 頭條磚可能是任何一色
        pg.evaluate("c => { const r = document.querySelector('#featured .row.lead'); r.className = r.className.replace(/c-\\w+/, 'c-' + c); }", cls)
        rep = pg.evaluate(CONTRAST_JS, [".row.lead .ttl a", ".row.lead .sum", ".row.lead .tile", ".row.lead .twl", ".row.lead .due", ".row.lead .val", ".row.lead .stamp", ".row.lead .rq"])
        bad = [r for r in rep if not r.get("missing") and r["ratio"] < 4.5]
        ok(f"對比度（深色）：頭條磚 c-{cls} 上的字都 ≥ 4.5:1", not bad, str(bad)[:200])
    pg.reload(); pg.wait_for_selector("body[data-ready]")
    pg.locator("#featured .row").nth(2).locator(".line").click(position={"x": 400, "y": 10})
    pg.locator("#theme").click()
    ok("深淺色：切換鈕改成淺色並記在 localStorage", pg.evaluate("document.documentElement.dataset.theme") == "light" and pg.evaluate("localStorage.getItem('aic-theme')") == "light"
       and not pg.evaluate("document.documentElement.hasAttribute('data-dark')") and pg.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(243, 241, 234)")
    pg.locator("#featured .row").nth(2).locator(".line").click(position={"x": 400, "y": 10}) if not pg.locator("#featured .row").nth(2).locator(".detail").is_visible() else None
    pg.screenshot(path=str(SHOTS / "ledger-desktop-light.png"))
    low_light, bad_light = contrast_report(pg, ok, "淺色")
    pressed_pill_contrast(pg, ok, "淺色")
    for cls in ("mint", "yellow", "pink", "bone", "coral", "sky"):
        pg.evaluate("c => { const r = document.querySelector('#featured .row.lead'); r.className = r.className.replace(/c-\\w+/, 'c-' + c); }", cls)
        rep = pg.evaluate(CONTRAST_JS, [".row.lead .ttl a", ".row.lead .sum", ".row.lead .tile", ".row.lead .twl", ".row.lead .due", ".row.lead .val", ".row.lead .stamp", ".row.lead .rq"])
        bad = [r for r in rep if not r.get("missing") and r["ratio"] < 4.5]
        ok(f"對比度（淺色）：頭條磚 c-{cls} 上的字都 ≥ 4.5:1", not bad, str(bad)[:200])
    pg.reload(); pg.wait_for_selector("body[data-ready]")
    ok("深淺色：重新整理後記住淺色", pg.evaluate("document.documentElement.dataset.theme") == "light" and pg.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(243, 241, 234)")
    print(f"    （對比度最低：深色 {low_dark}、淺色 {low_light}）")
    pg.evaluate("localStorage.clear()")
    errors = [e for e in errors if "status of 404" not in e]   # 上面刻意把 site.json 回 404 測預設值，那一則 console 訊息是預期的
    ok("帳本：桌面沒有 JS／console 錯誤", not errors, "; ".join(errors[:3]))
    ctx.close()

    # 淺色系統情境：不設 localStorage → 跟系統
    c2 = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light")
    p2 = c2.new_page()
    p2.goto(url)
    p2.wait_for_selector("body[data-ready]")
    ok("深淺色：跟隨系統（light 情境預設是淺色）", not p2.evaluate("document.documentElement.hasAttribute('data-dark')"))
    c2.close()

    # ===== 手機 390×844 =====
    for scheme in ("light", "dark"):
        mc = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, color_scheme=scheme)
        m = mc.new_page()
        merr = []
        m.on("pageerror", lambda e: merr.append(str(e)))
        m.goto(url)
        m.wait_for_selector("body[data-ready]")
        m.wait_for_selector("body[data-sig-ready]")
        sw = m.evaluate("document.documentElement.scrollWidth")
        ok(f"手機 390（{scheme}）：無橫向捲動", sw <= 390, f"scrollWidth={sw}")
        lead = m.evaluate("() => { const r = document.querySelector('#featured .row .line').getBoundingClientRect(); return { top: Math.round(r.top), bottom: Math.round(r.bottom) }; }")
        ok(f"手機 390×844（{scheme}）：今日精選第一筆（頭條列）top 與 bottom 都在首屏 844 以內", 0 < lead["top"] and lead["bottom"] <= 844, str(lead))
        if scheme == "light":
            hb = m.locator("#howbtn").bounding_box()
            ok("手機 390：圖例預設收起、「怎麼看？」鈕 ≥ 44px，點開才看到圖例", hb["height"] >= 44 and hb["width"] >= 44 and not m.locator(".legend").is_visible()
               and m.locator("#howbtn").get_attribute("aria-expanded") == "false")
            ty = m.evaluate("() => { const t = document.querySelector('.pills'); return { ov: getComputedStyle(t).overflowX, sc: t.scrollWidth > t.clientWidth, fade: getComputedStyle(t.closest('.filter-row'), '::after').content }; }")
            ok("手機 390：類型 pill＋快速 pill 合成一列水平捲動容器（overflow-x:auto、右緣淡出提示）且不造成整頁橫向捲動", ty["ov"] == "auto" and ty["sc"] and ty["fade"] != "none" and m.evaluate("document.documentElement.scrollWidth") <= 390, str(ty))
        m.screenshot(path=str(SHOTS / ("ledger-mobile.png" if scheme == "light" else "ledger-mobile-dark.png")))
        if scheme == "light":
            m.click("#howbtn")
            ok("手機 390：按「怎麼看？」展開圖例（aria-expanded=true）", m.locator(".legend").is_visible() and m.locator("#howbtn").get_attribute("aria-expanded") == "true")
            m.click("#howbtn")
        cut = m.evaluate("""() => [...document.querySelectorAll('#ledger .row .sum, #ledger .row .meta .val')].map((e) => { const cs = getComputedStyle(e);
            return { bad: e.scrollHeight > e.clientHeight + 1 || cs.textOverflow === 'ellipsis' || (cs.webkitLineClamp && cs.webkitLineClamp !== 'none') || cs.display === 'none' || (cs.overflow !== 'visible' && e.scrollWidth > e.clientWidth + 1),
                     t: e.textContent.slice(0, 20) }; })""")
        n_sum = m.locator("#ledger .row .sum").count()
        ok(f"手機 390（{scheme}）：一句話重點與價值完整可讀（不截斷、沒有省略號／line-clamp）", n_sum > 20 and not [c for c in cut if c["bad"]], f"{n_sum} 則重點，被截斷：{[c['t'] for c in cut if c['bad']][:3]}")
        if scheme == "dark":
            tt = m.evaluate("""() => { const sel = ['.xp', '.tbtn', '.cat', '.qbtn', '.fopen', '.theme', '.dg a', '.sig a', '#q', '.more-wrap .btn', '#ledger .row .line', '.foot .toolink'];
                const bad = []; let n = 0;
                for (const s of sel) for (const e of document.querySelectorAll(s)) { if (!e.offsetParent) continue; const r = e.getBoundingClientRect(); n++;
                    if (r.height < 43.5 || (['.xp', '.fopen', '.theme', '.cat', '.tbtn', '.qbtn'].includes(s) && r.width < 43.5)) bad.push(s + ' ' + Math.round(r.width) + 'x' + Math.round(r.height)); }
                return { n, bad: bad.slice(0, 5), nbad: bad.length }; }""")
            ok("手機 390：觸控目標（展開鈕、類型鈕、分類、側欄連結、搜尋、整列）≥ 44px", tt["n"] > 40 and tt["nbad"] == 0, str(tt))
            m.locator("#featured .row").nth(1).locator(".line").click(position={"x": 100, "y": 10})
            tt2 = m.evaluate("""() => [...document.querySelectorAll('.row.open .btn')].map((e) => Math.round(e.getBoundingClientRect().height))""")
            ok("手機 390：展開後四個按鈕 ≥ 44px 高、仍無橫向捲動", len(tt2) == 4 and min(tt2) >= 44 and m.evaluate("document.documentElement.scrollWidth") <= 390, str(tt2))
            m.click("#fopen")
            m.wait_for_timeout(400)
            sel_h = m.evaluate("""() => [...document.querySelectorAll('#adv select, #adv .clear, #adv .done')].map((e) => Math.round(e.getBoundingClientRect().height))""")
            ok("手機 390：篩選抽屜打開、下拉與按鈕 ≥ 44px", m.evaluate("document.body.classList.contains('drawer')") and sel_h and min(sel_h) >= 44, str(sel_h))
            m.screenshot(path=str(SHOTS / "ledger-mobile-drawer.png"))
            m.select_option("#f-due", "30")
            m.click("#adv .done")
            ok("手機 390：抽屜選截止 30 天 → 看結果收合、篩選數徽章", not m.evaluate("document.body.classList.contains('drawer')") and m.locator("#fcount").inner_text() == "1")
            m.select_option("#f-due", "")
        if scheme == "light":
            order = m.evaluate("[...document.querySelectorAll('.grp, #due, #cats, #signals')].filter((e) => e.offsetParent).sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top).map((e) => e.id)")
            ok("手機 390：側欄拆開插回清單（精選→即將截止→本週新增→其他→分類→AI 動態）", order == ["featured", "due", "new", "more", "cats", "signals"], str(order))
        ok(f"手機 390（{scheme}）：沒有 JS 錯誤", not merr, "; ".join(merr[:2]))
        mc.close()

    # ===== 即將截止側欄：各寬度都不溢出、長標題以省略號收尾 =====
    over, ell = {}, 0
    for w in (1440, 1100, 768, 390):
        oc = b.new_context(viewport={"width": w, "height": 900}, **({"is_mobile": True, "has_touch": True} if w == 390 else {}))
        op = oc.new_page()
        op.goto(url)
        op.wait_for_selector("body[data-ready]")
        r = op.evaluate("""() => { const d = document.getElementById('due').getBoundingClientRect().right;
            const a = [...document.querySelectorAll('#due .dg a')].map((x) => x.getBoundingClientRect().right - d);
            return { n: a.length, max: Math.max(...a), sw: document.body.scrollWidth, ell: [...document.querySelectorAll('#due .dt')].filter((e) => e.scrollWidth > e.clientWidth).length }; }""")
        over[w] = r
        ell += r["ell"]
        oc.close()
    ok("即將截止側欄：1440／1100／768／390 寬，#due .dg a 的右緣都 ≤ #due 右緣＋1", all(r["n"] > 0 and r["max"] <= 1 for r in over.values()), str(over))
    ok("即將截止側欄：手機 390 下 body.scrollWidth ≤ 390、長標題真的以省略號收尾（.dt 有被截）", over[390]["sw"] <= 390 and ell > 0, f"sw={over[390]['sw']} 被截 {ell} 個")

    # ===== 載入骨架：資料慢的時候先出骨架、不擋首屏 =====
    sc = b.new_context(viewport={"width": 1440, "height": 900})
    sp = sc.new_page()
    def slow(rt):
        sp.wait_for_timeout(1200)
        rt.continue_()
    sp.route("**/api/data", slow)
    sp.goto(url, wait_until="commit")
    sp.wait_for_selector(".sk-row", timeout=3000)
    ok("載入中先顯示骨架（資料還沒到）", sp.locator(".sk-row").count() > 0 and sp.locator("#ledger .row").count() == 0 and "載入中" in sp.locator("#res").inner_text())
    sp.wait_for_selector("body[data-ready]", timeout=10000)
    ok("資料到了之後骨架換成列", sp.locator("#ledger .row").count() > 0 and sp.locator(".sk-row").count() == 0)
    sc.close()


# 金額解析單元測試：(item, 期望)；期望 None＝不算金額，或 (幣別, 外幣金額)，換成美元用頁面上的 __ledger.FX
AMOUNT_CASES = [
    ({"value": "$594 monthly"}, None),                                   # monthly 不是獎金；不能把 m 當百萬
    ({"value": "$100 more"}, ("USD", 100)),                              # more 的 m 不是單位
    ({"value": "under $10M raised"}, None),                              # 資格門檻
    ({"value": "NT$ 45,000 (月薪)"}, None),
    ({"value": "NT$ 45,000 - 55,000 (月薪)"}, None),
    ({"value": "NT$ 220 - 220 (時薪)"}, None),
    ({"value": "NT$10 萬"}, ("TWD", 100000)),                            # 「萬」要認，且是新台幣不是美元
    ({"value": "訓練費最高補助 NT$10 萬，學員先自付 NT$1 萬"}, ("TWD", 100000)),
    ({"value": "總獎金 NT$32.7 萬"}, ("TWD", 327000)),
    ({"value": "$1,000 credits"}, ("USD", 1000)),
    ({"value": "$10K upon acceptance"}, ("USD", 10000)),
    ({"value": "最高 US$ 2,500"}, ("USD", 2500)),
    ({"value": "每案 €1.5M，總預算 €3M"}, ("EUR", 1.5e6)),                # 總預算不算
    ({"value": "每案 £100,000–£500,000"}, ("GBP", 500000)),
    ({"value": "RMB 15 API voucher for new users"}, ("CNY", 15)),
    ({"value": "10元体验金"}, ("CNY", 10)),
    ({"value": "₹100 in free credits"}, ("INR", 100)),
    ({"value": "₩1,000,000 지원"}, ("KRW", 1000000)),
    ({"value": "¥50,000 (JPY) grant"}, ("JPY", 50000)),
    ({"value": "$5 million in credits"}, ("USD", 5e6)),
    ({"value": "Full Team plan at $12 per seat per month for up to 20 seats"}, None),
    ({"value": "Students get $20/month of v0 credits for 1 year"}, None),
    ({"value": "Discounted rate of $0.25 per hour"}, None),
    ({"value": "Max yearly $124.80 for the first year, then $178.80 a year"}, None),
    ({"value": "waived for three years, up to €1 million in revenue"}, None),
    ({"value": "Payment fees waived on the first USD 25,000,000 processed"}, None),
    # ---- F2 第二輪複審（B-4／B-11）：真實資料裡誤判過的「規模、門檻、總獎池」不是可領金額 ----
    ({"value": "Payment or FX fees waived on the first USD 25,000,000 processed or the first USD 10,000,000 in foreign exchange."}, None),   # Airwallex
    ({"value": "First USD 3 million in billed revenue is free"}, None),                                  # Solvimon
    ({"value": "Chargebee Billing completely free until $1 million in cumulative billing"}, None),
    ({"value": "Factory credits for open-source maintainers, from a total pool of up to $1 million"}, None),   # 總獎池：單一參加者領不到
    ({"value": "50,000 point sign up bonus after depositing $100,000 into a Brex business account"}, None),
    ({"value": "First year free with full subscription-management access for up to $100,000 in processed transactions"}, None),   # Myfundbox
    ({"value": "50% off Dash0 list price in year one, applied to a maximum of $100,000 in first-year spend."}, None),
    ({"value": "Payment processing fees waived on the next EUR 75,000 in payment volume."}, None),        # Mollie
    ({"value": "Free for startups with $5M+ revenue"}, None),
    ({"value": "$1M prize pool"}, None),
    ({"value": "營收 NT$500 萬以上的公司"}, None),
    ({"value": "NT$500 萬營收以下"}, None),
    ({"value": "年營收達 US$5M"}, None),
    ({"value": "交易額 NT$300 萬"}, None),
    ({"value": "儲值滿 NT$1,000 送 NT$300"}, ("TWD", 300)),                                              # 門檻不算、贈送的才算
    ({"value": "消費滿 $50 現折 $5"}, ("USD", 5)),
    ({"value": "募資 US$2M 以下的新創"}, None),
    ({"value": "Referrer and new user each get a random $5-$500 RunPod credit after $10 spend."}, ("USD", 500)),
    # 不能誤殺：金額是可領的東西，後面雖然有 revenue／spend／funding 字眼，但中間隔著 credits／for／with／when 這類分界
    ({"value": "Up to $100,000 in credits for startups with revenue under $1M"}, ("USD", 100000)),
    ({"value": "$200 credit when you spend $500"}, ("USD", 200)),
    ({"value": "Up to $150,000 in credits for VC-funded startups"}, ("USD", 150000)),
    ({"value": "Up to $350K in credits for 1 year"}, ("USD", 350000)),
    ({"value": "每案 €1M，總獎金 €5M"}, ("EUR", 5e6)),
    # B-11：簡體與人民幣
    ({"value": "最高 100万元人民币", "region": ["taiwan"]}, ("CNY", 1e6)),                              # 元人民币：不因 region=taiwan 當新台幣
    ({"value": "5000 元人民幣", "region": ["taiwan"]}, ("CNY", 5000)),
    ({"value": "人民币 200 元代金券"}, ("CNY", 200)),
    ({"value": "新台币 3 万元"}, ("TWD", 30000)),
    ({"value": "总奖金 10亿人民币"}, ("CNY", 1e9)),
    ({"value": "奖金 5万美元"}, ("USD", 50000)),
    ({"value": "最高 100万元", "region": ["taiwan"]}, ("TWD", 1e6)),                                     # 單寫「元」：台灣項目仍當新台幣
    ({"value": "500万Tokens"}, None),                                    # 沒有幣別
    ({"value": "3000 积分"}, None),
    ({"value": "每月最高補助 NT$ 3,000"}, None),
    ({"value": "新台幣 3 萬元"}, ("TWD", 30000)),
    ({"value": "1000元", "region": ["taiwan"]}, ("TWD", 1000)),           # 單寫「元」：台灣項目當新台幣
    ({"value": "$1", "prize_usd": 5000}, ("USD", 5000)),                 # prize_usd 優先
    ({"value": ""}, None),
    ({"value": None}, None),
]


def ledger_f2_checks(b, url, ok):
    """F2 審查修正的前端驗收：金額解析、免綁卡／免公司語意、長期／未標示、價值欄、簡繁、限學生、手機首屏與頁首、圖例、本週新增合併類似項目。"""
    import re
    from urllib.parse import quote
    L = "window.__ledger"
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light")
    pg = ctx.new_page()

    def fresh(page, tail):   # 先離開再進來，確保是一次全新載入（只換 hash 不會重載頁面）
        page.goto("about:blank")
        page.goto(url + tail)
        page.wait_for_selector("body[data-full]")
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(url)
    pg.wait_for_selector("body[data-ready]", timeout=10000)
    pg.wait_for_selector("body[data-full]", timeout=10000)

    # ---- 1. 金額解析 ----
    fx = pg.evaluate(f"{L}.FX")
    bad = []
    for it, exp in AMOUNT_CASES:
        got = pg.evaluate(f"(it) => {L}.amountOf(it)", it)
        want = None if exp is None else exp[1] * fx[exp[0]]
        if not ((got is None and want is None) or (got is not None and want is not None and abs(got - want) <= max(1e-6, want * 1e-9))):
            bad.append((it.get("value"), got, want))
    ok(f"金額解析：{len(AMOUNT_CASES)} 個案例（monthly／more／under／月薪／萬／六種幣別／總預算／資格門檻／prize_usd 優先）都對", not bad, str(bad[:3]))
    wage = pg.evaluate(f"""() => {{ const L = {L}; const w = L.items.filter((it) => !(it.prize_usd > 0) && /月薪|時薪/.test(it.value || '')); return [w.length, w.filter((it) => it._amt !== null).length]; }}""")
    ok("金額解析：資料裡的月薪、時薪項目（value 寫月薪／時薪）_amt 都是 null，不會進「有標金額」", wage[1] == 0, f"月薪／時薪 {wage[0]} 筆、誤算 {wage[1]} 筆")
    pg.select_option("#f-sort", "amt")
    am = pg.evaluate(f"() => {L}.compute().more.map((it) => it._amt || 0)")   # 整個「其他」區（不只畫出來的前 50 筆）
    ok("金額最高排序：由大到小，沒有金額的在最後", am == sorted(am, reverse=True) and am[0] > 0 and am[-1] == 0, str(am[:4]))
    pg.select_option("#f-sort", "pick")

    # ---- 3. 沒截止日：長期／未標示 ----
    pg.select_option("#f-due", "none")
    lab = pg.evaluate(f"""() => [...document.querySelectorAll('#ledger .row')].map((r) => {{ const it = {L}.byId.get(r.dataset.id);
        return [it.category, r.querySelector('.due').textContent.trim(), {L}.ongoing(it)]; }})""")
    kinds = {t for _, t, _ in lab}
    ok("沒截止日：只有「長期」「未標示」兩種字，且「長期」＝資料明確是常態方案（credit／startup／checkin、有 validity、寫永久）",
       kinds <= {"長期", "未標示"} and all((t == "長期") == o for _, t, o in lab) and "長期" in kinds and "未標示" in kinds
       and all(c != "hackathon" or t == "未標示" for c, t, _ in lab), str({(c, t) for c, t, _ in lab}))
    mm = pg.evaluate("""() => { const bad = []; for (const row of [...document.querySelectorAll('#ledger .row')].slice(0, 120)) {
        const d = row.querySelector('.due').textContent.trim(); if (!row.classList.contains('open')) row.querySelector('.xp').click();
        const dd = [...row.querySelectorAll('.facts div')].find((x) => x.querySelector('dt').textContent === '截止').textContent;
        if (d === '長期' ? !dd.includes('長期') : !dd.includes('未標示')) bad.push([d, dd]); } return bad; }""")
    ok("列表與展開一致：列內寫「長期」展開也寫長期、寫「未標示」展開也寫未標示", not mm, str(mm[:2]))
    pg.select_option("#f-due", "")
    og = pg.evaluate(f"""() => {{ const L = {L}; const o = (category, title, value, extra) => L.ongoing(Object.assign({{ category, title, value, ai: null }}, extra || {{}}));
        return {{
          std: o('credit', 'Acme Cloud Credits', '$1,000 credits'),
          limited: [o('credit', 'Acme Limited Time Offer', '$1,000 credits'), o('startup', 'Acme Startups', 'Limited time: $5,000 credits'), o('credit', '某某雲 限時免費額度', ''), o('credit', '某某雲 限免活動', ''),
                    o('startup', 'Acme', 'applications paused until further notice'), o('credit', '某某 期間限定方案', ''), o('startup', '某某新創方案（暫停受理）', '')],
          perm: [o('grant', '某補助', '常態受理'), o('deal', '某折扣', '常年受理，隨時申請'), o('grant', 'Acme grant', 'Applications reviewed on a rolling basis'), o('deal', 'Acme', 'Rolling applications')],
          notPerm: [o('grant', '某補助', ''), o('deal', 'Acme deal', '50% off for 12 months'), o('hackathon', 'Hack', '常態受理'), o('deal', 'Acme', 'Free rolling-week allowance'), o('grant', 'Acme', 'Rolling 12 months of support')],
        }}; }}""")
    ok("長期／未標示（B-9）：credit／startup 的標題或 value 寫 Limited Time、限時、限免、期間限定、applications paused、暫停 → 不是長期（顯示「未標示」）；一般 credit 仍是長期",
       og["std"] is True and not any(og["limited"]), str(og))
    ok("長期／未標示（B-9）：「常態受理」「常年受理」「隨時申請」「rolling」→ 長期；沒寫的補助／折扣、賽事仍是未標示",
       all(og["perm"]) and not any(og["notPerm"]), str(og))

    # ---- 4／5. 價值欄：兩行、title 全文、簡→繁 ----
    pg.goto(url + "?q=" + quote("訓練費"))
    pg.wait_for_selector("body[data-full]")
    v = pg.evaluate("""() => { const e = document.querySelector('#ledger .row:not(.lead) .val'); const cs = getComputedStyle(e);
        return { t: e.textContent, title: e.title, clamp: cs.webkitLineClamp, vis: e.scrollHeight <= e.clientHeight + 1, lines: Math.round(e.getBoundingClientRect().height / parseFloat(cs.lineHeight)) }; }""")
    ok("價值欄（桌機）：最多兩行、title 有全文；「訓練費最高補助 NT$10 萬，學員先自付 NT$1 萬」在列內完整看得到限制",
       v["clamp"] == "2" and v["lines"] <= 2 and "學員先自付" in v["title"] and "學員先自付" in v["t"] and v["vis"], str(v))
    tr = pg.evaluate(f"""() => {{ const L = {L}; const it = L.items.find((x) => x._live && /[积额费级]/.test(x.value || '')); return it ? [it.id, it.value] : null; }}""")
    if tr:
        fresh(pg, "#" + quote(tr[0]))
        pg.wait_for_selector("#ledger .row.open")
        shown = pg.evaluate("() => [document.querySelector('.row.open .val').textContent, [...document.querySelectorAll('.row.open .facts div')].find((x) => x.querySelector('dt').textContent === '價值').querySelector('dd').textContent]")
        ok("價值欄：簡體 value 顯示時轉成繁體（列內與展開都是；資料本身不改）", not re.search("[积额费级]", "".join(shown)) and pg.evaluate(f"{L}.byId.get(decodeURIComponent(location.hash.slice(1))).value") == tr[1], f"{tr[1]} → {shown}")
    else:
        ok("價值欄：簡體 value 顯示時轉成繁體（資料裡目前沒有簡體 value，略過）", True)

    # ---- 6. 限學生 ----
    st = pg.evaluate(f"""() => {{ const it = {L}.items.find((x) => x._live && x._tw !== 'no' && x.student_only === true); return it && it.id; }}""")
    ok("限學生：資料裡有 student_only===true 的項目可驗", bool(st))
    if st:
        fresh(pg, "#" + quote(st))
        pg.wait_for_selector("#ledger .row.open")
        n = pg.evaluate("() => ({ row: document.querySelectorAll('.row.open .ttl .stu').length, detail: document.querySelectorAll('.row.open .facts .stu').length, txt: document.querySelector('.row.open .ttl .stu').textContent })")
        notst = pg.evaluate(f"""() => [...document.querySelectorAll('#ledger .row')].filter((r) => !({L}.byId.get(r.dataset.id).student_only === true)).every((r) => !r.querySelector('.stu'))""")
        ok("限學生：student_only 的列內與展開都有「限學生」小標（寫字），其他列沒有", n["row"] == 1 and n["detail"] == 1 and n["txt"] == "限學生" and notst, str(n))
        pg.close()
    ctx.close()
    for scheme in ("light", "dark"):
        cx = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme=scheme)
        p2 = cx.new_page()
        p2.goto(url + "#" + quote(st or ""))
        p2.wait_for_selector("body[data-full]")
        p2.wait_for_selector("#ledger .row.open")
        rep = p2.evaluate(CONTRAST_JS, [".row .stu", ".row.open .facts .stu", ".legend .lg-req .rq.yes", ".legend .lg-req .rq.unk", ".row .due.none"])
        ok(f"對比度（{scheme}）：限學生小標、圖例的要公司／公司? 小標、長期／未標示 ≥ 4.5:1", rep and all(not r.get("missing") and r["ratio"] >= 4.5 for r in rep), str(rep))
        cx.close()

    # ---- 8. 圖例；2. 免綁卡 pill 說明 ----
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()
    pg.goto(url)
    pg.wait_for_selector("body[data-full]")
    lg = pg.locator(".legend").inner_text()
    ok("圖例：「可以」＝AI 判讀台灣人能申請、「未確認」＝原文沒寫清楚或判斷不出（兩者分得開）；說明「公司?」「卡?」是官方沒寫", "AI 判讀台灣人能申請" in lg and "原文沒寫清楚" in lg
       and "官方沒擋台灣" not in lg and "公司?" in lg and "卡?" in lg and "官方沒寫" in lg and pg.locator(".legend svg").count() == 3, lg.replace("\n", " | "))

    # ---- 10. 本週新增：相似項目合併 ----
    g = pg.evaluate(f"""() => {{ const L = {L}; const c = L.compute(); const G = L.groupSimilar(c.fresh);
        const dom = [...document.querySelectorAll('#new > .rows > .row')].map((r) => L.byId.get(r.dataset.id));
        let cross = 0;   // 畫面上的領頭項目：同提供者兩兩之間不能再有 bigram Jaccard ≥ 0.6
        for (let i = 0; i < dom.length; i++) for (let j = i + 1; j < dom.length; j++) if (dom[i].provider && dom[i].provider === dom[j].provider && L.titleSim(dom[i], dom[j]) >= 0.6) cross++;
        let weak = 0;    // 被收起來的，一定要跟同組某一筆同提供者且相似度 ≥ 0.6
        for (const [lid, arr] of G.sims) {{ const grp = [L.byId.get(lid), ...arr]; for (const x of arr) if (!grp.some((y) => y !== x && y.provider === x.provider && L.titleSim(y, x) >= 0.6)) weak++; }}
        return {{ fresh: c.fresh.length, leaders: G.leaders.length, nsim: [...G.sims.values()].reduce((a, v) => a + v.length, 0), cross, weak,
                 btns: [...document.querySelectorAll('#new .simbtn')].map((x) => x.textContent), first: [...G.sims.values()][0]?.[0]?.id }}; }}""")
    ok("本週新增：只收「同提供者＋標題（去掉提供者名）字元 bigram Jaccard ≥ 0.6」的；畫面上的領頭互相都不相似、被收起的都跟同組某一筆相似", g["leaders"] + g["nsim"] == g["fresh"] and g["cross"] == 0 and g["weak"] == 0, str(g))
    gs = pg.evaluate(f"""() => {{ const L = {L}; const mk = (id, provider, title, extra) => Object.assign({{ id, provider, title, ai: {{ title_zh: title }}, category: 'hackathon', claim_deadline: '2026-12-13' }}, extra || {{}});
        const run = (arr) => {{ const G = L.groupSimilar(arr); return [G.leaders.length, [...G.sims.values()].reduce((a, v) => a + v.length, 0)]; }};
        return {{
          hostinger: run([mk('a', 'Hostinger', 'Hostinger Agent 黑色星期五'), mk('b', 'Hostinger', 'Hostinger VPS 黑色星期五優惠'), mk('c', 'Hostinger', 'Hostinger 託管 OpenClaw 網路週')]),
          rogue: run([mk('1', 'Luma', '2026 倫敦惡意 AI 早期預警與歸因黑客松'), mk('2', 'Luma', '惡意 AI：早期預警與歸因黑客松'), mk('3', 'Luma', '流氓AI：早期預警與歸因黑客松'), mk('4', 'Luma', '叛逃AI：早期預警與歸因黑客松'), mk('5', 'Luma', '惡意AI：早期預警與歸因黑客松')]),
          sameTitleOtherProvider: run([mk('x', 'A 公司', '春季黑客松 2027'), mk('y', 'B 公司', '春季黑客松 2027')]),
          noProvider: run([mk('p', '', '春季黑客松 2027'), mk('q', '', '春季黑客松 2027')]),
          sameDayDevpost: run([mk('d1', 'Devpost', 'Green Shift Hacks'), mk('d2', 'Devpost', 'Taskforge'), mk('d3', 'Devpost', 'Peninsula Innovation Hackathon')]),
          prefix8: run([mk('e1', 'Acme', '台灣開發者大會報名：第一梯次實作營'), mk('e2', 'Acme', '台灣開發者大會報名：企業參訪行程')]),
        }}; }}""")
    ok("本週新增 groupSimilar：Hostinger 三檔不同促銷（Agent／VPS／OpenClaw）不被收、Rogue AI 的五種譯名收成一組（1 領頭＋4）",
       gs["hostinger"] == [3, 0] and gs["rogue"] == [1, 4], str(gs))
    ok("本週新增 groupSimilar：不同提供者／沒寫提供者的同名項目不收、同提供者同截止日同類型但標題不像的（Devpost）不收、只靠標題前 8 字相同的（同批不同活動）不收",
       gs["sameTitleOtherProvider"] == [2, 0] and gs["noProvider"] == [2, 0] and gs["sameDayDevpost"] == [3, 0] and gs["prefix8"] == [2, 0], str(gs))
    if g["first"]:
        fresh(pg, "#" + quote(g["first"]))
        pg.wait_for_selector("#new .simbtn")
        btn = pg.locator("#new .simbtn").first
        t0, c0 = btn.inner_text(), pg.locator("#new .row").count()
        ok("本週新增：深連結到被收合的類似項目，會自動展開那一組（按鈕寫「收起 N 筆類似」、aria-expanded=true）", t0.startswith("收起") and btn.get_attribute("aria-expanded") == "true")
        btn.click()
        ok("本週新增：按「收起」把類似項目收回去、再按「另有 N 筆類似」展開", pg.locator("#new .simbtn").first.inner_text().startswith("另有") and pg.locator("#new .row").count() < c0
           and (pg.locator("#new .simbtn").first.click() or True) and pg.locator("#new .row").count() == c0)
    ok("F2：桌面沒有 JS 錯誤", not errs, "; ".join(errs[:2]))
    ctx.close()

    # ---- 7／9. 手機 390×844：頁首壓低、首屏至少兩筆完整精選、說明句、pill 列 ----
    for scheme in ("light", "dark"):
        mc = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, color_scheme=scheme)
        m = mc.new_page()
        m.goto(url)
        m.wait_for_selector("body[data-full]")
        fs = m.evaluate("() => [...document.querySelectorAll('#featured .row')].map((r) => { const b = r.getBoundingClientRect(); return [Math.round(b.top), Math.round(b.bottom)]; })")
        full = [f for f in fs if f[0] >= 0 and f[1] <= 844]
        ok(f"手機 390×844（{scheme}）：首屏至少 2 筆完整精選（頭條＋下一筆）", len(full) >= 2, f"完整 {len(full)} 筆 {fs[:4]}")
        hd = m.evaluate("() => ({ top: Math.round(document.querySelector('.top').getBoundingClientRect().bottom), feat: Math.round(document.querySelector('#featured').getBoundingClientRect().top), intro: document.querySelector('.intro-row p').innerText })")
        ok(f"手機 390（{scheme}）：頁首＋說明壓低（精選區塊 top ≤ 260px）、看得到產品說明句", hd["feat"] <= 260 and "台灣人能免費拿" in hd["intro"], str(hd))
        sr = m.evaluate("() => { const s = document.querySelector('#search').getBoundingClientRect(), f = document.querySelector('#fopen').getBoundingClientRect(); return [Math.round(s.top), Math.round(f.top), Math.round(s.height), Math.round(f.height)]; }")
        ok(f"手機 390（{scheme}）：搜尋框與「篩選」鈕同一列、高度 ≥ 44px", abs(sr[0] - sr[1]) <= 2 and sr[2] >= 43.5 and sr[3] >= 43.5, str(sr))
        pl = m.evaluate("""() => { const pr = document.querySelector('.pills').getBoundingClientRect();
            return { rows: new Set([...document.querySelectorAll('.pills button')].map((b) => Math.round(b.getBoundingClientRect().top))).size,
                     fullQuick: [...document.querySelectorAll('.pills .qbtn')].filter((b) => b.getBoundingClientRect().left >= 0 && b.getBoundingClientRect().right <= 390).length,
                     quickFirst: Math.max(...[...document.querySelectorAll('.pills .qbtn')].map((b) => b.getBoundingClientRect().right)) <= Math.min(...[...document.querySelectorAll('.pills .tbtn')].map((b) => b.getBoundingClientRect().left)) + 1,
                     fullTypes: [...document.querySelectorAll('.pills .tbtn')].filter((b) => b.getBoundingClientRect().right <= 390).length,
                     h: Math.min(...[...document.querySelectorAll('.pills button')].map((b) => b.getBoundingClientRect().height)), label: document.querySelector('.tbtn[data-type=grant]').innerText.trim() }; }""")
        ok(f"手機 390（{scheme}）：快速 pill 在類型 pill 前面、4 顆快速 pill 首屏完整露出、同一列水平捲動、高 ≥ 44px、「補助就業」字樣不變（B-8）", pl["rows"] == 1 and pl["quickFirst"] and pl["fullQuick"] == 4 and pl["h"] >= 43.5 and pl["label"] == "補助就業", str(pl))
        sc = m.evaluate("() => { const p = document.querySelector('.pills'); return [p.scrollWidth > p.clientWidth + 8, getComputedStyle(p).overflowX]; }")
        ok(f"手機 390（{scheme}）：快速＋類型 pill 這一列超出一屏，要靠水平捲動看後面的類型（overflow-x:auto）", sc[0] and sc[1] == "auto", str(sc))
        if scheme == "light":
            m.click("#howbtn")
            lg = m.locator(".legend").inner_text()
            ok("手機 390：「怎麼看？」圖例有「公司?」「卡?」的說明", "公司?" in lg and "卡?" in lg and "官方沒寫" in lg and "需要公司" in lg)
            m.screenshot(path=str(SHOTS / "f2-mobile-legend.png"))
            m.click("#howbtn")
        m.evaluate("window.scrollTo(0, 0)")
        m.screenshot(path=str(SHOTS / f"f2-mobile-top-{scheme}.png"))
        bad = m.evaluate("() => [...document.querySelectorAll('.simbtn')].filter((x) => x.getBoundingClientRect().height < 43.5).length")
        ok(f"手機 390（{scheme}）：無橫向捲動、「另有 N 筆類似」鈕 ≥ 44px", m.evaluate("document.documentElement.scrollWidth") <= 390 and bad == 0)
        mc.close()


def ledger_me_checks(b, url, ok, tag="本機", shots=True):
    """M2-3 選身分只看拿得到的：身分記在 localStorage（不登入）；個人／學生／新創公司的隱藏規則、重新載入與新分頁還記得、清掉回全部、
    資格未確認標示、只看確定拿得到的、與網址篩選共存、深連結、localStorage 丟例外時不壞、手機首屏。"""
    from urllib.parse import quote
    L = "window.__ledger"
    BAD_CO = "() => [...document.querySelectorAll('#ledger .row')].filter((r) => window.__ledger.byId.get(r.dataset.id).ai?.needs_company === true).length"
    BAD_STU = "() => [...document.querySelectorAll('#ledger .row')].filter((r) => window.__ledger.byId.get(r.dataset.id).student_only === true).length"
    BAD_NOTYES = "() => [...document.querySelectorAll('#ledger .row')].filter((r) => window.__ledger.byId.get(r.dataset.id)._tw !== 'yes').length"
    t = f"身分（{tag}）："

    def fresh(page, tail=""):
        page.goto("about:blank")
        page.goto(url + tail)
        page.wait_for_selector("body[data-full]", timeout=15000)

    ctx = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light")
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    fresh(pg)
    pre = pg.evaluate(f"() => {{ const b = {L}.base(); return [b.filter((it) => it.ai?.needs_company === true).length, b.filter((it) => it.student_only === true).length, b.length]; }}")
    ok(t + "預設（不設定）看全部：有要公司的項目、有限學生的項目，沒有提示列", pre[0] > 0 and pre[1] > 0 and pg.locator("#mebar").is_hidden()
       and pg.evaluate(f"{L}.me.ident") == "" and pg.locator(".me-pills").is_visible() and pg.locator(".me-sel").is_hidden(), str(pre))
    ok(t + "首頁導覽有「懶人包」連結指向 guides/", pg.locator("a.glink").is_visible() and pg.get_attribute("a.glink", "href") == "guides/" and pg.locator("a.glink").inner_text().strip() == "懶人包")

    # ---- 學生 ----
    co_item = pg.evaluate(f"() => {{ const it = {L}.base().find((x) => x.ai?.needs_company === true); return [it.id, {L}.titleOf(it)]; }}")
    pg.click('.mbtn[data-me="student"]')
    st = pg.evaluate(f"""() => {{ const L = {L}, b = L.base(); return {{ co: b.filter((it) => it.ai?.needs_company === true).length, stu: b.filter((it) => it.student_only === true).length,
        n: b.length, cats: [...document.querySelectorAll('#cats .cc')].reduce((a, e) => a + +e.textContent, 0), hid: L.hiddenByMe(),
        dueBad: [...document.querySelectorAll('#due .dg a')].filter((a) => L.byId.get(decodeURIComponent(a.getAttribute('href').slice(1))).ai?.needs_company === true).length,
        dueN: document.querySelectorAll('#due .dg a').length, ident: L.me.ident }}; }}""")
    ok(t + "選學生：要公司的項目全部消失（列表、base()、即將截止），限學生的照常顯示", pg.evaluate(BAD_CO) == 0 and st["co"] == 0 and st["dueBad"] == 0 and st["stu"] > 0 and st["ident"] == "student", str(st))
    ok(t + "選學生：分類入口筆數加總＝顯示基準筆數，狀態列「顯示 N／M 筆」跟著變", st["cats"] == st["n"] and st["n"] < pre[2],
       f'{st["cats"]} / {st["n"]} / 原 {pre[2]}；{pg.locator("#res").inner_text()}')
    bar = pg.locator("#mebar").inner_text().replace("\n", "")
    ok(t + "選學生：提示列顯示身分、「依你的身分隱藏 N 筆」（N＝實際被擋掉的筆數）與「顯示全部」", pg.locator("#mebar").is_visible() and "學生" in bar and f"依你的身分隱藏{st['hid']:,}筆" in bar.replace(" ", "") and st["hid"] > 0 and "顯示全部" in bar, bar)
    ok(t + "選學生：精選、本週新增也套用（區塊內沒有要公司的列）", pg.locator("#featured .row").count() > 0 and pg.evaluate(f"""() => [...document.querySelectorAll('#featured .row, #new .row')].filter((r) => {L}.byId.get(r.dataset.id).ai?.needs_company === true).length""") == 0)
    pg.fill("#q", co_item[1])
    pg.wait_for_timeout(400)
    ids = pg.locator("#ledger .row").evaluate_all("a => a.map(x => x.dataset.id)")
    ok(t + "選學生：搜尋結果也套用同一個過濾（搜要公司那筆的標題，找不到它）", co_item[0] not in ids and pg.evaluate(BAD_CO) == 0, co_item[1])
    pg.fill("#q", "")
    pg.wait_for_timeout(400)
    if shots:
        pg.screenshot(path=str(SHOTS / "m2-3-desktop-light.png"))

    # ---- 重新載入、新分頁都還記得 ----
    stored = pg.evaluate("localStorage.getItem('aic-ident')")
    pg.reload()
    pg.wait_for_selector("body[data-full]", timeout=15000)
    ok(t + "重新載入頁面：仍是學生、列表已過濾、localStorage 有存", stored == "student" and pg.evaluate(f"{L}.me.ident") == "student" and pg.evaluate(BAD_CO) == 0
       and pg.locator('.mbtn[data-me="student"]').get_attribute("aria-pressed") == "true" and pg.locator("#mebar").is_visible(), str(stored))
    p2 = ctx.new_page()
    p2.on("pageerror", lambda e: errs.append(str(e)))
    fresh(p2)
    ok(t + "新分頁開首頁：同樣記得學生（網址不帶身分參數）", p2.evaluate(f"{L}.me.ident") == "student" and p2.evaluate(BAD_CO) == 0 and "?" not in p2.url)
    p2.close()

    # ---- 個人：另外擋限學生 ----
    pg.click('.mbtn[data-me="person"]')
    ok(t + "選個人：要公司與限學生的項目都消失", pg.evaluate(BAD_CO) == 0 and pg.evaluate(BAD_STU) == 0 and pg.evaluate(f"{L}.base().length") < st["n"] and "個人" in pg.locator("#mebar").inner_text()
       and "上班族" in pg.locator("#mebar").inner_text())
    # ---- 新創／公司：全部顯示 ----
    pg.click('.mbtn[data-me="company"]')
    ok(t + "選新創／公司：全部顯示（筆數＝不設定，隱藏 0 筆）", pg.evaluate(f"{L}.base().length") == pre[2] and pg.evaluate(f"{L}.hiddenByMe()") == 0 and "隱藏 0 筆" in pg.locator("#mebar").inner_text())

    # ---- 資格未確認 ----
    labs = pg.evaluate("() => [...new Set([...document.querySelectorAll('#ledger .row .tw.unk .twl')].map((e) => e.textContent))]")
    ok(t + "選了身分：台灣可否「未確認」的列照常顯示並標「資格未確認」", labs == ["資格未確認"] and pg.locator("#ledger .row .tw.unk").count() > 0, str(labs))
    clip = pg.evaluate("() => [...document.querySelectorAll('#ledger .row .tw')].filter((e) => e.scrollWidth > e.clientWidth + 1).length")
    ok(t + "選了身分：台灣可否欄夠寬，「資格未確認」不被切掉（1440 桌機）", clip == 0, str(clip))

    # ---- 只看確定拿得到的 ----
    pg.click('.mbtn[data-me="student"]')
    n_before = pg.evaluate(f"{L}.base().length")
    pg.click("[data-me-sure]")
    n_yes = pg.evaluate(f"{L}.base().length")
    ok(t + "「只看確定拿得到的」：只留台灣可以（ai.tw=yes），筆數變少，提示列有標示", pg.evaluate(BAD_NOTYES) == 0 and 0 < n_yes < n_before and pg.get_attribute("[data-me-sure]", "aria-pressed") == "true"
       and "只看確定拿得到的" in pg.locator("#me-hid").inner_text(), f"{n_before} → {n_yes}")
    pg.reload()
    pg.wait_for_selector("body[data-full]", timeout=15000)
    ok(t + "「只看確定拿得到的」重新載入還記得", pg.evaluate(f"{L}.me.sure") is True and pg.evaluate(BAD_NOTYES) == 0 and pg.get_attribute("[data-me-sure]", "aria-pressed") == "true")
    pg.click("[data-me-sure]")
    ok(t + "「只看確定拿得到的」再按一次關掉，未確認的回來", pg.evaluate(f"{L}.base().length") == n_before and pg.evaluate("() => document.querySelectorAll('#ledger .row .tw.unk').length") > 0)

    # ---- 與網址篩選共存、清除條件不清身分、深連結 ----
    fresh(pg, "?type=hackathon&sort=due")
    ok(t + "與網址篩選共存：?type=hackathon&sort=due 載入後身分仍在、兩個條件同時生效、網址不被身分改寫",
       pg.evaluate(f"{L}.me.ident") == "student" and pg.evaluate(BAD_CO) == 0 and pg.evaluate("() => [...document.querySelectorAll('#ledger .row')].every((r) => r.dataset.cat === 'hackathon')")
       and "type=hackathon" in pg.url and "sort=due" in pg.url and "student" not in pg.url)
    pg.click('.qbtn[data-q="nocomp"]')
    ok(t + "與快速篩選共存：加「免公司」後仍擋要公司的，且「清除條件」不會清掉身分", pg.evaluate(BAD_CO) == 0 and (pg.click("#adv .clear") or True) and pg.evaluate(f"{L}.me.ident") == "student" and "nocomp" not in pg.url)
    fresh(pg)
    pg.fill("#q", "")
    hid = pg.evaluate(f"() => {{ const it = {L}.items.find((x) => x._live && x._tw !== 'no' && x.ai?.needs_company === true); return it.id; }}")
    n_err = len(errs)
    pg.evaluate("(id) => { location.hash = encodeURIComponent(id); }", hid)
    pg.wait_for_selector(f'#ledger .row[data-id="{hid}"]', timeout=5000)
    ok(t + "深連結點到被身分隱藏的那一筆：不報錯、先露出該筆並說明，換條件就收回", pg.locator(f'#ledger .row[data-id="{hid}"]').count() == 1 and len(errs) == n_err
       and "身分隱藏" in pg.locator("#notice-slot").inner_text())
    pg.click('.tbtn[data-type="credit"]')
    ok(t + "深連結露出的那一筆，在換條件後收回（不洩漏成永久例外）", pg.locator(f'#ledger .row[data-id="{hid}"]').count() == 0)
    # 身分隱藏＋網址帶了不符的搜尋：放寬篩選的每一步都要保留放行，不能誤報「找不到這筆，可能已移除」
    n_err = len(errs)
    fresh(pg, "?q=" + quote("zzqq不存在的關鍵字") + "#" + quote(hid, safe=""))
    pg.wait_for_selector(f'#ledger .row[data-id="{hid}"]', timeout=5000)
    nt = pg.locator("#notice-slot").inner_text()
    ok(t + "深連結：被身分隱藏、又不符網址搜尋的有效項目 → 照樣露出（搜尋放寬清掉），提示是身分隱藏、不是「可能已移除」",
       pg.locator(f'#ledger .row[data-id="{hid}"]').count() == 1 and "身分隱藏" in nt and "已移除" not in nt and pg.evaluate(f"{L}.S.q") == ""
       and "q=" not in pg.evaluate("location.search") and len(errs) == n_err, nt)
    pg.click('.tbtn[data-type="credit"]')
    ok(t + "上一項露出的那一筆，換條件後仍會收回", pg.locator(f'#ledger .row[data-id="{hid}"]').count() == 0)
    fresh(pg)

    # ---- 清掉回到全部 ----
    pg.click("[data-me-clear]")
    ok(t + "按「顯示全部」：回到看全部（要公司、限學生又出現）、提示列消失、localStorage 清掉", pg.evaluate(f"{L}.me.ident") == "" and pg.evaluate(f"{L}.base().length") == pre[2] and pg.locator("#mebar").is_hidden()
       and not pg.evaluate("localStorage.getItem('aic-ident')") and pg.evaluate(f"{L}.me.sure") is False)
    pg.reload()
    pg.wait_for_selector("body[data-full]", timeout=15000)
    ok(t + "清掉後重新載入：維持看全部、「未確認」維持原字樣", pg.evaluate(f"{L}.me.ident") == "" and pg.evaluate(f"{L}.base().length") == pre[2]
       and pg.evaluate("() => [...new Set([...document.querySelectorAll('#ledger .row .tw.unk .twl')].map((e) => e.textContent))]") == ["未確認"])
    ok(t + "身分操作沒有 JS 錯誤", not errs, "; ".join(errs[:2]))
    ctx.close()

    # ---- localStorage 丟例外（無痕模式）：整頁照常、只是不記 ----
    bc = b.new_context(viewport={"width": 1440, "height": 900})
    bc.add_init_script("Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('denied', 'SecurityError'); } });")
    bp = bc.new_page()
    berr = []
    bp.on("pageerror", lambda e: berr.append(str(e)))
    fresh(bp)
    ok(t + "localStorage 讀取丟例外：頁面照常載入出列、不報錯、身分預設不設定", bp.locator("#ledger .row").count() > 0 and bp.evaluate(f"{L}.me.ident") == "" and not berr, "; ".join(berr[:2]))
    bp.click('.mbtn[data-me="student"]')
    ok(t + "localStorage 丟例外：選身分本次仍有效（過濾、提示列）", bp.evaluate(BAD_CO) == 0 and bp.locator("#mebar").is_visible() and bp.evaluate(f"{L}.me.ident") == "student" and not berr, "; ".join(berr[:2]))
    bp.click("[data-me-sure]")
    bp.click("[data-me-clear]")
    ok(t + "localStorage 丟例外：「只看確定」與「顯示全部」也正常、仍沒有 JS 錯誤", bp.evaluate(f"{L}.me.ident") == "" and not berr)
    fresh(bp)
    ok(t + "localStorage 丟例外：重新載入就回到不設定（只是不記，不是壞掉）", bp.evaluate(f"{L}.me.ident") == "" and bp.locator("#ledger .row").count() > 0 and not berr)
    bc.close()

    if not shots:
        return
    # ---- 手機 390×844：下拉選身分、首屏不被擠掉、深淺色截圖與對比度 ----
    for scheme in ("light", "dark"):
        mc = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, color_scheme=scheme)
        m = mc.new_page()
        merr = []
        m.on("pageerror", lambda e: merr.append(str(e)))
        fresh(m)
        top0 = m.evaluate("() => Math.round(document.querySelector('#featured').getBoundingClientRect().top)")
        vis = m.evaluate("() => [getComputedStyle(document.querySelector('.me-sel')).display, getComputedStyle(document.querySelector('.me-pills')).display, Math.round(document.querySelector('.me-sel').getBoundingClientRect().height)]")
        ok(t + f"手機 390（{scheme}）：身分是下拉（高 ≥ 44px），不設定時精選區塊 top ≤ 260px（沒被擠下去）", vis[0] != "none" and vis[1] == "none" and vis[2] >= 43.5 and top0 <= 260, f"top {top0} {vis}")
        m.screenshot(path=str(SHOTS / f"m2-3-mobile-{scheme}-unset.png"))
        m.select_option("#me-sel", "student")
        info = m.evaluate("""() => { const fs = [...document.querySelectorAll('#featured .row')].map((r) => { const b = r.getBoundingClientRect(); return [Math.round(b.top), Math.round(b.bottom)]; });
            return { full: fs.filter((f) => f[0] >= 0 && f[1] <= 844).length, top: Math.round(document.querySelector('#featured').getBoundingClientRect().top), sw: document.documentElement.scrollWidth,
                     bar: document.querySelector('#mebar').innerText.replace(/\\n/g, ''), barH: Math.round(document.querySelector('#mebar').getBoundingClientRect().height),
                     sel: document.querySelector('#me-sel').selectedOptions[0].textContent }; }""")
        ok(t + f"手機 390（{scheme}）：選學生後下拉顯示目前身分、提示列有隱藏筆數與「顯示全部」、首屏仍有 ≥ 2 筆完整精選、無橫向捲動",
           "學生" in info["sel"] and "依你的身分隱藏" in info["bar"] and "顯示全部" in info["bar"] and info["full"] >= 2 and info["sw"] <= 390 and info["barH"] <= 60, str(info))
        m.screenshot(path=str(SHOTS / f"m2-3-mobile-{scheme}.png"))
        sr = m.evaluate("() => { const s = document.querySelector('#search').getBoundingClientRect(), f = document.querySelector('#fopen').getBoundingClientRect(), g = document.querySelector('.glink').getBoundingClientRect(), t = document.querySelector('.theme').getBoundingClientRect(); return [Math.round(s.top), Math.round(f.top), Math.round(g.top), Math.round(t.top), Math.round(g.height)]; }")
        ok(t + f"手機 390（{scheme}）：「懶人包」連結與品牌／深淺色鈕同一列，搜尋框與篩選鈕仍同一列", abs(sr[0] - sr[1]) <= 2 and abs(sr[2] - sr[3]) <= 12 and sr[2] < sr[0] and sr[4] >= 33, str(sr))
        m.click("[data-me-sure]")
        m.screenshot(path=str(SHOTS / f"m2-3-mobile-{scheme}-sure.png"))
        rep = m.evaluate(CONTRAST_JS, [".me-sel", ".me-hid", ".mlink", ".mtog[aria-pressed=true]", ".glink"])
        ok(t + f"對比度（手機 {scheme}）：身分下拉、提示列、顯示全部、已開的開關、懶人包都 ≥ 4.5:1", all(not r.get("missing") and r["ratio"] >= 4.5 for r in rep), str([(r["sel"], r.get("ratio")) for r in rep]))
        ok(t + f"手機 390（{scheme}）：身分操作沒有 JS 錯誤", not merr, "; ".join(merr[:2]))
        mc.close()
    for scheme in ("light", "dark"):
        dc = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme=scheme)
        d = dc.new_page()
        fresh(d)
        d.click('.mbtn[data-me="person"]')
        d.click("[data-me-sure]")
        d.screenshot(path=str(SHOTS / f"m2-3-desktop-{scheme}-sure.png"))
        d.click("[data-me-sure]")
        d.screenshot(path=str(SHOTS / f"m2-3-desktop-{scheme}.png"))
        rep = d.evaluate(CONTRAST_JS, [".me-lbl", ".mbtn[aria-pressed=true]", ".mbtn[aria-pressed=false]", ".me-cur", ".me-hid", ".mlink", ".mtog", ".glink", "#ledger .row .tw.unk .twl"])
        ok(t + f"對比度（桌機 {scheme}）：身分膠囊（按下／未按）、提示列、開關、懶人包、資格未確認字樣都 ≥ 4.5:1", all(not r.get("missing") and r["ratio"] >= 4.5 for r in rep), str([(r["sel"], r.get("ratio")) for r in rep]))
        dc.close()


def ledger_me_static_checks(b, surl, ok):
    """唯讀版（home.json＋lite.json）上的身分：選了身分後第一次畫就是過濾後的完整資料（不先用 home.json 的未過濾筆數）。"""
    ctx = b.new_context(viewport={"width": 1366, "height": 900})
    pg = ctx.new_page()
    errs, seq = [], []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(surl)
    pg.wait_for_selector("body[data-ready]", timeout=15000)
    pg.wait_for_selector("body[data-full]", timeout=15000)
    pg.click('.mbtn[data-me="student"]')
    ok("身分（唯讀版）：選學生後要公司的項目消失、提示列有隱藏筆數", pg.evaluate("() => [...document.querySelectorAll('#ledger .row')].filter((r) => window.__ledger.byId.get(r.dataset.id).ai?.needs_company === true).length") == 0
       and pg.evaluate("window.__ledger.hiddenByMe()") > 0 and pg.locator("#mebar").is_visible())
    pg.on("request", lambda r: r.url.endswith(".json") and seq.append(r.url.rsplit("/", 1)[-1]))
    pg.reload()
    pg.wait_for_selector("body[data-ready]", timeout=15000)
    st = pg.evaluate("() => ({ partial: window.__ledger.partial, ident: window.__ledger.me.ident, bad: [...document.querySelectorAll('#ledger .row')].filter((r) => window.__ledger.byId.get(r.dataset.id).ai?.needs_company === true).length, rows: document.querySelectorAll('#ledger .row').length })")
    ok("身分（唯讀版）：重新載入記得學生，第一次畫就是完整資料且已過濾（不先畫 home.json 的未過濾首屏）", st["ident"] == "student" and st["partial"] is False and st["bad"] == 0 and st["rows"] > 10, f"{st}（preload 仍會抓 home.json 但不用它畫：{seq}）")
    ok("身分（唯讀版）：沒有 JS 錯誤", not errs, "; ".join(errs[:2]))
    pg.click("[data-me-clear]")
    pg.reload()
    pg.wait_for_selector("body[data-ready]", timeout=15000)
    ok("身分（唯讀版）：按「顯示全部」後重新載入維持不設定", pg.evaluate("window.__ledger.me.ident") == "")
    ctx.close()


def ledger_static_checks(b, surl, ok):
    """唯讀版（build_site 輸出 + 靜態 server）上的帳本：lite.json、slug 分享網址、首屏效能、不打 /api。"""
    from urllib.parse import quote
    # --- 首屏效能：navigation 開始到第一筆列出現（本機、無節流、headless Chromium，跑 5 次取最大值）---
    times = []
    for _ in range(5):
        c = b.new_context(viewport={"width": 1366, "height": 900})
        c.add_init_script("""new MutationObserver((_, ob) => { if (document.querySelector('#ledger .row')) { window.__firstRow = performance.now(); ob.disconnect(); } })
            .observe(document, { childList: true, subtree: true });""")
        p = c.new_page()
        p.goto(surl)
        p.wait_for_function("window.__firstRow > 0", timeout=10000)
        times.append(round(p.evaluate("window.__firstRow")))
        c.close()
    ok("首屏效能（唯讀版、home.json、本機）：navigation 到第一筆列出現 < 2000ms", max(times) < 2000, f"5 次：{times} ms（本機 loopback、無網路節流）")

    # --- 首屏請求順序：先拿 home.json（首屏只等它），lite.json 等首屏畫完才抓 ---
    c0 = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    p0 = c0.new_page()
    seq, held = [], []
    p0.on("request", lambda r: r.url.endswith(".json") and seq.append(r.url.rsplit("/", 1)[-1]))
    p0.route("**/data/lite.json", lambda rt: held.append(rt))   # 先擋住 lite.json，確認只靠 home.json 就能畫首屏
    p0.goto(surl)
    p0.wait_for_selector("body[data-ready]")
    p0.wait_for_timeout(300)
    st = p0.evaluate("""() => ({ partial: window.__ledger.partial, rows: document.querySelectorAll('#featured .row').length, fresh: document.querySelectorAll('#new .row').length,
        cats: [...document.querySelectorAll('#cats .cc')].map((e) => +e.textContent), due: document.querySelectorAll('#due li li').length, res: document.querySelector('#res').innerText,
        full: document.body.dataset.full || '' })""")
    ok("唯讀版首屏請求：第一個資料請求是 data/home.json、且只請求一次（preload 與程式共用）", seq[:1] == ["home.json"] and seq.count("home.json") == 1, str(seq))
    ok("唯讀版首屏請求：lite.json 在 home.json 之後才請求（不搶頻寬）", "lite.json" in seq and seq.index("lite.json") > seq.index("home.json"), str(seq))
    ok("唯讀版首屏：lite.json 還沒到時，只靠 home.json 就有精選、本週新增、即將截止、分類入口筆數", st["partial"] is True and st["rows"] >= 3 and st["fresh"] > 0
       and st["due"] > 0 and sum(st["cats"]) > 100 and "載入中" in st["res"] and not st["full"], str(st))
    p0.click('.qbtn[data-q="nocard"]')
    ok("唯讀版首屏：lite.json 未到時按快速 pill 不當掉，先記下條件並顯示載入中", "nocard=1" in p0.url and "載入中" in p0.locator("#res").inner_text()
       and p0.get_attribute('.qbtn[data-q="nocard"]', "aria-pressed") == "true" and p0.locator("#ledger.pending").count() == 1)
    for rt in held:
        rt.continue_()
    p0.wait_for_selector("body[data-full]", timeout=10000)
    ok("唯讀版：lite.json 到了之後套用先前點的篩選（免綁卡）並補齊「其他有效項目」", p0.evaluate("""() => { const L = window.__ledger; const rows = [...document.querySelectorAll('#ledger .row')];
        return !L.partial && rows.length > 40 && rows.every((r) => { const it = L.byId.get(r.dataset.id); return it.requires_card !== true && it.ai?.needs_card !== true; }); }""")
       and "顯示" in p0.locator("#res").inner_text() and p0.locator("#ledger.pending").count() == 0)
    p0.unroute("**/data/lite.json")
    p0.goto(surl + "?q=gemini")
    p0.wait_for_selector("body[data-ready]")
    ok("唯讀版：網址帶搜尋參數時直接等 lite.json、不先畫首頁後再變", p0.evaluate("!window.__ledger.partial") and p0.locator("#ledger .row").count() > 0 and p0.input_value("#q") == "gemini" and "?q=gemini" in p0.url)
    c0.close()

    c = b.new_context(viewport={"width": 1440, "height": 900}, permissions=["clipboard-read", "clipboard-write"])
    pg = c.new_page()
    errors, api, urls = [], [], []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("request", lambda r: "/api/" in r.url and api.append(r.url))
    pg.on("response", lambda r: urls.append((r.url.rsplit("/", 2)[-1], r.status)))
    pg.goto(surl)
    pg.wait_for_selector("body[data-full]")
    pg.wait_for_selector("body[data-sig-ready]")
    ok("唯讀版帳本：先讀 data/home.json、再讀 data/lite.json、signals 讀 data/signals.json、不打 /api", ("home.json", 200) in urls and ("lite.json", 200) in urls and ("signals.json", 200) in urls and not api and pg.locator("#ledger .row").count() > 20, str(urls[:6]))
    ok("唯讀版帳本：沒有外部資源請求", not [u for u in pg.evaluate("performance.getEntriesByType('resource').map((e) => e.name)") if not u.startswith(surl)])
    lite_keys = pg.evaluate("Object.keys(window.__ledger.items[0]).filter((k) => !k.startsWith('_'))")
    ok("唯讀版帳本：只用公開白名單的鍵（沒有 description／eligibility／extra／review／status／link）", not ({"description", "eligibility", "extra", "review", "refs", "status", "link", "gone_at", "provider_key"} & set(lite_keys)), str(lite_keys))
    ok("唯讀版帳本：ai 只有 title_zh／summary_zh／tw／tw_src／needs_company／needs_card（沒有 tw_reason）",
       pg.evaluate("window.__ledger.items.every((it) => !it.ai || Object.keys(it.ai).every((k) => ['title_zh', 'summary_zh', 'tw', 'tw_src', 'needs_company', 'needs_card'].includes(k)))"))
    info = pg.evaluate("""() => { const L = window.__ledger; const r = document.querySelector('#featured .row'); const it = L.byId.get(r.dataset.id); return [it.id, it.slug, L.shareUrl(it), L.site.siteUrl]; }""")
    ok("分享網址：有 slug → siteUrl + i/<slug>（不帶 .html）", info[1] and info[2] == f"{info[3]}i/{info[1]}", info[2])
    import urllib.request
    ok("分享頁 i/<slug>（不帶 .html）在站上存在", urllib.request.urlopen(f"{surl}i/{info[1]}", timeout=5).status == 200)
    pg.locator("#featured .row").first.locator(".line").click(position={"x": 400, "y": 10})
    pg.locator("#featured .row").first.locator("[data-copy]").click()
    ok("唯讀版：複製連結＝分享頁網址", pg.evaluate("navigator.clipboard.readText()") == info[2])
    rp = pg.locator("#featured .row").first.locator("a[data-report]").get_attribute("href")
    ok("唯讀版：回報有誤（site.json 沒設表單）→ GitHub issue", rp.startswith("https://github.com/naive000/ai-free-map/issues/new"), rp[:80])
    pg.goto(surl + "#" + quote(info[0], safe=""))
    pg.wait_for_selector("#ledger .row.open")
    ok("唯讀版：index.html#<id> 深連結展開", pg.locator("#ledger .row.open").get_attribute("data-id") == info[0])
    home_ids = {i["id"] for i in json.load(urllib.request.urlopen(surl + "data/home.json", timeout=5))["items"]}
    lite_items = json.load(urllib.request.urlopen(surl + "data/lite.json", timeout=5))["items"]
    far = next(i["id"] for i in lite_items if i["id"] not in home_ids and not i.get("claim_deadline") and (i.get("ai") or {}).get("tw") != "no")
    pg3 = c.new_page()   # 換新頁：只改 hash 不會重新載入，前一頁展開的列會留著
    pg3.goto(surl + "#" + quote(far, safe=""))
    pg3.wait_for_selector("#ledger .row.open", timeout=10000)
    ok("唯讀版：深連結的項目不在 home.json 裡，等 lite.json 到了仍會展開", pg3.locator("#ledger .row.open").count() == 1 and pg3.locator("#ledger .row.open").get_attribute("data-id") == far)
    pg3.close()
    ok("唯讀版帳本：沒有 JS 錯誤", not errors, "; ".join(errors[:2]))
    pg.screenshot(path=str(SHOTS / "ledger-static.png"))
    # 完整資料檔已停發：data/data.json 是 404；lite.json 壞掉時保留首屏、顯示載入失敗，也不會去要 data.json
    try:
        code = urllib.request.urlopen(surl + "data/data.json", timeout=5).status
    except urllib.error.HTTPError as e:
        code = e.code
    pg2 = c.new_page()
    seen = []
    pg2.on("response", lambda r: seen.append((r.url.rsplit("/", 1)[-1], r.status)))
    pg2.route("**/data/lite.json", lambda rt: rt.fulfill(status=404, body="nope"))
    pg2.goto(surl)
    pg2.wait_for_selector("body[data-ready]")
    pg2.wait_for_selector("#more .js-err", timeout=10000)
    ok("唯讀版：沒有 data/data.json（404）；lite.json 404 → 保留首屏、顯示載入失敗、不會去要 data.json",
       code == 404 and "data.json" not in [n for n, _ in seen] and pg2.locator("#featured .row").count() >= 1, str((code, seen[:6])))
    c.close()


def content_page_checks(b, surl, out, ok):
    """M2-2 內容頁：關掉 JS 也有內容（390 手機寬）、官方連結、回列表、canonical 與帳本的分享網址一致、已下架頁 noindex 且能回首頁。"""
    from urllib.parse import urlsplit
    lite = json.loads((out / "data" / "lite.json").read_text())
    feat = [i for i in lite["items"] if i["id"] in lite["meta"]["featured"]][:2]
    other = next(i for i in lite["items"] if i["id"] not in lite["meta"]["featured"] and (i.get("ai") or {}).get("summary_zh"))
    gone = next(p.stem for p in sorted((out / "i").glob("*.html")) if "noindex" in p.read_text())
    ctx = b.new_context(java_script_enabled=False, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    pg = ctx.new_page()
    bad, wide = [], []
    for n, it in enumerate(feat + [other]):
        pg.goto(f"{surl}i/{it['slug']}")
        title = (it.get("ai") or {}).get("title_zh") or it["title"]
        txt = pg.locator("main").inner_text()
        up = (it.get("ai") or {}).get("summary_zh") or ""
        if not (pg.locator("h1").inner_text() == title and (not up or up in txt) and "能拿到什麼" in txt and "截止日" in txt and "地區" in txt and "要公司嗎" in txt
                and "要信用卡嗎" in txt and "限學生嗎" in txt and "最後確認" in txt and "AI 整理，以官方為準" in txt and "來源" in txt
                and pg.locator("a.btn.primary").get_attribute("href") == it["url"] and pg.locator('main a[href="../"]').count() >= 1
                and pg.url.endswith(f"/i/{it['slug']}")):
            bad.append(it["slug"])
        if pg.evaluate("document.documentElement.scrollWidth") > 390:
            wide.append(it["slug"])
        pg.screenshot(path=str(SHOTS / f"content-page-{n + 1}.png"), full_page=True)
    ok("內容頁（關閉 JS、手機 390）：標題、重點、能拿到什麼、截止日、地區、門檻、來源、最後確認、官方連結、免責、回列表都在，沒有轉址", not bad, str(bad))
    ok("內容頁（手機 390）：沒有橫向捲動", not wide, str(wide))
    pg.goto(f"{surl}i/{gone}")
    pg.screenshot(path=str(SHOTS / "content-page-gone.png"), full_page=True)
    robots = pg.locator('meta[name="robots"]').get_attribute("content")
    ok("已下架頁（關閉 JS）：顯示「已下架」、noindex、沒有 canonical、有回首頁的連結", "已下架" in pg.locator("h1").inner_text()
       and robots == "noindex" and pg.locator('link[rel="canonical"]').count() == 0 and pg.locator('main a[href="../"]').count() == 1)
    pg.click('main a[href="../"]')
    ok("已下架頁：按「回到首頁」到首頁", urlsplit(pg.url).path == "/")
    page_canon = None
    ctx.close()
    c = b.new_context(viewport={"width": 1280, "height": 900})
    p2 = c.new_page()
    p2.goto(f"{surl}i/{feat[0]['slug']}")
    page_canon = p2.locator('link[rel="canonical"]').get_attribute("href")
    p2.screenshot(path=str(SHOTS / "content-page-desktop.png"), full_page=True)
    p2.goto(surl)
    p2.wait_for_selector("body[data-full]")
    share = p2.evaluate("(id) => window.__ledger.shareUrl(window.__ledger.byId.get(id))", feat[0]["id"])
    ok("內容頁 canonical 與帳本的分享連結（shareUrl）一致，都由 site.json 的 siteUrl 組成", page_canon == share and share.startswith(p2.evaluate("window.__ledger.site.siteUrl")), f"{page_canon} | {share}")
    p2.goto(f"{surl}sitemap.xml")
    ok("sitemap.xml 與 robots.txt 由站上提供", "<urlset" in p2.content() and "Sitemap:" in urllib.request.urlopen(surl + "robots.txt", timeout=5).read().decode())
    c.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7899)
    ap.add_argument("--keep-review", action="store_true")
    a = ap.parse_args()
    SHOTS.mkdir(parents=True, exist_ok=True)
    review_before = (ROOT / "review.json").read_text()
    triage_path = ROOT / "triage.json"
    triage_before = triage_path.read_text() if triage_path.exists() else None
    if triage_path.exists():
        triage_path.unlink()          # 測試從乾淨的分流狀態開始，結束後還原
    head_before = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    srv = subprocess.Popen([sys.executable, str(ROOT / "server.py"), "--port", str(a.port), "--no-pull", "--no-push"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    url = f"http://127.0.0.1:{a.port}/"
    results = []

    def ok(name, cond, detail=""):
        results.append((name, bool(cond), detail))
        print(("  ✓ " if cond else "  ✗ ") + name + (f"｜{detail}" if detail else ""))

    try:
        wait_up(url)
        with sync_playwright() as p:
            b = p.chromium.launch()
            for scheme in ("light", "dark"):
                pg = b.new_page(viewport={"width": 1366, "height": 900}, color_scheme=scheme)
                errors = []
                pg.on("pageerror", lambda e: errors.append(str(e)))
                pg.goto(url + "tool")
                pg.wait_for_selector(".td-hero", timeout=10000)
                if scheme == "light":
                    # ===== 今天（預設首頁） =====
                    ok("預設開「今天」", pg.locator('[data-view="today"][aria-selected="true"]').count() == 1)
                    pg.screenshot(path=str(SHOTS / "today.png"), full_page=True)
                    n_new = pg.evaluate("""() => {   // 模擬隔天：今天不是首次建立日、有 3 筆新出現
                        BOOT = new Set(); DIFF_READY = true; BASE = plusDays(TODAY, -1);
                        ITEMS.forEach((it) => { if (it.first_seen_at === TODAY) it.first_seen_at = plusDays(TODAY, -3); });
                        ITEMS.filter((it) => it.status === 'active').slice(0, 3).forEach((it) => { it.first_seen_at = TODAY; });
                        render(); return document.querySelectorAll('[data-sec="new"] .tl').length; }""")
                    ok("今天首頁列出自上次以來的新出現", n_new == 3, f"{n_new} 筆")
                    ok("今天首頁「即將截止」不含折扣", pg.locator('[data-sec="soon"] .cdot.c-deal').count() == 0)
                    pg.evaluate("() => { DATA.meta.generated_at = '2020-01-01T00:00:00Z'; renderBanner(); }")
                    ok("資料過舊 → 頂部黃條", pg.locator("#banner").is_visible() and "沒更新" in pg.locator("#banner").inner_text())
                    pg.screenshot(path=str(SHOTS / "today-sim.png"))
                    pg.reload()
                    pg.wait_for_selector(".td-hero")
                    pg.click('[data-view="cards"]')
                    pg.wait_for_selector(".card")
                    present = {i["category"] for i in json.loads((ROOT / "data" / "data.json").read_text())["items"]}
                    for tab in [t for t in ("credit", "hackathon", "startup", "grant", "deal", "checkin") if t in present]:
                        pg.click(f'[data-tab="{tab}"]')
                        pg.wait_for_timeout(250)
                        n = pg.locator(".card").count()
                        ok(f"分頁 {tab} 有卡片", n > 0, f"{n} 張")
                        pg.screenshot(path=str(SHOTS / f"tab-{tab}.png"))
                    # ===== 台灣在地資料（bhuntr、sbir、ttms、taiwanjobs、yourator…）與 Devpost 黑客松 =====
                    n_err0 = len(errors)

                    def load_all():
                        while pg.locator("#more").is_visible():
                            pg.click("#more")
                            pg.wait_for_timeout(100)

                    def result_total():
                        return int(pg.locator("#resultline").inner_text().rsplit("/", 1)[1].split()[0])

                    pg.click('[data-tab="grant"]')
                    pg.wait_for_timeout(250)
                    ok("補助與就業：地區下拉有「台灣」", pg.locator('#region option[value="taiwan"]').count() == 1)
                    pg.select_option("#region", "taiwan")
                    pg.wait_for_timeout(300)
                    n_tw = result_total()
                    ok("補助與就業：地區選台灣後有 ≥10 筆", n_tw >= 10, f"{n_tw} 筆")
                    load_all()
                    kinds = set(pg.locator(".card .pill.kind").all_inner_texts())
                    ok("補助與就業：看得到「培訓」「職缺」標籤", {"培訓", "職缺"} <= kinds, str(sorted(kinds)))
                    pg.locator('.card:has(.pill.kind:text-is("職缺"))').first.click()
                    pg.wait_for_selector("dialog[open]")
                    ok("職缺詳情：標出類型「職缺」且有前往連結", "職缺" in pg.locator("#dProv").inner_text()
                       and (pg.locator("#dGo").get_attribute("href") or "").startswith("http"))
                    pg.keyboard.press("Escape")
                    ok("金額顯示：value 為空時用 extra 的台幣數字（NT$ 150 萬）",
                       pg.evaluate("valText({value: null, extra: {grant_twd: 1500000}})") == "NT$150 萬"
                       and pg.evaluate("valText({value: '', extra: {prize_twd: 9500}})") == "NT$9,500"
                       and pg.evaluate("valText({value: '最高 100 萬', extra: {grant_twd: 1}})") == "最高 100 萬")
                    pg.click('[data-tab="hackathon"]')
                    pg.wait_for_timeout(250)
                    load_all()
                    n_dp = pg.locator('.card[data-id^="hackathon:devpost:"]').count()
                    ok("黑客松分頁有 Devpost 項目", n_dp > 0, f"{n_dp} 張")
                    opts = pg.locator("#region option").evaluate_all("a => a.map(o => [o.value, o.textContent.trim()])")
                    empty_opt = []
                    for val, label in opts:
                        if not val:
                            continue
                        pg.select_option("#region", val)
                        pg.wait_for_timeout(120)
                        if result_total() == 0 or not label:
                            empty_opt.append(val)
                    pg.select_option("#region", "")
                    ok("黑客松分頁：地區下拉沒有空的選項", opts and not empty_opt, f"{[v for v, _ in opts]}；空：{empty_opt}")
                    ok("黑客松／補助與就業分頁沒有 JS 錯誤", len(errors) == n_err0, "; ".join(errors[n_err0:][:2]))
                    # ===== 階段 C：中國、歐洲、亞洲來源與地區群組（歐洲含英國、亞洲含印度；台灣、中國獨立）=====
                    n_err_c = len(errors)
                    ok("地區群組：歐洲含英國、亞洲含印度，台灣／中國獨立",
                       pg.evaluate("""() => regionHit({region: ['uk']}, 'europe') && regionHit({region: ['europe']}, 'europe')
                           && regionHit({region: ['india']}, 'asia') && regionHit({region: ['asia']}, 'asia')
                           && !regionHit({region: ['taiwan']}, 'asia') && !regionHit({region: ['china']}, 'asia')
                           && !regionHit({region: ['us']}, 'europe') && regionHit({region: ['taiwan']}, 'taiwan')"""))
                    pg.click('[data-tab="grant"]')
                    pg.wait_for_timeout(250)
                    ok("補助與就業：地區下拉有「歐洲」「亞洲」「中國」",
                       all(pg.locator(f'#region option[value="{v}"]').count() == 1 for v in ("europe", "asia", "china")))
                    pg.select_option("#region", "europe")
                    pg.wait_for_timeout(300)
                    n_eu = result_total()
                    ok("補助與就業：地區選歐洲有 ≥10 筆（含英國）", n_eu >= 10
                       and pg.evaluate("filtered().some((x) => (x.region || []).includes('uk'))")
                       and pg.evaluate("filtered().some((x) => (x.region || []).includes('europe'))"), f"{n_eu} 筆")
                    pg.select_option("#region", "china")
                    pg.wait_for_timeout(300)
                    n_cn_g = result_total()
                    pg.click('[data-tab="hackathon"]')
                    pg.wait_for_timeout(250)
                    pg.select_option("#region", "china")
                    pg.wait_for_timeout(300)
                    n_cn_h = result_total()
                    ok("選「中國」看得到中國補助或比賽", n_cn_g + n_cn_h > 0
                       and pg.evaluate("filtered().some((x) => (x.region || []).includes('china'))"), f"補助 {n_cn_g}、黑客松 {n_cn_h}")
                    pg.click('[data-tab="grant"]')
                    pg.wait_for_timeout(250)
                    pg.select_option("#region", "asia")
                    pg.wait_for_timeout(300)
                    n_asia = result_total()
                    ok("補助與就業：地區選亞洲有結果", n_asia > 0
                       and pg.evaluate("filtered().some((x) => (x.region || []).includes('asia'))"), f"{n_asia} 筆")
                    pg.click('[data-tab="hackathon"]')
                    pg.wait_for_timeout(250)
                    load_all()
                    cn_ids = pg.evaluate("""() => filtered().filter((x) => (x.sources || []).some((s) =>
                        ['zindi', 'tianchi', 'modelscope', 'aistudio'].includes(s.name))).map((x) => x.id)""")
                    shown = [i for i in cn_ids if pg.locator(f'.card[data-id="{i}"]').count() == 1]
                    ok("黑客松分頁看得到 Zindi 或天池／魔搭項目", len(shown) > 0, f"{len(shown)}/{len(cn_ids)} 張")
                    ok("階段 C 分頁操作沒有 JS 錯誤", len(errors) == n_err_c, "; ".join(errors[n_err_c:][:2]))
                    # 搜尋
                    pg.click('[data-tab="credit"]')
                    total = pg.locator("#resultline").inner_text()
                    pg.fill("#q", "gemini")
                    pg.wait_for_timeout(400)
                    after = pg.locator("#resultline").inner_text()
                    ok("搜尋 gemini 會縮小結果", after != total, f"{total} → {after}")
                    pg.fill("#q", "")
                    # 排序
                    pg.select_option("#sort", "value")
                    pg.wait_for_timeout(200)
                    first = pg.locator(".card .score").first.inner_text() if pg.locator(".card .score").count() else ""
                    ok("評分排序第一張有 AA 分數", first.startswith("AA"), first)
                    pg.select_option("#sort", "deadline")
                    # 比賽：線上篩選
                    pg.click('[data-tab="hackathon"]')
                    pg.wait_for_timeout(200)
                    pg.select_option("#mode", "offline")
                    pg.wait_for_timeout(300)
                    modes = pg.locator(".card .pill").all_inner_texts()
                    ok("只看線下 → 沒有『線上』", "線上" not in modes, f"{pg.locator('#resultline').inner_text()}")
                    pg.select_option("#mode", "")
                    # 標籤
                    if pg.locator(".tagbtn").count():
                        pg.locator(".tagbtn").first.click()
                        pg.wait_for_timeout(200)
                        ok("點標籤會篩選", pg.locator(".tagbtn.on").count() == 1, pg.locator("#resultline").inner_text())
                        pg.locator(".tagbtn.on").first.click()
                    # 7 天內截止
                    pg.click('[data-quick="soon"]')
                    pg.wait_for_timeout(300)
                    soon_txt = pg.locator(".card .dl").all_inner_texts()[:20]
                    ok("7 天內截止 → 卡片都是紅色剩 N 天", all(("剩" in t or "今天" in t) for t in soon_txt), str(soon_txt[:3]))
                    pg.screenshot(path=str(SHOTS / "quick-soon.png"))
                    pg.click('[data-quick="soon"]')
                    # 詳情 + 覆核
                    pg.click('[data-tab="credit"]')
                    pg.wait_for_timeout(200)
                    card = pg.locator(".card").first
                    cid = card.get_attribute("data-id")
                    card.click()
                    pg.wait_for_selector("dialog[open]")
                    pg.screenshot(path=str(SHOTS / "detail.png"))
                    facts = pg.locator("#dFacts").inner_text()
                    ok("詳情列出「最後確認」", "最後確認" in facts)
                    pg.locator('.seg label:has(input[value="verified"])').click()
                    pg.fill("#dNote", "smoke 測試")
                    pg.click("#dSave")
                    pg.wait_for_timeout(3500)
                    saved = pg.locator("#dSaved").inner_text()
                    rv = json.loads((ROOT / "review.json").read_text())
                    ok("覆核寫進 review.json", rv.get(cid, {}).get("status") == "verified", saved)
                    log = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%s"], capture_output=True, text=True).stdout.strip()
                    ok("覆核自動 commit", log.startswith("review:"), log)
                    pg.keyboard.press("Escape")
                    pg.reload()
                    pg.wait_for_selector(".card")
                    dot = pg.locator(f'.card[data-id="{cid}"] .dot').get_attribute("class")
                    ok("重新整理後覆核狀態還在", "verified" in dot, dot)
                    # ===== 分流收件匣 =====
                    pg.click('[data-view="inbox"]')
                    pg.wait_for_selector(".ib .rw")
                    # 預設資料夾（新出現／今天截止）筆數依當天資料而定，可能不夠測 y/l/n/d；切到「收件匣」全部
                    pg.click('[data-act="tr-folder"][data-v="inbox"]')
                    pg.wait_for_selector(".ib .rw.on")
                    first = pg.locator(".rw.on").get_attribute("data-id")
                    pg.screenshot(path=str(SHOTS / "inbox.png"))
                    pg.locator("body").click(position={"x": 5, "y": 5})
                    pg.keyboard.press("y")
                    pg.wait_for_timeout(700)
                    tri = json.loads((ROOT / "triage.json").read_text())
                    ok("收件匣按 y → 收下並寫進 triage.json", tri.get(first, {}).get("decision") == "take", first)
                    now = pg.locator(".rw.on").get_attribute("data-id")
                    ok("收下後自動跳到下一筆", bool(now) and now != first, str(now))
                    pg.keyboard.press("j")
                    pg.keyboard.press("l")
                    pg.wait_for_timeout(700)
                    tri = json.loads((ROOT / "triage.json").read_text())
                    ok("按 l → 明天再看（帶 until）", any(v["decision"] == "later" and v.get("until") for v in tri.values()))
                    skip_id = pg.locator(".rw.on").get_attribute("data-id")
                    pg.keyboard.press("n")
                    pg.wait_for_timeout(700)
                    tri = json.loads((ROOT / "triage.json").read_text())
                    ok("按 n → 略過", tri.get(skip_id, {}).get("decision") == "skip", str(skip_id))
                    done_id = pg.locator(".rw.on").get_attribute("data-id")
                    pg.keyboard.press("d")
                    pg.wait_for_timeout(700)
                    tri = json.loads((ROOT / "triage.json").read_text())
                    ok("按 d → 已領取／報名", tri.get(done_id, {}).get("decision") == "done", str(done_id))
                    ok("toast 有「復原」", pg.locator("#toast [data-undo]").is_visible())
                    pg.keyboard.press("u")
                    pg.wait_for_timeout(700)
                    tri = json.loads((ROOT / "triage.json").read_text())
                    ok("按 u → 復原上一個決定", done_id not in tri)
                    pg.click('[data-act="tr-folder"][data-v="take"]')
                    pg.wait_for_timeout(300)
                    ok("「已收下」資料夾有剛剛那筆", pg.locator(f'.rw[data-id="{first}"]').count() == 1)
                    pg.reload()
                    pg.wait_for_selector(".ib")
                    take_n = pg.locator('[data-act="tr-folder"][data-v="take"] em').inner_text()
                    ok("重新整理後分流決定還在", take_n == "1", f"已收下 {take_n}")
                    # 預設資料夾可能只剩 1 筆（依當天資料），切到「收件匣」全部再測 j
                    pg.click('[data-act="tr-folder"][data-v="inbox"]')
                    pg.wait_for_timeout(300)
                    pg.locator(".rw").first.click()
                    pg.keyboard.press("j")
                    pg.wait_for_timeout(200)
                    st = pg.evaluate("() => ({focus: document.activeElement.classList.contains('rw'), on: [...document.querySelectorAll('.rw')].findIndex(r => r.classList.contains('on'))})")
                    ok("收件匣 j 只換選取、焦點留在清單", st["focus"] and st["on"] == 1, str(st))
                    # ===== 供應商名錄 =====
                    pg.click('[data-view="dir"]')
                    pg.wait_for_selector(".pv")
                    pg.screenshot(path=str(SHOTS / "dir.png"))
                    nprov = pg.locator(".pv").count()
                    pg.fill("#drQ", "google")
                    pg.wait_for_timeout(500)
                    names = pg.locator(".pv .nm").all_inner_texts()
                    ok("名錄搜尋 google 會縮小且名稱符合的排第一", 0 < len(names) < nprov and "google" in names[0].lower(), f"{nprov} → {len(names)}：{names[:3]}")
                    pg.locator(".pv").first.click()
                    pg.wait_for_timeout(300)
                    n_off = pg.locator(".pp .off").count()
                    ok("點供應商 → 列出它的所有優惠", n_off > 0, f"{pg.locator('.ph h3').inner_text()}：{n_off} 筆")
                    pg.screenshot(path=str(SHOTS / "dir-google.png"))
                    pg.locator(".pp .off").first.click()
                    ok("點優惠 → 開詳情", pg.locator("dialog[open]").count() == 1)
                    pg.keyboard.press("Escape")
                    pg.click('[data-view="cards"]')
                    pg.wait_for_selector(".card")
                    js = "id => { S.tab = ITEMS.find((x) => x.id === id).category; return filtered().some((x) => x.id === id); }"
                    ok("略過的項目不再出現在卡片檢視", pg.evaluate(js, skip_id) is False)
                    pg.check("#showSkip")
                    ok("勾「顯示已略過」才看得到", pg.evaluate(js, skip_id) is True)
                    pg.uncheck("#showSkip")
                    pg.click('[data-view="today"]')
                    pg.wait_for_selector(".td-hero")
                    # ===== AI 動態 =====
                    has_sig = (ROOT / "data" / "signals.json").exists()
                    if has_sig:
                        ok("今天首頁有 AI 動態區塊", pg.locator('[data-sec="sig"]').count() == 1)
                    pg.click('[data-view="news"]')
                    pg.wait_for_selector(".v-news .td-hero")
                    n_sg = pg.locator(".v-news .sg").count()
                    ok("AI 動態檢視" + ("列出訊號" if has_sig else "顯示尚無資料"), n_sg > 0 if has_sig else pg.locator(".v-news .td-note").count() == 1, f"{n_sg} 則")
                    hrefs = pg.locator(".v-news .sg").evaluate_all("a => a.map(x => x.getAttribute('href'))")
                    ok("動態連結都是 http(s)", all(h.startswith("http") for h in hrefs), str(hrefs[:2]))
                    pg.screenshot(path=str(SHOTS / "news.png"), full_page=True)
                    # ===== 問一句 =====
                    pg.click('[data-view="ask"]')
                    pg.wait_for_selector(".v-ask .aq")
                    n_all = pg.locator(".ask-rs .tl").count()
                    ok("問一句：沒有條件也列出結果", n_all > 0, f"{n_all} 筆")
                    pg.fill("#akIn", "7 天內截止 免綁卡 的免費額度")
                    pg.press("#akIn", "Enter")
                    pg.wait_for_timeout(200)
                    toks = pg.locator(".ask-parse .tok").all_inner_texts()
                    ok("問一句：句子拆成 3 個條件", len(toks) == 3, " / ".join(t.replace("×", "") for t in toks))
                    cats = set(pg.locator(".ask-rs .tl .cdot").evaluate_all("a => a.map(x => x.className)"))
                    ok("問一句：結果只剩免費額度", all("c-credit" in c for c in cats), str(cats))
                    ok("問一句：問句寫進網址", "#ask?q=" in pg.evaluate("location.hash"), pg.evaluate("decodeURIComponent(location.hash)"))
                    n3 = pg.locator(".ask-rs .tl").count()
                    pg.click('.ask-parse .tok:has-text("免信用卡") button')
                    pg.wait_for_timeout(200)
                    n2 = pg.locator(".ask-rs .tl").count()
                    ok("問一句：按 × 拿掉條件 → 結果變多或不變", pg.locator(".ask-parse .tok").count() == 2 and n2 >= n3, f"{n3} → {n2}")
                    pg.reload()
                    pg.wait_for_selector(".v-ask .aq")
                    ok("問一句：用網址重開保留問句", pg.input_value("#akIn") == "7 天內截止 免綁卡 的免費額度")
                    pg.click('.ask-sug button:has-text("獎金超過 10k 的線上黑客松")')
                    pg.wait_for_timeout(200)
                    toks = " ".join(pg.locator(".ask-parse .tok").all_inner_texts())
                    cats = set(pg.locator(".ask-rs .tl .cdot").evaluate_all("a => a.map(x => x.className)"))
                    ok("問一句：範例「獎金超過 10k 的線上黑客松」", "$10K" in toks and "線上" in toks and all("c-hackathon" in c for c in cats), toks)
                    pg.screenshot(path=str(SHOTS / "ask.png"), full_page=True)
                    pg.fill("#akIn", "GPT-5 額度")
                    pg.press("#akIn", "Enter")
                    pg.wait_for_timeout(200)
                    toks = " ".join(pg.locator(".ask-parse .tok").all_inner_texts())
                    ok("問一句：GPT-5 的 5 不會被當成金額", "≥" not in toks and "GPT-5" in toks, toks)
                    pg.fill("#akIn", "歐洲的補助")
                    pg.press("#akIn", "Enter")
                    pg.wait_for_timeout(200)
                    toks = " ".join(pg.locator(".ask-parse .tok").all_inner_texts())
                    n_ask_eu = pg.locator(".ask-rs .tl").count()
                    ok("問一句：「歐洲的補助」解析成地區＝歐洲且有結果", "地區＝歐洲" in toks and n_ask_eu > 0, f"{n_ask_eu} 筆；{toks}")
                    pg.fill("#akIn", "日本 補助")
                    pg.press("#akIn", "Enter")
                    pg.wait_for_timeout(200)
                    toks = " ".join(pg.locator(".ask-parse .tok").all_inner_texts())
                    n_ask_as = pg.locator(".ask-rs .tl").count()
                    ok("問一句：「日本 補助」走亞洲群組且有結果", "地區＝亞洲" in toks and n_ask_as > 0, f"{n_ask_as} 筆；{toks}")
                    pg.fill("#akIn", "工作流 自動化 免費額度")
                    pg.press("#akIn", "Enter")
                    pg.wait_for_timeout(200)
                    toks = " ".join(pg.locator(".ask-parse .tok").all_inner_texts())
                    ok("問一句：「工作流 自動化 免費額度」不會被導到補助與就業", "補助與就業" not in toks and "免費額度" in toks, toks)
                    pg.fill("#akIn", "找工作 AI")
                    pg.press("#akIn", "Enter")
                    pg.wait_for_timeout(200)
                    toks = " ".join(pg.locator(".ask-parse .tok").all_inner_texts())
                    ok("問一句：「找工作」仍導到補助與就業", "補助與就業" in toks, toks)
                    if pg.locator(".ask-rs .tl").count():
                        pg.locator(".ask-rs .tl").first.click()
                        pg.wait_for_selector("#detail[open]")
                        ok("問一句：點結果打開詳情", pg.locator("#detail[open]").count() == 1)
                        pg.keyboard.press("Escape")
                    pg.click('[data-view="today"]')
                    pg.wait_for_selector(".td-hero")
                    # ===== 偏好與網址狀態 =====
                    pg.click("#prefBtn")
                    pg.wait_for_selector("#prefs[open]")
                    pg.check('#prefBody [data-pg="cat"][value="deal"]')
                    pg.keyboard.press("Escape")
                    pg.click('[data-view="cards"]')
                    pg.wait_for_selector(".card")
                    ok("偏好隱藏折扣 → 折扣分頁消失", pg.locator('[data-tab="deal"]').count() == 0)
                    pg.reload()
                    pg.wait_for_selector(".card")
                    ok("偏好重新整理後還在", pg.locator('[data-tab="deal"]').count() == 0 and "1" in pg.locator("#prefN").inner_text())
                    pg.click("#prefBtn")
                    pg.click("#prefReset")
                    pg.keyboard.press("Escape")
                    ok("偏好「全部顯示」恢復", pg.locator('[data-tab="deal"]').count() == 1)
                    # ===== 學生方案：收錄但預設隱藏 =====
                    n_stu = pg.evaluate("""() => {   // 舊資料還沒有學生方案時，臨時標一筆來測
                        if (!ITEMS.some((it) => it.student_only)) ITEMS.find((it) => it.status === 'active' && it.category === 'hackathon').student_only = true;
                        render(); return ITEMS.filter((it) => it.student_only).length; }""")
                    shown_stu = pg.evaluate("ITEMS.filter((it) => it.student_only && baseFilter(it)).length")
                    ok("學生方案有收錄但預設隱藏", n_stu > 0 and shown_stu == 0, f"收錄 {n_stu}、顯示 {shown_stu}")
                    pg.click("#prefBtn")
                    pg.check('#prefBody [data-pg="student"]')
                    pg.keyboard.press("Escape")
                    pg.click('[data-tab="hackathon"]')
                    pg.wait_for_timeout(300)
                    shown_stu = pg.evaluate("ITEMS.filter((it) => it.student_only && baseFilter(it)).length")
                    pill = pg.evaluate("card(ITEMS.find((it) => it.student_only)).includes('限學生')")
                    ok("偏好打開學生方案 → 出現並標「限學生」", shown_stu > 0 and pill, f"顯示 {shown_stu}")
                    pg.click("#prefBtn")
                    pg.click("#prefReset")
                    pg.keyboard.press("Escape")
                    ok("「全部顯示」後學生方案回到預設隱藏", pg.evaluate("ITEMS.filter((it) => it.student_only && baseFilter(it)).length") == 0)
                    pg.locator('[data-tab="credit"]').focus()
                    pg.keyboard.press("ArrowRight")
                    pg.wait_for_timeout(200)
                    ok("分頁方向鍵切換", pg.locator('.tab[aria-selected="true"]').get_attribute("data-tab") != "credit"
                       and pg.evaluate("document.activeElement.classList.contains('tab')"))
                    pg.click('[data-tab="credit"]')
                    pg.fill("#q", "gemini")
                    pg.wait_for_timeout(400)
                    ok("搜尋寫進網址", "q=gemini" in pg.evaluate("location.hash"), pg.evaluate("location.hash"))
                    pg.reload()
                    pg.wait_for_selector(".card")
                    ok("用網址重開保留搜尋", pg.input_value("#q") == "gemini" and pg.locator(".card").count() > 0)
                    pg.fill("#q", "")
                    pg.click('[data-view="today"]')
                    pg.wait_for_selector(".td-hero")
                    ok("收下的項目算進「我收下」", "1我收下" in pg.locator(".td-pills").inner_text().replace("\n", "").replace(" ", ""))
                else:
                    pg.screenshot(path=str(SHOTS / "dark-today.png"), full_page=True)
                    pg.click('[data-view="inbox"]')
                    pg.wait_for_selector(".ib .rw")
                    pg.screenshot(path=str(SHOTS / "dark-inbox.png"))
                    pg.click('[data-view="dir"]')
                    pg.wait_for_selector(".pv")
                    pg.screenshot(path=str(SHOTS / "dark-dir.png"))
                    pg.click('[data-view="ask"]')
                    pg.wait_for_selector(".v-ask .aq")
                    pg.screenshot(path=str(SHOTS / "dark-ask.png"))
                    pg.click('[data-view="cards"]')
                    pg.wait_for_selector(".card")
                    pg.screenshot(path=str(SHOTS / "dark.png"))
                ok(f"{scheme} 沒有 JS 錯誤", not errors, "; ".join(errors[:2]))
                pg.close()
            # 手機寬度
            m = b.new_page(viewport={"width": 375, "height": 812}, device_scale_factor=2, is_mobile=True)
            m.goto(url + "tool")
            m.wait_for_selector(".td-hero")
            sw = m.evaluate("document.documentElement.scrollWidth")
            ok("手機「今天」不橫向捲動", sw <= 375, f"scrollWidth={sw}")
            m.screenshot(path=str(SHOTS / "mobile-today.png"), full_page=True)
            m.goto(url + "tool#ask?q=" + "本週 折扣")
            m.wait_for_selector(".v-ask .aq")
            sw = m.evaluate("document.documentElement.scrollWidth")
            ok("手機「問一句」不橫向捲動", sw <= 375, f"scrollWidth={sw}")
            m.screenshot(path=str(SHOTS / "mobile-ask.png"), full_page=True)
            m.goto(url + "tool#credit")
            m.wait_for_selector(".card")
            sw = m.evaluate("document.documentElement.scrollWidth")
            ok("375px 不橫向捲動", sw <= 375, f"scrollWidth={sw}")
            y = m.locator(".card").first.bounding_box()["y"]
            ok("手機第一張卡片在首屏內", y < 812 - 120, f"y={y:.0f}")
            m.click("#moreFilters")
            ok("手機「更多篩選」展開標籤列", m.locator("#tagbar").is_visible())
            m.click("#moreFilters")
            m.screenshot(path=str(SHOTS / "mobile.png"))
            m.locator(".card").first.click()
            m.wait_for_selector("dialog[open]")
            m.screenshot(path=str(SHOTS / "mobile-detail.png"))
            m.keyboard.press("Escape")
            m.click('[data-view="inbox"]')
            m.wait_for_selector(".ib .rw")
            sw = m.evaluate("document.documentElement.scrollWidth")
            ok("手機收件匣不橫向捲動", sw <= 375, f"scrollWidth={sw}")
            m.locator(".rw").first.click()
            m.wait_for_timeout(300)
            ok("手機收件匣點一筆 → 進閱讀頁", m.locator(".ib-read .acts").is_visible())
            m.screenshot(path=str(SHOTS / "mobile-inbox.png"))
            m.click('[data-view="dir"]')
            m.wait_for_selector(".pv")
            m.locator(".pv").first.click()
            m.wait_for_timeout(300)
            sw = m.evaluate("document.documentElement.scrollWidth")
            ok("手機名錄點供應商 → 顯示優惠且不橫向捲動", m.locator(".pp .off").first.is_visible() and sw <= 375, f"scrollWidth={sw}")
            m.screenshot(path=str(SHOTS / "mobile-dir.png"))
            ai_checks(b, url + "tool", ok)
            ledger_checks(b, url, ok)
            ledger_f2_checks(b, url, ok)
            ledger_me_checks(b, url, ok)
            static_checks(b, a.port + 1, ok)
            b.close()
    finally:
        srv.terminate()
        try:
            out = srv.communicate(timeout=5)[0]
        except subprocess.TimeoutExpired:
            srv.kill()
            out = ""
        if triage_before is None:
            triage_path.unlink(missing_ok=True)
        else:
            triage_path.write_text(triage_before)
        if not a.keep_review:
            (ROOT / "review.json").write_text(review_before)
            head_now = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
            if head_now != head_before:
                # 只撤掉測試產生的 review commit（soft，不動工作區其他檔案）
                subprocess.run(["git", "-C", str(ROOT), "reset", "--soft", head_before], check=False)
                subprocess.run(["git", "-C", str(ROOT), "restore", "--staged", "review.json"], check=False)
    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} 通過；截圖在 {SHOTS}")
    if bad:
        print("server log 尾段：\n" + "\n".join(out.splitlines()[-15:]))
        sys.exit(1)


if __name__ == "__main__":
    main()
