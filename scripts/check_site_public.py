#!/usr/bin/env python3
"""公開輸出掃描：掃 _site（或指定資料夾）全部 JSON 與 HTML，確認沒有洩漏不公開的資料。

用法：python3 scripts/check_site_public.py [site_dir]   沒給資料夾就建到暫存資料夾（不畫圖）再掃。
build_site.py 的 CLI、check_site.py、smoke.py 唯讀版都會呼叫 scan()。

白名單獨立手寫在這裡（刻意不 import build_site 的常數：兩邊對不上就會抓到）。斷言：
  1. 沒有 data/data.json（任何位置都沒有）；JSON 檔只能是 data/lite.json、data/home.json、data/signals.json、site.json
  2. lite.json／home.json：頂層 {meta, items}；meta 鍵、每筆鍵、ai 鍵、sources 鍵都在白名單內；id／slug 不重複
  3. 沒有非公開項目（status 不是 active，或連結失效）的 id、也沒有它們的 slug 內容頁（已下架頁除外）
  4. 全部 JSON 與 HTML 文字裡，沒有任何項目的 description／eligibility／ai.tw_reason 的值（長度夠長、且不等於同一筆的白名單欄位內容）
  5. 內容頁：公開項目一頁一檔、不轉址、有 h1、有 canonical 與 og；已下架頁 noindex、不含 id 與標題；條款限制來源的頁面不含 value／AI 摘要
  6. sitemap.xml 只列首頁、公開內容頁、懶人包頁（guides/ 與「published 且項目仍公開」的 guides/<slug>；網址都不帶 .html，檔案輸出成 .html）、網址都在 siteUrl 底下；robots.txt 指向 sitemap
  7. 懶人包頁：guides/ 底下的 <slug>.html 剛好等於 guides/*.json 裡 status=published 的（其他狀態一律不出現）；
     項目仍在公開清單（lite.json）的：有 h1、canonical 在 siteUrl 底下、不 noindex、列在 guides/index.html；
     項目已不在公開清單的：只能是 noindex 的「此機會已結束」頁、不列在 index、不進 sitemap、不含官方連結
"""
import hashlib
import html
import json
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ITEM_KEYS = {"id", "slug", "category", "title", "provider", "url", "value", "prize_usd", "claim_deadline", "starts_at", "ends_at",
             "validity", "region", "mode", "location", "requires_card", "signup", "student_only", "tags", "first_seen_at",
             "last_seen_at", "featured_score", "sources", "ai"}
SOURCE_KEYS = {"name"}
AI_KEYS = {"title_zh", "summary_zh", "tw", "tw_src", "needs_company", "needs_card"}
META_KEYS = {"generated_at", "today", "bootstrap", "featured", "attribution", "history", "total", "bulk_days", "home", "sources", "warnings"}
META_SOURCE_KEYS = {"name", "status", "last_ok"}      # meta.sources[] 只有名稱、狀態、最後抓取日期
META_SOURCE_STATUS = {"ok", "fail", "stale"}
WARNING_MAX_LEN = 200
JSON_ALLOWED = {"data/lite.json", "data/home.json", "data/signals.json", "site.json"}
SECRET_KEYS = ("description", "eligibility", "tw_reason")
MIN_SECRET_LEN = {"description": 20, "eligibility": 20, "tw_reason": 10}   # 太短的字串（「請見官網」之類）容易和公開欄位撞到，不比；tw_reason 是中文短句，門檻低一點
SAMPLE_LEN = 60           # description 很長：只比開頭這麼多字（頁面就算截斷也抓得到）
SLUG_RX = re.compile(r"[0-9a-f]{12}")


def slug_of(iid):
    return hashlib.sha1(iid.encode("utf-8")).hexdigest()[:12]


def is_public(it):
    return it.get("status") == "active" and (it.get("link") or {}).get("dead") is not True


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for k, v in o.items():
            yield k
            yield from _strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from _strings(v)


