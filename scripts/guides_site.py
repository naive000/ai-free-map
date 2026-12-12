"""懶人包頁：guides/*.json 裡 status=="published"、而且對應的項目仍在公開清單（public_items）裡的才上架，
輸出 <out>/guides/index.html（列表＋候補表單）與 <out>/guides/<slug>.html。

- 項目已下架、過期或連結失效（不在 public_items 裡）的懶人包：不列在 index、不進 sitemap，頁面改成「此機會已結束」＋noindex
  （只留頁面不刪：已經被分享出去的舊連結不會 404；頁面不放標題與內容，也不放官方連結）。

- 只用公開欄位：標題、一句話、誰能申請、能拿到什麼、截止、步驟、要準備什麼、常見卡關、claims 的 text＋verdict、核對日期。
  不放 claims 的 reason／quote、check.mechanical／check.ai、模型名稱、項目 id（reason 常夾官方頁原文；quote 只存在本機 .cache/guides/）。
- 網址（canonical／og）由呼叫端傳入的 site_url 組出；css 與頁間連結一律相對路徑。
- 候補表單（B）：預設就是停用的「候補登記即將開放」。只有 turnstile_key 非空時才輸出送出用的 JS（guides/waitlist.js）；
  JS 先對 ../api/waitlist 發 GET 探測，後端（Cloudflare Pages Function）回 {"waitlist":"open","ready":true} 才啟用並載入 Turnstile。
  GitHub Pages 沒有 Functions，探測會 404，表單就維持「即將開放」，不會假裝成功。
- 建置後把這些頁補進 sitemap.xml（build_site.py 寫完 sitemap 後呼叫 build()）。
"""
import json
import re
from pathlib import Path

from scripts import site_pages
from scripts.site_pages import e, safe_url

ROOT = Path(__file__).resolve().parent.parent
GUIDES_DIR = ROOT / "guides"
SLUG_RX = re.compile(r"[0-9a-f]{12}")
KEY_RX = re.compile(r"[0-9A-Za-z_-]{1,100}")
CONTACT_RX = re.compile(r"[A-Za-z0-9._+-]{1,64}@[A-Za-z0-9.-]{1,200}\.[A-Za-z]{2,}")   # web/site.json 的 contactEmail（要求刪除候補 email 的聯絡信箱，會公開）
VERDICT_LABEL = {"supported": "與官方頁相符", "unsupported": "官方頁找不到依據", "contradicted": "與官方頁不符"}
NOT_STATED = "官方頁未載明"
CHECK_NOTE = "由另一個 AI 逐條對照官方頁核對"
AI_NOTE = "AI 整理，以官方公告為準"
# 候補表單的興趣選項：value 要和 functions/api/waitlist.js 的 INTERESTS 一致
INTERESTS = [("subsidy", "政府補助、創業補助"), ("contest", "比賽與黑客松"), ("cloud", "新創與雲端額度方案"),
             ("training", "培訓與就業計畫"), ("other", "其他類型")]

