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
        st = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(out)],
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
            pg.goto(surl)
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
            pg.keyboard.press("Escape")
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
            pg.close()
        finally:
            st.terminate()
            st.wait(timeout=5)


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
                pg.goto(url)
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
            m.goto(url)
            m.wait_for_selector(".td-hero")
            sw = m.evaluate("document.documentElement.scrollWidth")
            ok("手機「今天」不橫向捲動", sw <= 375, f"scrollWidth={sw}")
            m.screenshot(path=str(SHOTS / "mobile-today.png"), full_page=True)
            m.goto(url + "#ask?q=" + "本週 折扣")
            m.wait_for_selector(".v-ask .aq")
            sw = m.evaluate("document.documentElement.scrollWidth")
            ok("手機「問一句」不橫向捲動", sw <= 375, f"scrollWidth={sw}")
            m.screenshot(path=str(SHOTS / "mobile-ask.png"), full_page=True)
            m.goto(url + "#credit")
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
