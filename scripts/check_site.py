#!/usr/bin/env python3
"""唯讀版建置檢查：建到暫存資料夾（不碰 _site/）。用法：python3 scripts/check_site.py"""
import gzip
import html
import json
import random
import re
import subprocess
import sys
import tempfile
from urllib.parse import quote
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from PIL import Image  # noqa: E402

from scripts import build_site as bs  # noqa: E402
from scripts import gen_s2t_js, make_share  # noqa: E402

OK = FAIL = 0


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
        lite = json.loads((a / "data/lite.json").read_text())
        full = json.loads((a / "data/data.json").read_text())
        items = lite["items"]
        allowed = set(bs.LITE_KEYS) | {"sources"}   # sources 另行瘦身（只留 4 鍵）
        check("lite.json 頂層是 {meta, items}", set(lite) == {"meta", "items"})
        check("lite 每筆只含約定鍵", all(set(i) <= allowed for i in items),
              str({k for i in items for k in i} - allowed))
        check("lite 約定鍵都有出現（id/slug/category/title 必有）", all({"id", "slug", "category", "title"} <= set(i) for i in items))
        check("lite sources 只留 4 鍵", all(set(s) <= set(bs.LITE_SOURCE_KEYS) for i in items for s in i.get("sources", [])))
        slugs = [i["slug"] for i in full["items"]]
        check("data.json 每筆有 slug 且不重複", len(slugs) == len(set(slugs)) == len(full["items"]) and all(re.fullmatch(r"[0-9a-f]{12}", s) for s in slugs))
        check("lite 與 data 筆數一致", len(items) == len(full["items"]))
        gz = len(gzip.compress((a / "data/lite.json").read_bytes(), 9))
        check(f"lite.json gzip ≤ LITE_GZIP_LIMIT（{gz / 1024:.0f} / {bs.LITE_GZIP_LIMIT / 1024:.0f} KB）", gz <= bs.LITE_GZIP_LIMIT)
        home = json.loads((a / "data/home.json").read_text())
        hm, hitems, hh = home["meta"], home["items"], home["meta"].get("home", {})
        check("home.json 頂層是 {meta, items}", set(home) == {"meta", "items"})
        check("home.json meta 只含約定鍵（必要欄位＋bulk_days＋home）", set(hm) <= set(bs.HOME_META_KEYS) | {"bulk_days", "home"} and {"generated_at", "today", "featured", "bulk_days", "home"} <= set(hm), str(sorted(hm)))
        check("home.json meta.home 有筆數（base、cats、soon7、due14、fresh、fresh_n）", {"base", "cats", "soon7", "due14", "fresh", "fresh_n"} <= set(hh) and sum(hh.get("cats", {}).values()) == hh.get("base"), str(hh))
        check("home.json 每筆只含 lite 約定鍵、有 id/slug/category/title", all(set(i) <= allowed and {"id", "slug", "category", "title"} <= set(i) for i in hitems))
        lite_by_id = {i["id"]: i for i in items}
        check("home.json 的項目都在 lite.json 裡、內容與 lite 相同", all(lite_by_id.get(i["id"]) == i for i in hitems))
        check("home.json 含全部今日精選（meta.featured）", set(hm["featured"]) <= {i["id"] for i in hitems} and hm["featured"] == full["meta"]["featured"])
        hg = len(gzip.compress((a / "data/home.json").read_bytes(), 9))
        check(f"home.json gzip ≤ HOME_GZIP_LIMIT（{hg / 1024:.1f} / {bs.HOME_GZIP_LIMIT / 1024:.0f} KB）", hg <= bs.HOME_GZIP_LIMIT)
        check("home.json 本週新增前 N 筆、即將截止都在（fresh_n ≤ HOME_FRESH_N；有即將截止就有項目）",
              hh["fresh_n"] <= bs.HOME_FRESH_N and hh["fresh_n"] <= hh["fresh"] and (hh["due14"] == 0 or any(i.get("claim_deadline") for i in hitems)))
        check("data.json／lite.json 的 meta 沒被 home 欄位污染", "home" not in lite["meta"] and "home" not in full["meta"])
        active = [i for i in full["items"] if i["status"] == "active"]
        miss = [i["slug"] for i in active if not (a / "i" / f"{i['slug']}.html").exists() or not (a / "i" / f"{i['slug']}.png").exists()]
        check(f"每個 active 項目（{len(active)}）都有 .html 與 .png", not miss, str(miss[:3]))
        inactive = [i for i in full["items"] if i["status"] != "active"]
        bad_in = [i["slug"] for i in inactive if not (a / "i" / f"{i['slug']}.html").exists() or (a / "i" / f"{i['slug']}.png").exists()]
        check(f"非 active（{len(inactive)}）也有分享頁 .html、沒有 .png", not bad_in, str(bad_in[:3]))
        bad_og = [i["slug"] for i in random.sample(inactive, min(5, len(inactive)))
                  if not metas((a / "i" / f"{i['slug']}.html").read_text()).get("og:image", "").endswith("share/default.png")]
        check("非 active 分享頁的 og:image 是 share/default.png", not bad_og, str(bad_og))
        bad = []
        for i in random.sample(active, min(5, len(active))):
            page = (a / "i" / f"{i['slug']}.html").read_text()
            m = metas(page)
            need = ["description", "og:title", "og:description", "og:image", "og:image:width", "og:image:height", "og:url", "og:type", "og:site_name", "twitter:card"]
            if any(k not in m or not m[k] for k in need) or 'rel="canonical"' not in page or 'http-equiv="refresh"' not in page \
                    or 'lang="zh-Hant"' not in page or 'charset="utf-8"' not in page or 'name="viewport"' not in page \
                    or (m["og:image:width"], m["og:image:height"]) != ("1200", "630") or 'content="0; url=' not in page \
                    or not m["og:image"].endswith(f"i/{i['slug']}.png") or not m["og:url"].endswith(f"i/{i['slug']}.html"):
                bad.append(i["slug"])
        check("隨機 5 個分享頁 og 標籤齊全", not bad, str(bad))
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

        # escape（直接測 render 函式）
        evil = {"id": "x:<b>\"&'中文", "slug": "0" * 12, "title": '<script>alert("x")</script>', "value": 'v"<i>',
                "ai": {"summary_zh": '摘要 "引號" <script>&'}}
        page = bs.render_share_page(evil, "https://example.com/p/")
        check("escape：標題與引號不會原樣出現", "<script>alert" not in page and '"x")' not in page.replace("&quot;", ""))
        check("escape：title 內為 &lt;script&gt;", "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;｜AI 情報儀表板</title>" in page)
        check("escape：description 屬性不被引號截斷", 'content="摘要 &quot;引號&quot; &lt;script&gt;&amp;"' in page)
        check("escape：refresh 目標用 encodeURIComponent", "url=../#x%3A%3Cb%3E%22%26&#x27;%E4%B8%AD%E6%96%87" in page)
        check("沒 beacon：0 秒 meta refresh、沒有 JS 導向", 'content="0; url=' in page and "location.replace" not in page)
        tp = bs.render_share_page(evil, "https://example.com/p/", token="abc123")
        check("有 beacon：meta refresh 2 秒備援＋JS 在 load 後 300ms 導向",
              'content="2; url=' in tp and 'addEventListener("load"' in tp and "},300)" in tp and "location.replace(" in tp and "<script>alert" not in tp)
        np_ = bs.render_share_page(evil, "https://example.com/p/", has_image=False)
        check("has_image=False：og:image 是 share/default.png", 'content="https://example.com/p/share/default.png"' in np_)
        check("og:image 用 siteUrl", 'content="https://example.com/p/i/' + "0" * 12 + '.png"' in page)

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
        check("已移除項目的分享頁仍存在且導回首頁", gp.exists() and quote(gone_id, safe="-_.!~*'()") in gp.read_text() and not (r / "i" / f"{bs.slug_of(gone_id)}.png").exists())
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