WAITLIST_JS = r"""(function () {
  'use strict';
  var form = document.getElementById('wl-form');
  if (!form) return;
  var key = form.getAttribute('data-sitekey') || '';
  var api = form.getAttribute('data-endpoint') || '';
  var fs = document.getElementById('wl-fs');
  var st = document.getElementById('wl-status');
  var box = document.getElementById('wl-ts');
  var btn = form.querySelector('button[type=submit]');
  var token = '';
  var widget = null;
  var busy = false;
  function say(msg, kind) { st.textContent = msg; st.setAttribute('data-kind', kind || ''); }
  function loadTurnstile(done) {
    if (window.turnstile) { done(); return; }
    var s = document.createElement('script');
    s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
    s.async = true;
    s.onload = done;
    s.onerror = function () { say('驗證元件載入失敗，請稍後再試。', 'err'); };
    document.head.appendChild(s);
  }
  function enable() {
    widget = window.turnstile.render(box, {
      sitekey: key,
      action: 'waitlist',
      callback: function (t) { token = t; },
      'expired-callback': function () { token = ''; },
      'error-callback': function () { token = ''; }
    });
    fs.disabled = false;
    form.setAttribute('data-state', 'open');
    say('', '');
  }
  fetch(api, { method: 'GET', headers: { Accept: 'application/json' }, cache: 'no-store' })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (d) {
      if (!d || d.waitlist !== 'open' || d.ready !== true) return;
      loadTurnstile(enable);
    })
    .catch(function () { /* 沒有後端：維持「即將開放」 */ });
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    if (busy || form.getAttribute('data-state') !== 'open') return;
    var email = (form.elements.email.value || '').trim();
    if (!email) { say('請填 email。', 'err'); return; }
    if (!token) { say('請先完成人機驗證。', 'err'); return; }
    var interest = [];
    Array.prototype.forEach.call(form.querySelectorAll('input[name=interest]:checked'), function (c) { interest.push(c.value); });
    busy = true;
    btn.disabled = true;
    say('送出中…', '');
    fetch(api, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ email: email, interest: interest, turnstile: token, website: form.elements.website.value || '', source: 'guides' })
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) { return { status: r.status, body: d }; });
    }).then(function (x) {
      if (x.status === 200 && x.body && x.body.ok === true) {
        form.reset();
        say('登記好了。付費版上線時會寄一封通知給你。', 'ok');
      } else {
        say((x.body && x.body.error) || '登記沒有成功，請稍後再試。', 'err');
      }
    }).catch(function () {
      say('連不上登記服務，請稍後再試。', 'err');
    }).then(function () {
      busy = false;
      btn.disabled = false;
      token = '';
      try { window.turnstile.reset(widget); } catch (err) { /* 忽略 */ }
    });
  });
})();
"""


ENDED_H1 = "此機會已結束"


def _warn(msg):
    print(f"  ⚠ guides_site：{msg}")


def load_published(guides_dir=GUIDES_DIR):
    """回傳 status=="published" 且內容完整的懶人包（list of dict，已排序：核對日新到舊、再依標題）。
    其他狀態（awaiting_check、failed）一律不上架；published 但內容壞掉的跳過並警告。"""
    out = []
    for p in sorted(Path(guides_dir).glob("*.json")):
        if p.name in ("queue.json", "usage.json"):
            continue
        try:
            d = json.loads(p.read_text())
        except json.JSONDecodeError:
            continue
        if not isinstance(d, dict) or d.get("status") != "published":
            continue
        g, chk = d.get("guide"), d.get("check") or {}
        if not (SLUG_RX.fullmatch(str(d.get("slug", ""))) and d["slug"] == p.stem and isinstance(g, dict)
                and isinstance(g.get("title_zh"), str) and g["title_zh"].strip() and chk.get("verdict") == "pass"):
            _warn(f"{p.name} 標 published 但內容不完整，不上架")
            continue
        out.append(d)
    out.sort(key=lambda d: (str((d.get("check") or {}).get("checked_at") or ""), d["guide"]["title_zh"]), reverse=True)
    return out


def _txt(v):
    return str(v).strip() if isinstance(v, (str, int, float)) else ""


def _list(v):
    return [_txt(x) for x in v if _txt(x)] if isinstance(v, list) else []


def _para(v):
    t = _txt(v) or NOT_STATED
    return f'<span class="gd-ns">{e(t)}</span>' if NOT_STATED in t and len(t) <= 12 else e(t)


def _sec_list(title, items, ordered=False):
    if not items:
        return ""
    if len(items) == 1 and NOT_STATED in items[0] and len(items[0]) <= 12:
        return f'<section class="gd-sec"><h2>{e(title)}</h2><p class="gd-ns">{e(items[0])}</p></section>'
    tag = "ol" if ordered else "ul"
    return f'<section class="gd-sec"><h2>{e(title)}</h2><{tag} class="gd-{"steps" if ordered else "bul"}">' + "".join(f"<li>{e(x)}</li>" for x in items) + f"</{tag}></section>"


