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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7899)
    ap.add_argument("--keep-review", action="store_true")
    a = ap.parse_args()
    SHOTS.mkdir(parents=True, exist_ok=True)
    review_before = (ROOT / "review.json").read_text()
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
                pg.wait_for_selector(".card", timeout=10000)
                if scheme == "light":
                    for tab in ("credit", "hackathon", "startup", "deal", "checkin"):
                        pg.click(f'[data-tab="{tab}"]')
                        pg.wait_for_timeout(250)
                        n = pg.locator(".card").count()
                        ok(f"分頁 {tab} 有卡片", n > 0, f"{n} 張")
                        pg.screenshot(path=str(SHOTS / f"tab-{tab}.png"))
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
                else:
                    pg.screenshot(path=str(SHOTS / "dark.png"))
                ok(f"{scheme} 沒有 JS 錯誤", not errors, "; ".join(errors[:2]))
                pg.close()
            # 手機寬度
            m = b.new_page(viewport={"width": 375, "height": 812}, device_scale_factor=2, is_mobile=True)
            m.goto(url)
            m.wait_for_selector(".card")
            sw = m.evaluate("document.documentElement.scrollWidth")
            ok("375px 不橫向捲動", sw <= 375, f"scrollWidth={sw}")
            m.screenshot(path=str(SHOTS / "mobile.png"))
            m.locator(".card").first.click()
            m.wait_for_selector("dialog[open]")
            m.screenshot(path=str(SHOTS / "mobile-detail.png"))
            b.close()
    finally:
        srv.terminate()
        try:
            out = srv.communicate(timeout=5)[0]
        except subprocess.TimeoutExpired:
            srv.kill()
            out = ""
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