def published_guide_slugs(guides_dir=None):
    """guides/*.json 裡 status=published 的 slug（獨立手寫一份，不 import guides_site）。"""
    out = set()
    for p in sorted(Path(guides_dir or ROOT / "guides").glob("*.json")):
        try:
            d = json.loads(p.read_text())
        except json.JSONDecodeError:
            continue
        if isinstance(d, dict) and d.get("status") == "published" and isinstance(d.get("guide"), dict) and SLUG_RX.fullmatch(str(d.get("slug", ""))) \
                and d["slug"] == p.stem and str(d["guide"].get("title_zh") or "").strip() and (d.get("check") or {}).get("verdict") == "pass":   # 判定同 guides_site.load_published
            out.add(d["slug"])
    return out


def scan(site, data=None, site_url=None, restricted=(), stats=None, guides_dir=None):
    """回傳違規訊息 list（空＝通過）。data：server.build_data() 的結果（有它才能比對非公開項目與不公開欄位的值）；
    site_url：預設讀 web/site.json；restricted：條款限制來源的名稱集合（有就檢查那類頁面不含 value／AI 摘要）；
    stats：給個 dict 就會填入「實際拿去搜尋的 description／eligibility／tw_reason 筆數」（排除同一筆公開欄位本來就含的），確認這個比對不是空轉。"""
    site = Path(site)
    errs = []
    if site_url is None:
        site_url = json.loads((ROOT / "web" / "site.json").read_text())["siteUrl"].rstrip("/") + "/"
    files = [p for p in site.rglob("*") if p.is_file()]
    rel = lambda p: p.relative_to(site).as_posix()  # noqa: E731
    # 1. 檔案
    for p in files:
        if p.name == "data.json":
            errs.append(f"不該有 data.json：{rel(p)}")
        if p.suffix == ".json" and rel(p) not in JSON_ALLOWED:
            errs.append(f"不在允許清單的 JSON：{rel(p)}")
    texts = {}
    for p in files:
        if p.suffix in (".json", ".html", ".js", ".xml", ".txt", ".css"):
            texts[rel(p)] = p.read_text(errors="replace")
    for r, t in texts.items():
        if r.endswith((".js", ".html")) and "data/data.json" in t:
            errs.append(f"{r} 還在引用 data/data.json")
    # 搜尋用的文字：JSON 取剖析後的字串（沒有 \" 之類跳脫）、HTML／XML 取 unescape 後的文字，再把空白壓成一格；.js／.css 是程式不比
    def plain(r, t):
        if r.endswith(".json"):
            try:
                t = "\n".join(_strings(json.loads(t)))
            except json.JSONDecodeError:
                pass
        elif r.endswith((".html", ".xml", ".txt")):
            t = html.unescape(t)
        return re.sub(r"\s+", " ", t)
    whole = {r: plain(r, t) for r, t in texts.items() if not r.endswith((".js", ".css"))}
    # 2. lite.json／home.json
    public_ids, public_slugs, items_by_id = set(), set(), {}
    for name in ("data/lite.json", "data/home.json"):
        if not (site / name).exists():
            errs.append(f"缺 {name}")
            continue
        d = json.loads(texts[name])
        if set(d) != {"meta", "items"}:
            errs.append(f"{name} 頂層鍵不是 {{meta, items}}：{sorted(d)}")
        bad = set(d.get("meta", {})) - META_KEYS
        if bad:
            errs.append(f"{name} meta 有白名單外的鍵：{sorted(bad)}")
        for s in d.get("meta", {}).get("sources") or []:
            if not isinstance(s, dict) or set(s) - META_SOURCE_KEYS or not isinstance(s.get("name"), str) or s.get("status") not in META_SOURCE_STATUS \
                    or not (s.get("last_ok") is None or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(s.get("last_ok")))):
                errs.append(f"{name} meta.sources 有白名單外的鍵或格式不對：{str(s)[:80]}")
                break
        ws = d.get("meta", {}).get("warnings")
        if ws is not None and (not isinstance(ws, list) or any(not isinstance(w, str) or len(w) > WARNING_MAX_LEN or "python3 " in w or "：" in w for w in ws)):
            errs.append(f"{name} meta.warnings 不是「短字串清單」（太長、含維運指令或冒號後的明細）")
        ids = [i.get("id") for i in d.get("items", [])]
        if len(ids) != len(set(ids)):
            errs.append(f"{name} 有重複 id")
        for i in d.get("items", []):
            extra = set(i) - ITEM_KEYS
            if extra:
                errs.append(f"{name} 項目有白名單外的鍵 {sorted(extra)}：{str(i.get('id'))[:40]}")
            if isinstance(i.get("ai"), dict) and set(i["ai"]) - AI_KEYS:
                errs.append(f"{name} ai 有白名單外的鍵 {sorted(set(i['ai']) - AI_KEYS)}：{str(i.get('id'))[:40]}")
            for s in i.get("sources") or []:
                if set(s) - SOURCE_KEYS:
                    errs.append(f"{name} sources 有白名單外的鍵 {sorted(set(s) - SOURCE_KEYS)}：{str(i.get('id'))[:40]}")
                    break
            if not SLUG_RX.fullmatch(str(i.get("slug", ""))) or slug_of(str(i.get("id"))) != i.get("slug"):
                errs.append(f"{name} slug 不是 sha1(id)[:12]：{str(i.get('id'))[:40]}")
            if name == "data/lite.json":
                public_ids.add(i.get("id"))
                public_slugs.add(i.get("slug"))
                items_by_id[i.get("id")] = i
    home_ids = {i.get("id") for i in json.loads(texts["data/home.json"]).get("items", [])} if "data/home.json" in texts else set()
    if home_ids - public_ids:
        errs.append(f"home.json 有 lite.json 沒有的項目：{len(home_ids - public_ids)} 筆")
    # 3–4. 對照原始資料
    if data is not None:
        src_items = data["items"]
        nonpub = [it for it in src_items if not is_public(it)]
        pub_src = {it["id"] for it in src_items if is_public(it)}
        if public_ids != pub_src:
            errs.append(f"lite.json 項目與公開項目不一致：多 {len(public_ids - pub_src)}、少 {len(pub_src - public_ids)}")
        pub_ids_text = "\n".join(public_ids)
        nonpub_ids = [it["id"] for it in nonpub if it["id"] not in public_ids and it["id"] not in pub_ids_text]
        blob = "\n".join(whole.values())
        for iid in nonpub_ids:
            if re.sub(r"\s+", " ", iid) in blob:
                where = next(r for r, t in whole.items() if re.sub(r"\s+", " ", iid) in t)
                errs.append(f"非公開項目的 id 出現在輸出：{iid[:50]}（{where}）")
        nonpub_slugs = {slug_of(it["id"]) for it in nonpub} - public_slugs
        for s in nonpub_slugs:
            t = texts.get(f"i/{s}.html")
            if t is not None and ("noindex" not in t or "<h1>這筆已下架</h1>" not in t):
                errs.append(f"非公開項目 {s} 的頁面不是已下架頁")
        for it in src_items:
            white = [re.sub(r"\s+", " ", v) for k, v in it.items() if k in ITEM_KEYS and isinstance(v, str)]
            ai = it.get("ai") or {}
            white += [re.sub(r"\s+", " ", v) for k, v in ai.items() if k in AI_KEYS and isinstance(v, str)]
            for key, val in [("description", it.get("description")), ("eligibility", it.get("eligibility")), ("tw_reason", ai.get("tw_reason"))]:
                if not isinstance(val, str) or len(val.strip()) < MIN_SECRET_LEN[key]:
                    continue
                full = re.sub(r"\s+", " ", val.strip())
                for probe in dict.fromkeys([full[:SAMPLE_LEN], full[-SAMPLE_LEN:]]):   # 開頭與結尾各取一段（開頭常和公開的 value 重疊，結尾才是只有原文才有的）
                    if any(probe in w or (w in probe and 2 * len(w) >= len(probe)) for w in white):
                        continue   # 這段本來就是同一筆的某個公開欄位的內容（例如 value 是 description 的開頭、summary 與 description 相同）
                    if stats is not None:
                        stats[key] = stats.get(key, 0) + 1
                    if probe in blob:
                        where = next(r for r, t in whole.items() if probe in t)
                        errs.append(f"{key} 的值出現在輸出：{probe[:30]!r}（{it['id']}；{where}）")
        # 條款限制來源的頁面：不含 value、AI 摘要；沒有專屬預覽圖、og:image 用 default.png
        for it in src_items:
            names = {s.get("name") for s in it.get("sources") or [] if isinstance(s, dict)}
            if it["id"] in public_ids and restricted and names and names <= set(restricted):
                s = slug_of(it["id"])
                t = whole.get(f"i/{s}.html", "")
                for label, val in (("value", it.get("value")), ("ai.summary_zh", (it.get("ai") or {}).get("summary_zh")), ("ai.title_zh", (it.get("ai") or {}).get("title_zh"))):
                    if isinstance(val, str) and len(val) >= 4 and val != it.get("title") and re.sub(r"\s+", " ", val) in t:
                        errs.append(f"條款限制來源的頁面含 {label}：{it['id'][:40]}")
                if (site / "i" / f"{s}.png").exists() or "share/default.png" not in texts.get(f"i/{s}.html", ""):
                    errs.append(f"條款限制來源有專屬預覽圖或 og:image 不是 default.png：{it['id'][:40]}")
    # 5. 內容頁
    page_slugs = {Path(r).stem for r in texts if r.startswith("i/") and r.endswith(".html")}
    for s in public_slugs - page_slugs:
        errs.append(f"公開項目缺內容頁：{s}")
    for s in page_slugs:
        t = texts[f"i/{s}.html"]
        if "http-equiv=\"refresh\"" in t or "location.replace" in t:
            errs.append(f"i/{s}.html 還在轉址")
        if s in public_slugs:
            for need in ("<h1>", 'rel="canonical"', 'property="og:image"', 'property="og:title"', "前往官方" if "前往官方" in t else "回到列表"):
                if need not in t:
                    errs.append(f"i/{s}.html 缺 {need}")
                    break
            if "noindex" in t:
                errs.append(f"公開內容頁不該 noindex：i/{s}.html")
            if f'rel="canonical" href="{site_url}i/{s}"' not in t or f'property="og:url" content="{site_url}i/{s}"' not in t:
                errs.append(f"i/{s}.html 的 canonical／og:url 不是 siteUrl 底下不帶 .html 的 i/{s}")
        else:
            if "noindex" not in t or "<h1>這筆已下架</h1>" not in t:
                errs.append(f"i/{s}.html 不是公開項目也不是已下架頁")
    # 7. 懶人包頁（只有 published 的上架）
    pub_guides = published_guide_slugs(guides_dir)
    guide_files = {Path(r).stem for r in texts if r.startswith("guides/") and r.endswith(".html") and r.count("/") == 1}
    if "guides/index.html" not in texts:
        errs.append("缺 guides/index.html")
    if guide_files - {"index"} != pub_guides:
        errs.append(f"guides/ 的頁面不等於 published 的懶人包：多 {len(guide_files - {'index'} - pub_guides)}、少 {len(pub_guides - guide_files)}")
    live_guides = pub_guides & public_slugs            # 項目還在公開清單的懶人包才上架
    ended_guides = pub_guides - public_slugs           # 項目已下架、過期或連結失效：只留「此機會已結束」頁
    index_html = texts.get("guides/index.html", "")
    index_links = set(re.findall(r'<h2><a href="([0-9a-f]{12})"', index_html))
    if index_links != live_guides & guide_files:
        errs.append(f"guides/index.html 列出的懶人包不等於「published 且項目仍公開」的：多 {len(index_links - live_guides)}、少 {len((live_guides & guide_files) - index_links)}")
    for s in live_guides & guide_files:
        t = texts[f"guides/{s}.html"]
        if "<h1>" not in t or "noindex" in t or f'rel="canonical" href="{site_url}guides/{s}"' not in t:
            errs.append(f"guides/{s}.html 缺 h1、被 noindex 或 canonical 不是 siteUrl 底下不帶 .html 的 guides/{s}")
    for s in ended_guides & guide_files:
        t = texts[f"guides/{s}.html"]
        if "noindex" not in t or "<h1>此機會已結束</h1>" not in t or "前往官方公告" in t or 'rel="canonical"' in t:
            errs.append(f"guides/{s}.html 項目已不公開，卻不是 noindex 的「此機會已結束」頁（或還有官方連結、canonical）")
    # 8. 站內網址都不帶 .html：相對連結、指向 siteUrl 的絕對網址（canonical／og:url／連結）、分享網址的程式碼（外部官方連結不管）
    site_rx = re.escape(site_url)
    for r, t in texts.items():
        if r.endswith(".html"):
            for m in re.finditer(r'(?:href|src|content)="([^"]*)"', t):
                u = html.unescape(m.group(1))
                if re.search(r"\.html(?:[?#]|$)", u) and (not re.match(r"[a-z][a-z0-9+.-]*:|//", u, re.I) or re.match(site_rx, u)):
                    errs.append(f"{r} 有帶 .html 的站內網址：{u[:80]}")
                    break
        elif r.endswith(".js") and re.search(r"i/\$\{[^}]*\}\.html", t):
            errs.append(f"{r} 產生帶 .html 的分享網址")
    # 6. sitemap／robots
    if "sitemap.xml" not in texts:
        errs.append("缺 sitemap.xml")
    else:
        try:
            ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
            locs = [u.findtext("s:loc", namespaces=ns) for u in ET.fromstring(texts["sitemap.xml"]).findall("s:url", ns)]
            want = {site_url, f"{site_url}guides/"} | {f"{site_url}i/{s}" for s in public_slugs} | {f"{site_url}guides/{s}" for s in live_guides}
            if set(locs) != want or len(locs) != len(want):
                errs.append(f"sitemap.xml 的網址不是「首頁＋公開內容頁＋懶人包頁」：多 {len(set(locs) - want)}、少 {len(want - set(locs))}")
        except ET.ParseError as e:
            errs.append(f"sitemap.xml 不是合法 XML：{e}")
    rb = texts.get("robots.txt")
    if rb is None or f"Sitemap: {site_url}sitemap.xml" not in rb:
        errs.append("robots.txt 缺或沒指向 sitemap")
    return errs


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    import server
    from fetch.restricted import restricted_sources
    data = server.build_data()
    if argv:
        site = Path(argv[0])
    else:
        from scripts import build_site
        tmp = tempfile.TemporaryDirectory()
        site = Path(tmp.name) / "site"
        build_site.build(site, token="", images=False)
    stats = {}
    errs = scan(site, data, restricted=restricted_sources(data), stats=stats)
    n = sum(1 for _ in Path(site).rglob("*") if _.is_file())
    if errs:
        print(f"✗ 公開輸出掃描：{len(errs)} 項違規（掃 {n} 個檔案）")
        for x in errs[:30]:
            print("  -", x)
        return 1
    print(f"✓ 公開輸出掃描：{n} 個檔案，沒有 data.json、白名單外欄位、非公開項目、description／eligibility／tw_reason 的值"
          f"（實際比對 description {stats.get('description', 0)}、eligibility {stats.get('eligibility', 0)}、tw_reason {stats.get('tw_reason', 0)} 筆）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
