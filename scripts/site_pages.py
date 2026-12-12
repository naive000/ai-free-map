"""公開內容頁（i/<slug>.html 檔，對外網址是不帶 .html 的 i/<slug>）、已下架頁、sitemap.xml、robots.txt 的產生器（純函式，build_site.py 呼叫）。

- 內容頁不轉址、不靠 JS：標題、重點、能拿到什麼、截止日、地區、門檻、來源、最後確認日、官方連結都在 HTML 裡。
  只用公開白名單欄位（傳進來的 it 要先過 build_site.public_item）。
- 條款限制來源（restricted=True）：只放名稱、日期、官方連結。
- 已下架頁：不放 id、標題，加 noindex。
- 網址一律由呼叫端傳入的 site_url（web/site.json 的 siteUrl）組出；頁內的 CSS 與「回到列表」用相對路徑（../），換網址或換根目錄都不用改。
- 對外網址（canonical、og:url、sitemap、分享連結）一律不帶 .html；站內連結也不帶（i/<slug> 底下的 ../ 會解到根目錄）。
"""
import html as htmllib
import re
from xml.sax.saxutils import escape as xml_escape

import s2t_table

CATS = {"credit": ("額度", "mint"), "startup": ("新創方案", "yellow"), "hackathon": ("比賽", "pink"),
        "grant": ("補助就業", "bone"), "deal": ("折扣", "coral"), "checkin": ("簽到積分", "sky")}   # 同 web/ledger.js 的 CATS
REGION_LABEL = {"global": "全球／線上", "taiwan": "台灣", "india": "印度", "china": "中國", "us": "美國", "canada": "加拿大", "uk": "英國",
                "europe": "歐洲", "asia": "亞洲", "multi": "多國（限部分國家）", "other": "其他地區", "unknown": "未標示"}
MODE_LABEL = {"online": "線上", "offline": "線下", "hybrid": "混合"}
TW_LABEL = {"yes": "可以", "no": "不可", "unk": "未確認"}
AI_NOTE = "AI 整理，以官方為準"
SVG_IC = {
    "yes": '<svg class="ic ic-yes" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7"/><path class="ck" d="M4.6 8.3l2.2 2.2 4.6-4.8"/></svg>',
    "no": '<svg class="ic ic-no" viewBox="0 0 16 16" aria-hidden="true"><rect x="1.8" y="1.8" width="12.4" height="12.4"/><path d="M5.2 5.2l5.6 5.6M10.8 5.2l-5.6 5.6"/></svg>',
    "unk": '<svg class="ic ic-unk" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7"/><circle class="dot" cx="8" cy="8" r="1.1"/></svg>',
    "go": '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.5h6.5V10M12.3 3.7L4 12"/></svg>',
}
BRAND_MARK = ('<span class="mk"><svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-linecap="round" '
              'stroke-linejoin="round"><circle cx="8" cy="8" r="6"/><path d="M10.6 5.4L9 9 5.4 10.6 7 7z"/></svg></span>')
THEME_JS = ("<script>(function(){var r=document.documentElement;try{var s=localStorage.getItem('aic-theme');"
            "if(s==='light'||s==='dark')r.setAttribute('data-theme',s)}catch(e){}"
            "var t=r.getAttribute('data-theme');if(t?t==='dark':matchMedia('(prefers-color-scheme: dark)').matches)r.setAttribute('data-dark','')})();</script>")


def e(x):
    return htmllib.escape(str(x), quote=True)


def safe_url(u):
    return u if re.match(r"https?://", str(u or ""), re.I) else ""


def _trad(s):
    return s2t_table.to_trad(str(s)) if s else ""


