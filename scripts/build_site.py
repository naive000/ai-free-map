#!/usr/bin/env python3
"""產生 GitHub Pages 唯讀版：web/ ＋ 前端用到的資料 → 輸出資料夾（預設 _site/）。

- index.html 加上 data-static="1"：前端改讀靜態 JSON、關掉覆核編輯、分流存 localStorage
- 公開資料只送白名單欄位（下面的 PUBLIC_KEYS 等）、只送公開項目（status=active 且連結沒失效）；不產生 data/data.json
- data/signals.json：AI 動態（沒有就給空的）
- data/lite.json：公開項目的白名單資料（檔名沿用 lite.json，前端與測試不必改名）；每筆 item 加 slug（sha1(id)[:12]）
- data/home.json：手機首屏用的極小資料（meta 必要欄位＋今日精選＋本週新增前 20 筆＋即將截止前 15 筆，鍵同 lite；
  meta.home 放分類入口與狀態列筆數）。前端先載它立刻畫首屏，再背景載 lite.json 補齊；index.html 加 preload 提早抓
- i/<slug>.html：公開項目的內容頁（scripts/site_pages.py；不轉址、不靠 JS）；已下架的舊 slug（分享索引或資料裡有、但不公開）留一張
  noindex 的「已下架」頁；i/<slug>.png（預覽圖）只給公開且非條款限制來源的項目（限制來源的 og:image 用 share/default.png）
- sitemap.xml（首頁＋內容頁）、robots.txt：網址由 web/site.json 的 siteUrl 組出，換網址只改那一處
- 預覽圖快取（.cache/share）建置結束後會刪掉這次沒用到的 .png，大小有上限
- index.html 的 og:image／og:url 依 web/site.json 的 siteUrl 填入
- web/site.json 的 cfBeaconToken 非空時，頁面插入 Cloudflare Web Analytics（本機 server 版不插）

用法：python3 scripts/build_site.py [輸出資料夾]   建完會跑 scripts/check_site_public.py 掃輸出（有違規就非 0）
"""
import collections
import datetime as dt
import gzip
import hashlib
import html as htmllib
import json
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server  # noqa: E402
from fetch.restricted import restricted_sources, tos_restricted_item  # noqa: E402
from scripts import guides_site, make_share, site_pages  # noqa: E402

# 公開欄位白名單：要加欄位，這裡與 scripts/check_site_public.py（獨立手寫的一份）要一起改
PUBLIC_KEYS = ["id", "slug", "category", "title", "provider", "url", "value", "prize_usd", "claim_deadline", "starts_at", "ends_at",
               "validity", "region", "mode", "location", "requires_card", "signup", "student_only", "tags", "first_seen_at",
               "last_seen_at", "featured_score"]
PUBLIC_SOURCE_KEYS = ["name"]
PUBLIC_AI_KEYS = ("title_zh", "summary_zh", "tw", "tw_src", "needs_company", "needs_card")   # tw_src：官方頁判讀的標記（"official"），tw_reason 不公開
PUBLIC_META_KEYS = ["generated_at", "today", "bootstrap", "featured", "attribution", "history"]   # lite.json 的 meta（再加 total、bulk_days、sources、warnings）
PUBLIC_WARNING_MAX = 10
PUBLIC_WARNING_LEN = 200
LITE_GZIP_LIMIT = 400 * 1024
HOME_GZIP_LIMIT = 30 * 1024
HOME_META_KEYS = ["generated_at", "today", "featured", "attribution"]
HOME_FRESH_N = 20        # 本週新增先給前幾筆（= ledger.js 的 PAGE_NEW）
HOME_DUE_N = 15          # 即將截止：側欄列 10 筆，多給幾筆當緩衝（看的人日期比建置日晚時）
BULK_DAY_MIN = 150       # 同 featured.py／ledger.js：同一天首次出現 >= 這個數＝整批匯入，不算「新增」
HOME_PRELOAD = '<link rel="preload" href="data/home.json" as="fetch" crossorigin>\n'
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


def is_public(it):
    """公開項目：status=active 且連結沒被判失效（失效的前端本來就不列；公開檔不帶 status／link，所以建置時就先濾掉）。"""
    return it.get("status") == "active" and (it.get("link") or {}).get("dead") is not True