def render_guide_page(d, site_url, site_name, item=None, item_page=False):
    """一份懶人包的頁面。d 是 guides/<slug>.json；item：對應的公開項目（只用 category、provider）；item_page：i/<slug>.html 存在。"""
    g, chk, slug = d["guide"], d.get("check") or {}, d["slug"]
    title, one = _txt(g.get("title_zh")), _txt(g.get("one_liner"))
    checked = _txt(chk.get("checked_at"))[:10]
    official = safe_url(chk.get("official_url"))
    cat_label, cat_c = site_pages.CATS.get((item or {}).get("category"), ("", "bone"))
    provider = _txt((item or {}).get("provider"))
    claims = [c for c in (g.get("claims") or []) if isinstance(c, dict) and _txt(c.get("text"))]
    n_ok = sum(1 for c in claims if c.get("verdict") == "supported")
    kick = '<span class="tile c-mint">懶人包</span>' + (f"<span>{e(provider)}</span>" if provider else "")
    rows = [("誰能申請", _para(g.get("who")), True), ("能拿到什麼", _para(g.get("value")), True),
            ("截止日", _para(g.get("deadline")), False), ("核對日期", f'<span class="mono">{e(checked)}</span>' if checked else "", False)]
    facts = site_pages._facts(rows)
    claims_html = ""
    if claims:
        lis = "".join(f'<li><span class="gd-v gd-v-{e(c.get("verdict") if c.get("verdict") in VERDICT_LABEL else "none")}">'
                      f'{e(VERDICT_LABEL.get(c.get("verdict"), "未核對"))}</span><span>{e(_txt(c["text"]))}</span></li>' for c in claims)
        claims_html = (f'<details class="gd-claims"><summary>查看核對結果：{len(claims)} 條事實，{n_ok} 條與官方頁相符</summary>'
                       f'<p class="gd-hint">下面是這份懶人包裡每一條具體事實，以及另一個 AI 對照官方頁後的判定。</p><ul>{lis}</ul></details>')
    acts = ((f'<a class="btn primary" href="{e(official)}" target="_blank" rel="noopener noreferrer">前往官方公告{site_pages.SVG_IC["go"]}</a>' if official else "")
            + (f'<a class="btn" href="../i/{e(slug)}">看這筆的資料頁</a>' if item_page else "")
            + '<a class="btn" href="./">回到懶人包列表</a>')
    body = f"""<main class="pg gd">
<p class="crumb"><a href="./">← 懶人包列表</a></p>
<article>
<p class="kick">{kick}</p>
<h1>{e(title)}</h1>
{f'<p class="lede">{e(one)}</p>' if one else ""}
<dl class="facts">{facts}</dl>
{_sec_list("申請步驟", _list(g.get("steps")), ordered=True)}
{_sec_list("要準備什麼", _list(g.get("documents")))}
{_sec_list("常見卡關", _list(g.get("pitfalls")))}
<div class="acts">{acts}</div>
<p class="disc"><strong>{AI_NOTE}。</strong>{f"核對日期 {e(checked)}：" if checked else ""}{CHECK_NOTE}，核對仍可能有疏漏；申請前請再看一次官方公告。</p>
{claims_html}
</article>
</main>
<footer class="foot"><div class="wrap"><p>{e(site_name)}：每天整理可以免費拿的 AI 額度、比賽與補助。<a href="../">回到首頁</a><a href="./">懶人包列表</a></p></div></footer>"""
    desc = one or title
    return site_pages._page(site_url, site_name, f"{title}｜{site_name}", desc, body, canonical=f"{site_url}guides/{slug}", extra_css=("../guides.css",))