def _page(site_url, site_name, title, desc, body, *, canonical=None, image=None, noindex=False, og_type="article", extra_css=()):
    """共同外殼。css 用相對路徑；canonical／og 用 site_url。extra_css：多載入的樣式表（相對路徑，例如 ../guides.css）。"""
    head = [
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">',
        f"<title>{e(title)}</title>",
        f'<meta name="description" content="{e(desc)}">',
        '<meta name="color-scheme" content="light dark">',
        '<meta name="theme-color" content="#131313" media="(prefers-color-scheme: dark)">',
        '<meta name="theme-color" content="#f3f1ea" media="(prefers-color-scheme: light)">',
    ]
    if noindex:
        head.append('<meta name="robots" content="noindex">')
    if canonical:
        head += [f'<link rel="canonical" href="{e(canonical)}">', f'<meta property="og:url" content="{e(canonical)}">']
    head += [
        f'<meta property="og:title" content="{e(title)}">',
        f'<meta property="og:description" content="{e(desc)}">',
        f'<meta property="og:image" content="{e(image or site_url + "share/default.png")}">',
        '<meta property="og:image:width" content="1200">',
        '<meta property="og:image:height" content="630">',
        f'<meta property="og:type" content="{og_type}">',
        f'<meta property="og:site_name" content="{e(site_name)}">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    return ('<!DOCTYPE html>\n<html lang="zh-Hant">\n<head>\n' + "\n".join(head) + "\n" + THEME_JS
            + '\n<link rel="stylesheet" href="../ledger.css">\n<link rel="stylesheet" href="../page.css">\n'
            + "".join(f'<link rel="stylesheet" href="{e(c)}">\n' for c in extra_css) + '</head>\n<body>\n'
            f'<header class="top"><div class="wrap top-row"><a class="brand" href="../">{BRAND_MARK}{e(site_name)}</a></div></header>\n'
            + body + "\n</body>\n</html>\n")


def _facts(rows):
    return "".join(f'<div{" class=\"wide\"" if wide else ""}><dt>{e(k)}</dt><dd>{v}</dd></div>' for k, v, wide in rows if v)


def _tri(v, yes, no, unknown="官方未載明"):
    return yes if v is True else no if v is False else unknown


def render_item_page(it, site_url, site_name="AI 情報儀表板", today="", restricted=False):
    """內容頁。it 要是 public_item 的輸出（只有白名單欄位）。條款限制來源沒有專屬預覽圖（圖上會有一句話摘要），og:image 用 share/default.png。"""
    ai = it.get("ai") or {}
    cat_label, cat_c = CATS.get(it.get("category"), (it.get("category") or "", "bone"))
    slug = it["slug"]
    page_url = f"{site_url}i/{slug}"   # 對外網址不帶 .html（Cloudflare Pages 會把 /x.html 308 到 /x，GitHub Pages 兩種都回），檔案仍輸出成 .html
    title_orig = it.get("title") or ""
    provider = it.get("provider") or ""
    url = safe_url(it.get("url"))
    dl = (it.get("claim_deadline") or "")[:10]
    dl_txt = (f"{dl}（已截止）" if today and dl < today else dl) if dl else "資料沒有標示截止日，請看官方頁面"
    period = ((f"{it['starts_at'][:10]} → {it['ends_at'][:10]}" if it.get("ends_at") else f"{it['starts_at'][:10]} 起") if it.get("starts_at")
              else (f"至 {it['ends_at'][:10]}" if it.get("ends_at") else ""))
    src_names = "、".join(dict.fromkeys(s["name"] for s in it.get("sources") or [] if s.get("name")))
    first, last = (it.get("first_seen_at") or "")[:10], (it.get("last_seen_at") or "")[:10]
    if restricted:   # 條款限制來源：只放名稱、日期、連結
        title = title_orig
        summary = ""
        desc = f"{title_orig}：名稱、日期與官方連結，詳情請看官方頁面。"
        rows = [("截止日", e(dl_txt), False), ("活動期間", e(period), False), ("來源", e(src_names), False), ("最後確認", f'<span class="mono">{e(last)}</span>', False)]
        note = "這筆只列名稱、日期與官方連結，詳情以官方為準。"
    else:
        title = ai.get("title_zh") or title_orig
        summary = ai.get("summary_zh") or ""
        value = _trad(it["value"]) if it.get("value") else ("獎金未公布" if it.get("category") == "hackathon" else "詳見官方頁面")
        desc = summary or value
        tw = {"yes": "yes", "no": "no"}.get(ai.get("tw"), "unk")
        card = it["requires_card"] if it.get("requires_card") is not None else ai.get("needs_card")
        region = "、".join(REGION_LABEL.get(r, r) for r in it.get("region") or []) or "未標示"
        place = "　".join(x for x in [MODE_LABEL.get(it.get("mode")), it.get("location")] if x)
        tw_html = f'<b class="tw {tw}">{SVG_IC[tw]}{TW_LABEL[tw]}</b>' + ('<abbr class="ai" title="AI 整理，以官方為準">AI</abbr>' if ai else "")
        rows = [
            ("能拿到什麼", e(value), True),
            ("截止日", e(dl_txt), False),
            ("活動期間", e(period), False),
            ("額度有效期", e(_trad(it.get("validity"))), False),
            ("地區", e(region), False),
            ("形式／地點", e(place), False),
            ("台灣人拿得到嗎", tw_html, False),
            ("要公司嗎", e(_tri(ai.get("needs_company"), "需要公司", "不用，個人即可")), False),
            ("要信用卡嗎", e(_tri(card, "需要", "不用")), False),
            ("限學生嗎", e("只限學生申請" if it.get("student_only") is True else "未標示限學生"), False),
            ("提供者", e(provider), False),
            ("來源", e(src_names), False),
            ("最後確認", f'<span class="mono">{e(last)}</span>（首次收錄 {e(first)}）', False),
        ]
        note = "內容由 AI 整理，可能有誤，申請前請以官方頁面為準。"
    orig = f'<p class="orig">原文標題：{e(title_orig)}</p>' if (not restricted and title_orig.strip() != title.strip()) else ""
    go = (f'<a class="btn primary" href="{e(url)}" target="_blank" rel="noopener noreferrer">前往官方{SVG_IC["go"]}</a>' if url else "")
    body = f"""<main class="pg">
<p class="crumb"><a href="../">← 回到列表</a></p>
<article>
<p class="kick"><span class="tile c-{cat_c}">{e(cat_label)}</span><span>{e(provider)}</span></p>
<h1>{e(title)}</h1>
{orig}{f'<p class="lede">{e(summary)}</p>' if summary else ""}
<dl class="facts">{_facts(rows)}</dl>
<div class="acts">{go}<a class="btn" href="../">回到列表</a></div>
<p class="disc"><strong>{AI_NOTE}。</strong>{e(note)}</p>
</article>
</main>
<footer class="foot"><div class="wrap"><p>{e(site_name)}：每天整理可以免費拿的 AI 額度、比賽與補助。<a href="../">回到列表</a></p></div></footer>"""
    img = f"{site_url}share/default.png" if restricted else f"{site_url}i/{slug}.png"
    return _page(site_url, site_name, f"{title}｜{site_name}", desc, body, canonical=page_url, image=img)