def public_sources(sources):
    """公開的來源狀態：只留名稱、狀態（ok／fail／stale）與最後抓取日期。
    stale＝這次抓取失敗但沿用上一份輸出（資料還在、可能過時）；fail＝失敗且沒有可沿用的。
    last_ok：ok 時是這次抓取日；失敗時是上次成功的日期（不知道就 None）。筆數、耗時、錯誤訊息一律不公開。"""
    out = []
    for s in sources or []:
        if not isinstance(s, dict) or not isinstance(s.get("name"), str) or not s["name"]:
            continue
        ok = s.get("status") == "ok"
        d = s.get("at") if ok else s.get("last_ok")
        out.append({"name": s["name"], "status": "ok" if ok else "stale" if s.get("used_snapshot") else "fail",
                    "last_ok": str(d)[:10] if isinstance(d, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", d) else None})
    return out


def public_warning(w):
    """公開的品質警告：只留一句摘要。冒號後面的明細（項目 id、標題）和「跑 python3 …」之類的維運指示都不公開。"""
    t = str(w.get("msg") if isinstance(w, dict) else w)
    t = t.split("：")[0].split("；跑 ")[0].strip()
    return t[:PUBLIC_WARNING_LEN]


def public_item(it):
    """只留白名單欄位（含巢狀的 ai、sources）。"""
    o = {k: it[k] for k in PUBLIC_KEYS if k in it}
    if isinstance(it.get("ai"), dict):
        o["ai"] = {k: v for k, v in it["ai"].items() if k in PUBLIC_AI_KEYS}
    if isinstance(it.get("sources"), list):
        o["sources"] = [{k: s[k] for k in PUBLIC_SOURCE_KEYS if k in s} for s in it["sources"] if isinstance(s, dict)]
    return o


def bulk_days(items):
    """同一天首次出現 >= BULK_DAY_MIN 筆＝整批匯入日（算在全部項目上；公開檔只有一部分，所以建置時算好帶給前端）。"""
    per_day = collections.Counter(str(it.get("first_seen_at") or "")[:10] for it in items)
    return sorted(d for d, n in per_day.items() if d and n >= BULK_DAY_MIN)


def home_payload(data):
    """手機首屏資料：判斷規則同 ledger.js（_live／_tw／_new／即將截止），只是在建置時先算好。
    items 只放首屏會畫的項目；meta.home 放整體筆數（分類入口、狀態列），因為前端這時還沒有全部項目。"""
    meta = data["meta"]
    today = dt.date.fromisoformat(meta.get("today") or dt.date.today().isoformat())
    bulk = bulk_days(data["items"])

    def days_left(it):
        dl = it.get("claim_deadline")
        return (dt.date.fromisoformat(dl[:10]) - today).days if dl else None

    def live(it):
        d = days_left(it)
        return it.get("status") == "active" and (it.get("link") or {}).get("dead") is not True and (d is None or d >= 0)

    fs = lambda it: it["featured_score"] if isinstance(it.get("featured_score"), (int, float)) else -1  # noqa: E731
    base = [it for it in data["items"] if live(it) and (it.get("ai") or {}).get("tw") != "no"]   # 預設可見（不含台灣不可）
    feat_ids = meta.get("featured") or []
    feat = set(feat_ids)
    week_ago = (today - dt.timedelta(days=7)).isoformat()
    fresh = [it for it in base if it["id"] not in feat and week_ago <= str(it.get("first_seen_at") or "")[:10] <= today.isoformat()
             and str(it["first_seen_at"])[:10] not in bulk]
    fresh.sort(key=lambda it: (str(it["first_seen_at"]), fs(it)), reverse=True)
    due = [it for it in base if days_left(it) is not None and days_left(it) <= 14]
    due.sort(key=lambda it: (days_left(it), -fs(it)))
    cats = collections.Counter(it["category"] for it in base)
    pick, seen = [], set()
    for it in [x for x in data["items"] if x["id"] in feat] + fresh[:HOME_FRESH_N] + due[:HOME_DUE_N]:
        if it["id"] not in seen:
            seen.add(it["id"])
            pick.append(it)
    out_meta = {k: meta[k] for k in HOME_META_KEYS if k in meta}
    out_meta["bulk_days"] = bulk
    out_meta["home"] = {"base": len(base), "cats": dict(cats), "soon7": sum(1 for it in base if days_left(it) is not None and days_left(it) <= 7),
                        "due14": len(due), "fresh": len(fresh), "fresh_n": min(len(fresh), HOME_FRESH_N)}
    return {"meta": out_meta, "items": [public_item(it) for it in pick]}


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


def render_item_page(it, site_url, site_name="AI 情報儀表板", token="", today="", restricted=False):
    """公開項目的內容頁（it 要是 public_item 的輸出）。"""
    return add_beacon(site_pages.render_item_page(it, site_url, site_name, today, restricted), token)


def render_gone_page(site_url, site_name="AI 情報儀表板", token=""):
    return add_beacon(site_pages.render_gone_page(site_url, site_name), token)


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
    if site_url and path.name == "index.html":   # 首頁 canonical（內容頁的 canonical 由 site_pages 產生，都從 siteUrl 組）
        html = html.replace("</title>\n", f'</title>\n<link rel="canonical" href="{htmllib.escape(site_url, quote=True)}">\n', 1)
    if site_url:
        html = patch_og(html, site_url, required=path.name == "index.html")
    if path.name == "index.html":   # 提早抓首屏資料（不等 ledger.js 執行）；ledger.js 的 fetch 會吃到這份 preload
        anchor = '<link rel="stylesheet" href="ledger.css">\n'
        assert html.count(anchor) == 1, "index.html 少了 ledger.css 的 <link>，build_site 要跟著改"
        html = html.replace(anchor, HOME_PRELOAD + anchor)
    path.write_text(add_beacon(html, token))


def build(out, token=None, images=True, cache_dir=None, verbose=False, share_index=SHARE_INDEX, site_url=None):
    """token=None 讀 web/site.json；images=False 跳過 PNG（只給測試用）；site_url 給了就蓋過 web/site.json 的 siteUrl（測試換網址用，
    輸出的 site.json 也跟著改）。"""
    t0 = time.time()
    out = Path(out)
    site = load_site()
    if token is None:
        token = site.get("cfBeaconToken") or ""
    beacon_tag(token)  # 先驗 token，不合法就在動檔案前 raise
    if site_url:
        site = {**site, "siteUrl": site_url}
    site_url = site["siteUrl"].rstrip("/") + "/"
    site_name = site.get("siteName") or "AI 情報儀表板"
    if cache_dir is None:
        cache_dir = ROOT / ".cache" / "share"
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "web", out)
    if site_url != load_site()["siteUrl"].rstrip("/") + "/":
        (out / "site.json").write_text(json.dumps(site, ensure_ascii=False, indent=2) + "\n")
    for name in ("index.html", "tool.html"):
        if name == "index.html" or (out / name).exists():
            patch_page(out / name, token, site_url)
    (out / "data").mkdir()
    data = server.build_data()
    add_slugs(data["items"])
    pub = [it for it in data["items"] if is_public(it)]   # 只有公開項目進公開檔、內容頁、預覽圖、sitemap
    pub_ids = {it["id"] for it in pub}
    featured = [i for i in (data["meta"].get("featured") or []) if i in pub_ids]
    meta = {k: data["meta"][k] for k in PUBLIC_META_KEYS if k in data["meta"]}
    meta.update(featured=featured, total=len(pub), bulk_days=bulk_days(data["items"]),
                sources=public_sources(data["meta"].get("sources")),
                warnings=[x for x in (public_warning(w) for w in (data["meta"].get("warnings") or [])[:PUBLIC_WARNING_MAX]) if x])
    lite = {"meta": meta, "items": [public_item(it) for it in pub]}
    (out / "data" / "lite.json").write_text(json.dumps(lite, ensure_ascii=False, separators=(",", ":")))
    home = home_payload({"meta": {**data["meta"], "featured": featured}, "items": data["items"]})
    (out / "data" / "home.json").write_text(json.dumps(home, ensure_ascii=False, separators=(",", ":")))
    try:
        sig = json.loads(server.SIGNALS.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        sig = {"items": [], "sources": [], "missing": True}
    (out / "data" / "signals.json").write_text(json.dumps(sig, ensure_ascii=False, separators=(",", ":")))
    (out / ".nojekyll").write_text("")
    # 內容頁、已下架頁、預覽圖、sitemap、robots
    (out / "i").mkdir()
    (out / "share").mkdir()
    restricted = restricted_sources(data)
    today = data["meta"].get("today", "")
    for it in pub:
        page = render_item_page(public_item(it), site_url, site_name, token, today, tos_restricted_item(it, restricted))
        (out / "i" / f"{it['slug']}.html").write_text(page)
    pub_slugs = {it["slug"] for it in pub}
    old = {it["slug"] for it in data["items"]} - pub_slugs   # 資料裡有、但不公開（消失、過期、連結失效）
    for s, iid in load_share_index(share_index).items():   # 分享索引：曾經出現過的 slug（含已從資料移除的）
        if re.fullmatch(r"[0-9a-f]{12}", s) and slug_of(iid) == s and s not in pub_slugs:
            old.add(s)
    gone_page = render_gone_page(site_url, site_name, token)
    for s in sorted(old):
        (out / "i" / f"{s}.html").write_text(gone_page)
    (out / "sitemap.xml").write_text(site_pages.render_sitemap(site_url, pub, str(today)[:10]))
    (out / "robots.txt").write_text(site_pages.render_robots(site_url))
    (out / "404.html").write_text(add_beacon(site_pages.render_not_found(site_url, site_name), token))   # 找不到的網址回真的 404，不回首頁
    guides_site.build(out, site_url, site_name, pub, lambda h: add_beacon(h, token), turnstile_key=site.get("turnstileSiteKey") or "", contact_email=site.get("contactEmail") or "")   # 懶人包頁＋候補表單，並補進 sitemap
    imaged = [it for it in pub if not tos_restricted_item(it, restricted)]   # 預覽圖：條款限制來源不畫（圖上有 AI 一句話摘要）
    hits = pruned = 0
    if images:
        make_share.check_ready()  # 沒 Pillow 或沒字型就在這裡 raise
        for it in imaged:
            hits += bool(make_share.render_cached(it, out / "i" / f"{it['slug']}.png", cache_dir))
        make_share.render_default(out / "share" / "default.png", site_name, len(pub), data["meta"].get("today", ""))
        pruned = make_share.prune_cache(cache_dir, {make_share.cache_name(it) for it in imaged})
    if verbose:
        for n in ("home.json", "lite.json"):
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
    print(f"✓ 唯讀版輸出到 {o}（資料 {n} 筆）")
    from scripts import check_site_public  # noqa: E402
    sys.exit(check_site_public.main([str(o)]))