def render_ended_page(site_url, site_name):
    """項目已不在公開清單（下架、過期、連結失效）的懶人包：不放標題與內容、不放官方連結；noindex；回列表或首頁。"""
    body = f"""<main class="pg gd">
<article>
<h1>{ENDED_H1}</h1>
<p class="lede">這個機會已經下架、過期或連結失效，所以這份懶人包不再提供。</p>
<div class="acts"><a class="btn primary" href="./">看目前有效的懶人包</a><a class="btn" href="../">回到首頁</a></div>
<p class="disc">本站每天更新，目前有效的機會請回首頁或懶人包列表查看。</p>
</article>
</main>"""
    return site_pages._page(site_url, site_name, f"{ENDED_H1}｜{site_name}", "這個機會已結束，這份懶人包不再提供。", body, noindex=True, og_type="website", extra_css=("../guides.css",))


def _form(turnstile_key, contact=""):
    boxes = "".join(f'<label class="gd-chk"><input type="checkbox" name="interest" value="{e(v)}"><span>{e(t)}</span></label>' for v, t in INTERESTS)
    script = '<script src="waitlist.js" defer></script>' if turnstile_key else ""
    return f"""<section class="wl" id="waitlist" aria-labelledby="wl-h">
<h2 id="wl-h">付費版候補登記</h2>
<p class="wl-lede">目前的懶人包都免費看。更完整的付費版（更多篇、申請文件範本、截止前提醒）還在準備，想先排隊的話留個 email，並勾選你最想看哪一類。</p>
<form id="wl-form" class="wl-form" novalidate data-endpoint="../api/waitlist" data-sitekey="{e(turnstile_key)}" data-state="soon">
<p class="wl-status" id="wl-status" role="status" data-kind="soon">候補登記即將開放</p>
<fieldset id="wl-fs" disabled>
<legend>想要哪一類懶人包（可複選）</legend>
<div class="wl-opts">{boxes}</div>
<label class="wl-mail">Email<input type="email" name="email" autocomplete="email" inputmode="email" maxlength="254" required placeholder="you@example.com"></label>
<div class="wl-hp" aria-hidden="true"><label>不要填這一格<input type="text" name="website" tabindex="-1" autocomplete="off"></label></div>
<div id="wl-ts" class="wl-ts"></div>
<button class="btn primary" type="submit">送出候補登記</button>
</fieldset>
</form>
<p class="wl-fine">之後付費版上線會通知你，不會寄其他東西，可隨時要求刪除{f'（寄信到 <a href="mailto:{e(contact)}">{e(contact)}</a>）' if contact else ''}。email 只用來通知付費版上線。</p>
<noscript><p class="wl-fine">候補登記需要啟用 JavaScript。</p></noscript>
</section>
{script}"""


def render_index_page(guides, site_url, site_name, items_by_slug=None, turnstile_key="", contact=""):
    items_by_slug = items_by_slug or {}
    cards = []
    for d in guides:
        g, chk = d["guide"], d.get("check") or {}
        it = items_by_slug.get(d["slug"]) or {}
        cat_label, cat_c = site_pages.CATS.get(it.get("category"), ("", "bone"))
        dl = _txt(g.get("deadline")) or NOT_STATED
        meta = [f'<span><b>截止</b>{e(dl)}</span>'] + ([f'<span><b>核對日期</b><span class="mono">{e(_txt(chk.get("checked_at"))[:10])}</span></span>'] if chk.get("checked_at") else [])
        tile = f'<span class="tile sm c-{cat_c}">{e(cat_label)}</span>' if cat_label else ""
        cards.append(f'<li class="gd-card"><div class="gd-top">{tile}<span class="gd-prov">{e(_txt(it.get("provider")))}</span></div>'
                     f'<h2><a href="{e(d["slug"])}">{e(_txt(g["title_zh"]))}</a></h2>'
                     f'<p class="gd-one">{e(_txt(g.get("one_liner")))}</p><p class="gd-meta">{"".join(meta)}</p></li>')
    lst = (f'<ul class="gd-list">{"".join(cards)}</ul>' if cards
           else '<p class="gd-empty">目前還沒有通過核對的懶人包。通過核對的才會放上來。</p>')
    body = f"""<main class="pg gd">
<p class="crumb"><a href="../">← 回到首頁</a></p>
<h1>申請懶人包</h1>
<p class="lede">把一個機會的申請流程整理成一頁：誰能申請、能拿到什麼、怎麼申請、要準備什麼、常見卡關。</p>
<p class="disc"><strong>{AI_NOTE}。</strong>每一份都先對照官方頁寫成，再{CHECK_NOTE}，沒通過核對的不會上架。</p>
{lst}
{_form(turnstile_key, contact)}
</main>
<footer class="foot"><div class="wrap"><p>{e(site_name)}：每天整理可以免費拿的 AI 額度、比賽與補助。<a href="../">回到首頁</a></p></div></footer>"""
    return site_pages._page(site_url, site_name, f"申請懶人包｜{site_name}", "把一個免費機會的申請流程整理成一頁：誰能申請、能拿到什麼、步驟、要準備什麼、常見卡關。",
                            body, canonical=f"{site_url}guides/", og_type="website", extra_css=("../guides.css",))