def render_gone_page(site_url, site_name="AI 情報儀表板"):
    """已下架的舊連結：不放 id、標題；noindex；回首頁。"""
    body = f"""<main class="pg">
<article>
<h1>這筆已下架</h1>
<p class="lede">這筆資料已從來源消失、過期或連結失效，所以不再列出。</p>
<div class="acts"><a class="btn primary" href="../">回到首頁，看目前有效的項目</a></div>
<p class="disc">本站每天更新，目前有效的項目請回首頁查看。</p>
</article>
</main>"""
    return _page(site_url, site_name, f"已下架｜{site_name}", "這筆資料已下架。回到首頁看目前有效的項目。", body, noindex=True, og_type="website")


def render_not_found(site_url, site_name="AI 情報儀表板"):
    """404.html：找不到的網址（Cloudflare Pages／GitHub Pages 都會用它回 404，避免整站回首頁變成 soft 404）。
    會在任意深度的網址下顯示，所以樣式與連結一律用 site_url 開頭的絕對網址。noindex。"""
    body = """<main class="pg">
<article>
<h1>找不到這個頁面</h1>
<p class="lede">網址可能打錯了，或這個頁面已經不存在。</p>
<div class="acts"><a class="btn primary" href="../">回到首頁，看目前有效的項目</a></div>
</article>
</main>"""
    html = _page(site_url, site_name, f"找不到頁面｜{site_name}", "找不到這個頁面。回到首頁看目前有效的項目。", body, noindex=True, og_type="website")
    return html.replace('href="../', f'href="{e(site_url)}')


def sitemap_url(loc, lastmod=""):
    """sitemap 的一筆 <url>（guides_site.py 補懶人包頁時也用這個）。"""
    lm = f"<lastmod>{xml_escape(lastmod)}</lastmod>" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", lastmod or "") else ""
    return f"<url><loc>{xml_escape(loc)}</loc>{lm}</url>"


def render_sitemap(site_url, items, home_lastmod=""):
    """只列首頁與內容頁；lastmod 用 last_seen_at。懶人包頁由 guides_site.build 在這之後補進去。"""
    url = sitemap_url
    rows = [url(site_url, home_lastmod)] + [url(f"{site_url}i/{it['slug']}", (it.get("last_seen_at") or "")[:10]) for it in items]
    return '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(rows) + "\n</urlset>\n"


def render_robots(site_url):
    return f"User-agent: *\nAllow: /\n\nSitemap: {site_url}sitemap.xml\n"
