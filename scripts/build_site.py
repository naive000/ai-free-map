#!/usr/bin/env python3
"""產生 GitHub Pages 唯讀版：web/ ＋ 前端用到的資料 → 輸出資料夾（預設 _site/）。

- index.html 加上 data-static="1"：前端改讀靜態 JSON、關掉覆核編輯、分流存 localStorage
- data/data.json：套上 review.json 與每日差異摘要（同本機 /api/data）
- data/signals.json：AI 動態（沒有就給空的）
- data/lite.json：首屏用瘦身資料；每筆 item 加 slug（sha1(id)[:12]）
- i/<slug>.html（分享頁，含 og 標籤）：資料裡每一筆都產生（舊連結過期後仍導回首頁並顯示「已下架」）；
  i/<slug>.png（預覽圖）只給 active 項目，非 active 的分享頁 og:image 用 share/default.png
- 預覽圖快取（.cache/share）建置結束後會刪掉這次沒用到的 .png，大小有上限
- index.html 的 og:image／og:url 依 web/site.json 的 siteUrl 填入
- web/site.json 的 cfBeaconToken 非空時，頁面插入 Cloudflare Web Analytics（本機 server 版不插）

用法：python3 scripts/build_site.py [輸出資料夾]
"""
import gzip
import hashlib
import html as htmllib
import json
import re
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server  # noqa: E402
from scripts import make_share  # noqa: E402

LITE_KEYS = ["id", "slug", "category", "title", "provider", "value", "url", "link", "claim_deadline", "validity",
             "starts_at", "ends_at", "region", "mode", "location", "requires_card", "signup", "tags", "prize_usd",
             "student_only", "first_seen_at", "last_seen_at", "gone_at", "status", "ai", "score", "featured_score"]
LITE_SOURCE_KEYS = ["name", "url", "verified_at", "fetched_at"]
LITE_AI_KEYS = ("title_zh", "summary_zh", "tw", "tw_reason", "needs_company", "needs_card", "at")   # 去掉前端用不到的 model、hash
LITE_GZIP_LIMIT = 400 * 1024
TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
HTML_OPEN = '<html lang="zh-Hant">'


def slug_of(iid):
    return hashlib.sha1(iid.encode("utf-8")).hexdigest()[:12]


def add_slugs(items):
    seen = {}
    for it in items:
        it["slug"] = s = slug_of(it["id"])
        if s in seen and seen[s] != it["id"]:
            raise ValueError(f"slug 重複：{s}（{seen[s]!r} 與 {it['id']!r}）")
        seen[s] = it["id"]


def lite_item(it):
    o = {k: it[k] for k in LITE_KEYS if k in it}
    if LITE_AI_KEYS is not None and isinstance(o.get("ai"), dict):
        o["ai"] = {k: v for k, v in o["ai"].items() if k in LITE_AI_KEYS}
    if "sources" in it:
        o["sources"] = [{k: s[k] for k in LITE_SOURCE_KEYS if k in s} for s in it["sources"]]
    return o


def load_site():
    return json.loads((ROOT / "web" / "site.json").read_text())


def beacon_tag(token):
    if not token:
        return ""
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("site.json 的 cfBeaconToken 只允許英數字")
    return ('<script defer src="https://static.cloudflareinsights.com/beacon.min.js" '
            f"data-cf-beacon='{{\"token\": \"{token}\", \"spa\": true}}'></script>")


def add_beacon(html, token):
    tag = beacon_tag(token)
    if not tag:
        return html
    assert html.count("</body>") == 1, "頁面要剛好一個 </body>，才能插入流量統計"
    return html.replace("</body>", tag + "</body>")


def render_share_page(it, site_url, site_name="AI 情報儀表板", token="", has_image=True):
    e = lambda x: htmllib.escape(str(x), quote=True)  # noqa: E731
    ai = it.get("ai") or {}
    title = ai.get("title_zh") or it.get("title") or ""
    desc = ai.get("summary_zh") or ai.get("summary") or it.get("value") or ""
    slug = it["slug"]
    page_title = f"{title}｜{site_name}"
    page_url = f"{site_url}i/{slug}.html"
    img_url = f"{site_url}i/{slug}.png" if has_image else f"{site_url}share/default.png"
    target = "../#" + quote(it["id"], safe="-_.!~*'()")
    if token:   # 有流量統計：JS 等 load 後 300ms 再導向，讓 beacon 來得及送；meta refresh 2 秒當備援
        refresh = "2"
        js_target = json.dumps(target).replace("<", "\\u003c")
        redirect = f'<script>addEventListener("load",function(){{setTimeout(function(){{location.replace({js_target})}},300)}})</script>\n'
    else:
        refresh, redirect = "0", ""
    return add_beacon(f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(page_title)}</title>