def build(out, site_url, site_name, public_items=(), add_beacon=None, guides_dir=GUIDES_DIR, turnstile_key="", contact_email=""):
    """寫 <out>/guides/ 並把上架的頁補進 <out>/sitemap.xml（要在 sitemap 寫完之後呼叫）。回傳 {"slugs": [...], "ended": [...], "urls": [...]}。
    public_items：公開項目（只用 slug、category、provider）。懶人包要對應到其中一筆才上架（有分類標籤與資料頁連結）；
    對應不到的（項目下架、過期、連結失效）＝已結束：只輸出 noindex 的「此機會已結束」頁，不進列表與 sitemap。
    turnstile_key：非空才輸出送出用的 JS；空的時候表單固定顯示「候補登記即將開放」。
    contact_email：要求刪除的聯絡信箱（公開顯示）。沒有它就不開放表單（承諾「可隨時要求刪除」卻沒有管道），turnstile_key 視同空的。"""
    if turnstile_key and not KEY_RX.fullmatch(turnstile_key):
        raise ValueError("web/site.json 的 turnstileSiteKey 只允許英數字、底線與連字號")
    if contact_email and not CONTACT_RX.fullmatch(contact_email):
        raise ValueError("web/site.json 的 contactEmail 格式不對")
    if not contact_email:
        turnstile_key = ""
    wrap = add_beacon or (lambda h: h)
    out = Path(out)
    gdir = out / "guides"
    gdir.mkdir(parents=True, exist_ok=True)
    items_by_slug = {it["slug"]: it for it in public_items}
    published = load_published(guides_dir)
    guides = [d for d in published if d["slug"] in items_by_slug]
    ended = [d for d in published if d["slug"] not in items_by_slug]
    for d in ended:
        (gdir / f"{d['slug']}.html").write_text(wrap(render_ended_page(site_url, site_name)))
    for d in guides:
        it = items_by_slug.get(d["slug"])
        (gdir / f"{d['slug']}.html").write_text(wrap(render_guide_page(d, site_url, site_name, it, item_page=(out / "i" / f"{d['slug']}.html").exists() and it is not None)))
    (gdir / "index.html").write_text(wrap(render_index_page(guides, site_url, site_name, items_by_slug, turnstile_key, contact_email)))
    if turnstile_key:
        (gdir / "waitlist.js").write_text(WAITLIST_JS)
    urls = [(f"{site_url}guides/", max((str((d.get("check") or {}).get("checked_at") or "")[:10] for d in guides), default=""))]
    urls += [(f"{site_url}guides/{d['slug']}", str((d.get("check") or {}).get("checked_at") or "")[:10]) for d in guides]
    sm = out / "sitemap.xml"
    if sm.exists():
        t = sm.read_text()
        assert t.count("</urlset>") == 1, "sitemap.xml 格式變了，guides_site 要跟著改"
        sm.write_text(t.replace("</urlset>", "\n".join(site_pages.sitemap_url(u, lm) for u, lm in urls) + "\n</urlset>"))
    return {"slugs": [d["slug"] for d in guides], "ended": [d["slug"] for d in ended], "urls": [u for u, _ in urls]}