<meta name="description" content="{e(desc)}">
<link rel="canonical" href="{e(page_url)}">
<meta property="og:title" content="{e(page_title)}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:image" content="{e(img_url)}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:url" content="{e(page_url)}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="{e(site_name)}">
<meta name="twitter:card" content="summary_large_image">
<meta http-equiv="refresh" content="{refresh}; url={e(target)}">
</head>
<body>
<p><a href="{e(target)}">{e(title)}：前往 {e(site_name)} 查看</a></p>
<noscript>請開啟 JavaScript，或點上面的連結前往完整頁面。</noscript>
{redirect}</body>
</html>
""", token)


SHARE_INDEX = ROOT / "data" / "share_index.json"   # 曾經出現過的 slug → id（daily.py 每天補上），讓已移除項目的分享連結不會 404


def load_share_index(path=SHARE_INDEX):
    try:
        d = json.loads(Path(path).read_text())
        return d if isinstance(d, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def update_share_index(items, path=SHARE_INDEX):
    """把目前資料裡每一筆的 slug → id 併進索引（只增不減），回傳新增筆數。"""
    idx = load_share_index(path)
    n = 0
    for it in items:
        s = slug_of(it["id"])
        if s not in idx:
            idx[s] = it["id"]
            n += 1
        elif idx[s] != it["id"]:
            raise ValueError(f"slug 重複：{s}（{idx[s]!r} 與 {it['id']!r}）")
    if n or not Path(path).exists():
        tmp = Path(path).with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(sorted(idx.items())), ensure_ascii=False, separators=(",", ":")))
        tmp.replace(path)
    return n


def _size(path):
    raw = Path(path).read_bytes()
    return len(raw), len(gzip.compress(raw, 9))


def patch_og(html, site_url, required):
    """把 og:image／og:url 換成 siteUrl 底下的網址（index.html 用；找不到那個標籤而 required 就 raise）。"""
    for prop, val in (("og:image", site_url + "share/default.png"), ("og:url", site_url)):
        rx = re.compile(rf'(<meta property="{prop}" content=")[^"]*(")')
        if not rx.search(html):
            assert not required, f"index.html 少了 <meta property=\"{prop}\">，build_site 要跟著改"
            continue
        html = rx.sub(lambda m: m.group(1) + htmllib.escape(val, quote=True) + m.group(2), html, count=1)
    return html


def patch_page(path, token, site_url=None):
    html = path.read_text()
    assert html.count(HTML_OPEN) == 1, f"{path.name} 的 <html> 標籤變了，build_site 要跟著改"
    html = html.replace(HTML_OPEN, '<html lang="zh-Hant" data-static="1">')
    if site_url:
        html = patch_og(html, site_url, required=path.name == "index.html")
    path.write_text(add_beacon(html, token))


def build(out, token=None, images=True, cache_dir=None, verbose=False, share_index=SHARE_INDEX):
    """token=None 讀 web/site.json；images=False 跳過 PNG（只給測試用）。"""
    t0 = time.time()
    out = Path(out)
    site = load_site()
    if token is None:
        token = site.get("cfBeaconToken") or ""
    beacon_tag(token)  # 先驗 token，不合法就在動檔案前 raise
    site_url = site["siteUrl"].rstrip("/") + "/"
    site_name = site.get("siteName") or "AI 情報儀表板"
    if cache_dir is None:
        cache_dir = ROOT / ".cache" / "share"
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "web", out)
    for name in ("index.html", "tool.html"):
        if name == "index.html" or (out / name).exists():
            patch_page(out / name, token, site_url)
    (out / "data").mkdir()
    data = server.build_data()
    add_slugs(data["items"])
    (out / "data" / "data.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    lite = {"meta": data["meta"], "items": [lite_item(it) for it in data["items"]]}
    (out / "data" / "lite.json").write_text(json.dumps(lite, ensure_ascii=False, separators=(",", ":")))
    try:
        sig = json.loads(server.SIGNALS.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        sig = {"items": [], "sources": [], "missing": True}
    (out / "data" / "signals.json").write_text(json.dumps(sig, ensure_ascii=False, separators=(",", ":")))
    (out / ".nojekyll").write_text("")
    # 分享頁與預覽圖
    (out / "i").mkdir()
    (out / "share").mkdir()
    active = [it for it in data["items"] if it.get("status") == "active"]
    for it in data["items"]:   # 每一筆都有分享頁；非 active 的沒有專屬圖（og:image 用 share/default.png）
        (out / "i" / f"{it['slug']}.html").write_text(render_share_page(it, site_url, site_name, token, has_image=it.get("status") == "active"))
    known = {it["slug"] for it in data["items"]}
    for s, iid in load_share_index(share_index).items():   # 已從資料移除的項目：留一頁導回首頁（顯示「找不到這筆」）
        if s not in known and re.fullmatch(r"[0-9a-f]{12}", s) and slug_of(iid) == s:
            (out / "i" / f"{s}.html").write_text(render_share_page({"id": iid, "slug": s, "title": "已移除的項目"}, site_url, site_name, token, has_image=False))
    hits = pruned = 0
    if images:
        make_share.check_ready()  # 沒 Pillow 或沒字型就在這裡 raise
        for it in active:
            hits += bool(make_share.render_cached(it, out / "i" / f"{it['slug']}.png", cache_dir))
        make_share.render_default(out / "share" / "default.png", site_name, len(active), data["meta"].get("today", ""))
        pruned = make_share.prune_cache(cache_dir, {make_share.cache_name(it) for it in active})
    if verbose:
        for n in ("lite.json", "data.json"):
            raw, gz = _size(out / "data" / n)
            print(f"  {n}: {raw / 1024:.0f} KB（gzip {gz / 1024:.0f} KB）")
        if images:
            pngs = list((out / "i").glob("*.png"))
            tot = sum(p.stat().st_size for p in pngs)
            print(f"  預覽圖 {len(pngs)} 張：共 {tot / 1048576:.1f} MB，平均 {tot / max(len(pngs), 1) / 1024:.0f} KB（快取命中 {hits}，清掉沒用到的 {pruned}）")
        print(f"  建置 {time.time() - t0:.1f} 秒")
    return out, len(data["items"])


if __name__ == "__main__":
    o, n = build(sys.argv[1] if len(sys.argv) > 1 else ROOT / "_site", verbose=True)
    print(f"✓ 唯讀版輸出到 {o}（{n} 筆）")
