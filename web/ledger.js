"use strict";
/* AI 情報儀表板：帳本首頁。獨立於 app.js／views.js（那兩個只給 tool.html 用）。
   資料：本機 /api/data、/api/signals；唯讀版（<html data-static="1">）讀 data/lite.json（404 退回 data/data.json）、data/signals.json。
   只用 lite.json 保證有的欄位：id slug category title provider value url link claim_deadline validity starts_at ends_at region mode
   location requires_card signup tags prize_usd student_only first_seen_at last_seen_at gone_at status ai score featured_score sources[name,url,verified_at,fetched_at]。 */
(() => {
  const STATIC = document.documentElement.dataset.static === "1";
  const API = STATIC ? { data: "data/lite.json", full: "data/data.json", signals: "data/signals.json" } : { data: "/api/data", signals: "/api/signals" };
  const $ = (id) => document.getElementById(id);
  const root = document.documentElement;

  /* ---------- 小工具（esc／safeUrl／日期沿用 app.js 的規則） ---------- */
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");
  const daysBetween = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 86400000);
  const plusDays = (d, n) => { const t = new Date(d + "T00:00:00Z"); t.setUTCDate(t.getUTCDate() + n); return t.toISOString().slice(0, 10); };
  const md = (d) => (d || "").slice(5, 10).replace("-", "/");
  const tpe = (iso) => {
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(new Date(iso)).map((x) => [x.type, x.value]));
    return { ymd: `${p.year}-${p.month}-${p.day}`, md: `${p.month}/${p.day}`, hm: `${p.hour}:${p.minute}` };
  };
  /* 簡→繁：web/s2t.js（scripts/gen_s2t_js.py 從 s2t_table.py 產生）提供 window.S2T = { c: 單字, p: 詞 }；沒載入就原樣比對 */
  const S2T = window.S2T || { c: {}, p: {} };
  const PH_KEYS = Object.keys(S2T.p || {}).sort((a, b) => b.length - a.length);
  const PH_RX = PH_KEYS.length ? new RegExp(PH_KEYS.map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "g") : null;
  const toTrad = (s) => { s = String(s ?? ""); if (PH_RX) s = s.replace(PH_RX, (m) => S2T.p[m]); let o = ""; for (const ch of s) o += S2T.c[ch] || ch; return o; };
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* 無痕模式等 */ } },
  };
  async function getJSON(url, opt) {
    const r = await fetch(url, opt);
    if (!r.ok) throw new Error(`${url} ${r.status}`);
    return r.json();
  }

  /* ---------- 常數 ---------- */
  const CATS = [
    { key: "credit", label: "額度", full: "額度", c: "mint" },
    { key: "startup", label: "新創方案", full: "新創方案", c: "yellow" },
    { key: "hackathon", label: "比賽", full: "比賽", c: "pink" },
    { key: "grant", label: "補助就業", full: "補助與就業", c: "bone" },
    { key: "deal", label: "折扣", full: "折扣", c: "coral" },
    { key: "checkin", label: "簽到積分", full: "簽到積分", c: "sky" },
  ];
  const CAT = Object.fromEntries(CATS.map((c) => [c.key, c]));
  const REGION_LABEL = { global: "全球／線上", taiwan: "台灣", india: "印度", china: "中國", us: "美國", canada: "加拿大", uk: "英國", europe: "歐洲", asia: "亞洲", multi: "多國（限部分國家）", other: "其他地區", unknown: "未標示" };
  const REGION_GROUP = { europe: ["europe", "uk"], asia: ["asia", "india"], na: ["us", "canada"], global: ["global"], other: ["other", "multi", "unknown"], china: ["china"], taiwan: ["taiwan"] };
  const SIG_KIND = { free_added: "免費上架", free_removed: "免費下架", price_drop: "降價", model_new: "新模型", expiring: "即將下架", official: "官方", trending: "熱門", community: "社群", page_change: "方案頁" };
  const REGION_SHORT = { global: "全球", multi: "多國", other: "其他", unknown: "未標示" };
  const AI_NOTE = "AI 判讀，以官方為準";
  const TW_LABEL = { yes: "可以", no: "不可", unk: "未確認" };
  const PAGE_NEW = 20, PAGE_MORE = 50;
  const BULK_DAY_MIN = 150;      // 同一天首次出現超過這個數＝整批匯入，那天的項目不算「新增」（同 featured.py）
  const DEFAULT_SITE = { siteName: "AI 情報儀表板", siteUrl: "https://naive000.github.io/ai-free-map/", reportForm: { url: "", entries: { id: "", title: "", link: "" } } };
  const REPORT_URL = "https://github.com/naive000/ai-free-map/issues/new";   // 沒設表單時沿用 app.js 的 GitHub issue 預填

  const IC = {
    yes: `<svg class="ic ic-yes" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7"/><path class="ck" d="M4.6 8.3l2.2 2.2 4.6-4.8"/></svg>`,
    no: `<svg class="ic ic-no" viewBox="0 0 16 16" aria-hidden="true"><rect x="1.8" y="1.8" width="12.4" height="12.4"/><path d="M5.2 5.2l5.6 5.6M10.8 5.2l-5.6 5.6"/></svg>`,
    unk: `<svg class="ic ic-unk" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7"/><circle class="dot" cx="8" cy="8" r="1.1"/></svg>`,
    clock: `<svg class="ic ic-clock" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6.3"/><path d="M8 4.6V8l2.4 1.5"/></svg>`,
    chev: `<svg class="ic ic-chev" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6l4 4 4-4"/></svg>`,
    go: `<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.5h6.5V10M12.3 3.7L4 12"/></svg>`,
    link: `<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M6.8 9.2l2.4-2.4M7.6 4.6l1-1a2.6 2.6 0 0 1 3.7 3.7l-1 1M8.4 11.4l-1 1a2.6 2.6 0 0 1-3.7-3.7l1-1"/></svg>`,
    share: `<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2.5v8M5 5.3l3-2.8 3 2.8M3.5 8.5v4.5h9V8.5"/></svg>`,
    flag: `<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 14V2.8M3.5 3h8l-1.6 3 1.6 3h-8"/></svg>`,
  };

  /* ---------- 狀態 ---------- */
  let META = {}, ITEMS = [], BYID = new Map(), TODAY = "", SITE = DEFAULT_SITE, SIG = { items: [] };
  let FEAT = [];                    // 精選（依 meta.featured 順序，只留有效的），帶 _rank
  let BULK = new Set();
  const S = { type: "", rg: "", due: "", amt: "", tw: "", sort: "pick", q: "", shownNew: PAGE_NEW, shownMore: PAGE_MORE };
  const open = new Set();           // 展開中的 item id
  let lastOpened = "";
  const FILTER_KEYS = ["type", "rg", "due", "amt", "tw", "sort", "q"];
  const sel = { rg: $("f-rg"), due: $("f-due"), amt: $("f-amt"), tw: $("f-tw"), sort: $("f-sort") };
  const q = $("q");

  /* ---------- 單筆判讀（規則同 app.js：twOf／needsCard／titleOf／summaryOf） ---------- */
  const twOf = (it) => (it.ai?.tw === "yes" ? "yes" : it.ai?.tw === "no" ? "no" : "unk");
  const titleOf = (it) => it.ai?.title_zh || it.title || "";
  const sumOf = (it) => it.ai?.summary_zh || it.ai?.summary || "";
  const cardOf = (it) => (it.requires_card === true ? "yes" : it.requires_card === false ? "no" : it.ai?.needs_card === true ? "yes" : it.ai?.needs_card === false ? "no" : "unk");
  const companyOf = (it) => (it.ai?.needs_company === true ? "yes" : it.ai?.needs_company === false ? "no" : "unk");
  function amtOf(it) {            // 金額（美元）：prize_usd 優先，沒有就從 value 文字抓 $ 數字
    if (it.prize_usd > 0) return it.prize_usd;
    let best = 0;
    for (const m of String(it.value || "").matchAll(/(?:US)?\$\s?(\d[\d,]*(?:\.\d+)?)\s*([kKmM])?/g)) {
      const n = parseFloat(m[1].replace(/,/g, "")) * ({ k: 1e3, m: 1e6 }[(m[2] || "").toLowerCase()] || 1);
      if (n > best) best = n;
    }
    return best;
  }
  function verifiedOf(it) {       // 最後確認：來源的 verified_at、fetched_at，都沒有才用 last_seen_at
    const v = (it.sources || []).map((s) => (s.verified_at || "").slice(0, 10)).filter(Boolean).sort().pop();
    if (v) return v;
    const f = (it.sources || []).map((s) => (s.fetched_at || "").slice(0, 10)).filter(Boolean).sort().pop();
    return f || (it.last_seen_at || "").slice(0, 10);
  }
  const srcName = (s) => (META._attr?.[s.name]?.name) || s.name;

  function prepare() {
    const nowTpe = tpe(new Date().toISOString()).ymd;   // 看的人當天的台灣日期：部署停擺時，已過期的不再顯示
    TODAY = META.today && META.today > nowTpe ? META.today : nowTpe;
    META._attr = Object.fromEntries((META.attribution || []).map((a) => [a.source, a]));
    const perDay = {};
    for (const it of ITEMS) perDay[it.first_seen_at] = (perDay[it.first_seen_at] || 0) + 1;
    BULK = new Set(Object.keys(perDay).filter((d) => perDay[d] >= BULK_DAY_MIN));
    for (const it of ITEMS) {
      const dl = it.claim_deadline ? it.claim_deadline.slice(0, 10) : null;
      it._days = dl ? daysBetween(TODAY, dl) : null;
      it._live = it.status === "active" && it.link?.dead !== true && (it._days === null || it._days >= 0);
      it._tw = twOf(it);
      it._amt = amtOf(it);
      it._fs = it.featured_score ?? -1;
      const rgs = (it.region || []).map((r) => `${REGION_LABEL[r] || ""} ${REGION_SHORT[r] || ""}`).join(" ");
      it._hay = toTrad([it.ai?.title_zh, it.title, it.provider, sumOf(it), it.value, (it.tags || []).join(" "), CAT[it.category]?.full, CAT[it.category]?.label, rgs].join(" ")).toLowerCase();
      it._new = !!it.first_seen_at && it.first_seen_at >= plusDays(TODAY, -7) && it.first_seen_at <= TODAY && !BULK.has(it.first_seen_at);
    }
    BYID = new Map(ITEMS.map((it, i) => { it._i = i; return [it.id, it]; }));
    FEAT = (META.featured || []).map((id) => BYID.get(id)).filter((it) => it && it._live);
    FEAT.forEach((it, i) => { it._rank = i + 1; });
    const fs = new Set(FEAT);
    for (const it of ITEMS) it._feat = fs.has(it);
  }

  /* ---------- 篩選與排序 ---------- */
  const twOK = (it) => (S.tw === "" ? it._tw !== "no" : S.tw === "all" ? true : it._tw === S.tw);
  const baseOK = (it) => it._live && twOK(it);
  function regionHit(it, key) {
    const set = REGION_GROUP[key] || [key], rg = it.region || [];
    return rg.length ? rg.some((r) => set.includes(r)) : key === "other";
  }
  function matchOthers(it) {
    if (S.type && it.category !== S.type) return false;
    if (S.rg && !regionHit(it, S.rg)) return false;
    const d = it._days;
    if (S.due === "7" && !(d !== null && d <= 7)) return false;
    if (S.due === "30" && !(d !== null && d <= 30)) return false;
    if (S.due === "none" && d !== null) return false;
    const a = it._amt;
    if (S.amt === "any" && !(a > 0)) return false;
    if (S.amt === "1k" && !(a >= 1e3)) return false;
    if (S.amt === "10k" && !(a >= 1e4)) return false;
    if (S.amt === "100k" && !(a >= 1e5)) return false;
    for (const t of terms()) if (!it._hay.includes(t)) return false;
    return true;
  }
  let termsQ = null, termsV = [];
  const terms = () => { if (S.q !== termsQ) { termsQ = S.q; termsV = toTrad(S.q.trim()).toLowerCase().split(/\s+/).filter(Boolean); } return termsV; };
  function cmp(section) {
    const dd = (it) => (it._days === null ? 9999 : it._days);
    const tie = section === "featured" ? (a, b) => a._rank - b._rank
      : section === "new" ? (a, b) => b.first_seen_at.localeCompare(a.first_seen_at) || b._fs - a._fs
        : (a, b) => b._fs - a._fs || dd(a) - dd(b) || titleOf(a).localeCompare(titleOf(b));
    return (a, b) => {
      if (S.sort === "due" && dd(a) !== dd(b)) return dd(a) - dd(b);
      if (S.sort === "amt" && a._amt !== b._amt) return b._amt - a._amt;
      if (S.sort === "new" && a.first_seen_at !== b.first_seen_at) return b.first_seen_at.localeCompare(a.first_seen_at);
      return tie(a, b);
    };
  }
  function compute() {
    const pool = ITEMS.filter((it) => baseOK(it) && matchOthers(it));
    return {
      featured: pool.filter((it) => it._feat).sort(cmp("featured")),
      fresh: pool.filter((it) => !it._feat && it._new).sort(cmp("new")),
      more: pool.filter((it) => !it._feat && !it._new).sort(cmp("more")),
    };
  }
  const activeCount = () => ["type", "rg", "due", "amt", "tw", "q"].filter((k) => (k === "q" ? S.q.trim() : S[k])).length;

  /* ---------- 列 HTML ---------- */
  function twBadge(it, ai = true) {
    const k = it._tw;
    return `<span class="tw ${k}">${IC[k]}<span class="twl">${TW_LABEL[k]}</span>${ai && it.ai ? `<abbr class="ai" title="${AI_NOTE}">AI</abbr>` : ""}</span>`;
  }
  function dueHTML(it) {
    const d = it._days;
    if (d === null) return `<span class="due none">${it.category === "hackathon" ? "未標示" : "長期"}</span>`;
    if (d <= 7) return `<span class="due urgent">${IC.clock}${d === 0 ? "今天截止" : `剩 <b>${d}</b> 天`}</span>`;
    return `<span class="due">${esc(md(it.claim_deadline))}</span>`;
  }
  const valText = (it) => it.value || (it.category === "hackathon" ? "獎金未公布" : "詳見官方頁面");
  function reqHTML(it) {
    const c = companyOf(it), k = cardOf(it);
    return `<span class="req"><span class="rq ${c}" title="公司：${{ yes: "需要", no: "免", unk: "未載明" }[c]}">${{ yes: "要公司", no: "免公司", unk: "公司?" }[c]}</span><span class="rq ${k}" title="信用卡：${{ yes: "需要", no: "免", unk: "未載明" }[k]}">${{ yes: "要卡", no: "免卡", unk: "卡?" }[k]}</span></span>`;
  }
  function rowHTML(it, o = {}) {
    const cat = CAT[it.category] || { label: it.category, c: "bone" };
    const t = titleOf(it), isOpen = open.has(it.id);
    const rg = (it.region || []).map((r) => REGION_SHORT[r] || REGION_LABEL[r] || r)[0] || "—";
    return `<li class="row c-${cat.c}${o.lead ? " lead" : ""}${isOpen ? " open" : ""}" data-id="${esc(it.id)}" data-cat="${esc(it.category)}">
<div class="line"><span class="stamp">${o.rank ? String(o.rank).padStart(2, "0") : ""}</span><span class="tile">${esc(cat.label)}</span>
<h3 class="ttl"><a href="#${esc(encodeURIComponent(it.id))}">${esc(t)}</a>${sumOf(it) ? `<span class="sum">${esc(sumOf(it))}</span>` : ""}</h3>
<span class="meta">${twBadge(it)}<span class="val" title="${esc(valText(it))}">${esc(valText(it))}</span><span class="rg">${esc(rg)}</span>${dueHTML(it)}${reqHTML(it)}</span>
<button class="xp" type="button" aria-expanded="${isOpen}" aria-controls="d-${it._i}" aria-label="${isOpen ? "收合" : "展開"}「${esc(t)}」完整欄位">${IC.chev}</button></div>${isOpen ? detailHTML(it) : ""}</li>`;
  }

  /* ---------- 分享網址與回報 ---------- */
  function shareUrl(it) {
    return it.slug ? `${SITE.siteUrl}i/${it.slug}.html` : `${SITE.siteUrl}#${encodeURIComponent(it.id)}`;
  }
  function reportUrl(it) {
    const f = SITE.reportForm || {}, e = f.entries || {};
    if (f.url) {
      const p = [["usp", "pp_url"], [e.id, it.id], [e.title, titleOf(it)], [e.link, shareUrl(it)]]
        .filter(([k]) => k).map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`);
      return f.url + (f.url.includes("?") ? "&" : "?") + p.join("&");
    }
    const body = `項目 id：${it.id}\n官方連結：${it.url || ""}\n\n請描述哪裡有誤：\n`;
    return `${REPORT_URL}?title=${encodeURIComponent("[回報] " + titleOf(it))}&body=${encodeURIComponent(body)}`;
  }

  /* ---------- 展開內容 ---------- */
  function detailHTML(it) {
    const k = it._tw, ai = !!it.ai;
    const why = ai ? (it.ai.tw_reason ? esc(it.ai.tw_reason) : "AI 沒有附判讀理由") : "尚無 AI 判讀，資格請看官方頁面";
    const d = it._days;
    const dl = d === null ? "長期有效（無截止日）" : `${it.claim_deadline.slice(0, 10)}（${d === 0 ? "今天截止" : `剩 ${d} 天`}）`;
    const yn = (v, y, n) => (v === "yes" ? y : v === "no" ? n : "官方未載明");
    const facts = [];
    const add = (label, html, wide) => { if (html) facts.push(`<div${wide ? ' class="wide"' : ""}><dt>${label}</dt><dd>${html}</dd></div>`); };
    facts.push(`<div class="wide"><dt>台灣人拿得到嗎${ai ? ` <abbr class="ai" title="${AI_NOTE}">AI 判讀</abbr>` : ""}</dt><dd><b class="tw ${k}">${IC[k]}${TW_LABEL[k]}</b>　${why}${ai ? `<span class="aiNote">（${AI_NOTE}）</span>` : ""}</dd></div>`);
    add("價值", esc(valText(it)));
    add("截止", esc(dl));
    add("地區", esc((it.region || []).map((r) => REGION_LABEL[r] || r).join("、") || "未標示"));
    add("要公司", `${yn(companyOf(it), "需要公司", "不用，個人即可")}`);
    add("要信用卡", yn(cardOf(it), "需要", "不用"));
    if (it.student_only) add("資格", "只限學生");
    if (it.validity) add("額度有效期", esc(it.validity));
    if (it.starts_at) add("活動期間", esc(`${it.starts_at.slice(0, 10)} → ${(it.ends_at || "").slice(0, 10)}`));
    if (it.mode || it.location) add("形式／地點", esc([{ online: "線上", offline: "線下", hybrid: "混合" }[it.mode], it.location].filter(Boolean).join("　")));
    if (it.signup != null) add("註冊", it.signup ? "需要帳號" : "免註冊");
    if (it.ai?.title_zh && it.ai.title_zh.trim() !== (it.title || "").trim()) add("原文標題", esc(it.title), true);
    add("提供者", esc(it.provider));
    add("最後確認", `<span class="mono">${esc(verifiedOf(it))}</span>`);
    const names = [...new Set((it.sources || []).map(srcName))];
    add("來源", `${esc(names.join("、") || "—")}，首次收錄 <span class="mono">${esc((it.first_seen_at || "").slice(0, 10))}</span>`, true);
    return `<div class="detail" id="d-${it._i}">
${sumOf(it) ? `<p class="lede">${esc(sumOf(it))}</p>` : ""}
<dl class="facts">${facts.join("")}</dl>
<div class="acts"><a class="btn primary" href="${esc(safeUrl(it.url))}" target="_blank" rel="noopener noreferrer">前往官方${IC.go}</a>
<button class="btn" type="button" data-copy>${IC.link}<span>複製連結</span></button>
<button class="btn" type="button" data-share>${IC.share}分享</button>
<a class="btn ghost" data-report href="${esc(reportUrl(it))}" target="_blank" rel="noopener noreferrer">${IC.flag}回報有誤</a></div></div>`;
  }

  /* ---------- 區塊與側欄 ---------- */
  function groupHTML(title, note, n, rows, extra) {
    return `<h2><span class="gt">${title}</span><span class="gn" data-count>${n}</span><span class="gnote">${note}</span></h2>${rows}${extra || ""}`;
  }
  const rowsOf = (list, fn) => `<ol class="rows">${list.map(fn).join("")}</ol>`;
  function moreBtn(key, shown, total) {
    return total > shown ? `<div class="more-wrap"><button type="button" class="btn" data-more="${key}">再載入 ${Math.min(total - shown, key === "new" ? PAGE_NEW : PAGE_MORE)} 筆（還有 ${total - shown} 筆）</button></div>` : "";
  }
  function renderLedger() {
    const L = compute(), filt = activeCount() > 0;
    const total = L.featured.length + L.fresh.length + L.more.length;
    const feat = $("featured"), fresh = $("new"), more = $("more");
    const pick = S.sort === "pick";
    feat.hidden = filt && !L.featured.length;
    feat.innerHTML = L.featured.length
      ? groupHTML("今日精選", "依台灣可否、截止遠近與價值自動挑選", L.featured.length, rowsOf(L.featured, (it, i) => rowHTML(it, { rank: it._rank, lead: pick && i === 0 })))
      : `<h2 id="h-featured"><span class="gt">今日精選</span><span class="gn" data-count>0</span></h2><p class="empty">目前沒有精選。</p>`;
    feat.firstElementChild.id = "h-featured";
    fresh.hidden = filt && !L.fresh.length;
    fresh.innerHTML = groupHTML("本週新增", "最近 7 天首次出現（不含精選）", L.fresh.length,
      L.fresh.length ? rowsOf(L.fresh.slice(0, S.shownNew), (it) => rowHTML(it)) : `<p class="empty">這一週沒有新增項目。</p>`, moreBtn("new", S.shownNew, L.fresh.length));
    fresh.firstElementChild.id = "h-new";
    more.hidden = filt && !L.more.length;
    more.innerHTML = groupHTML("其他有效項目", "依精選分數排序", L.more.length,
      L.more.length ? rowsOf(L.more.slice(0, S.shownMore), (it) => rowHTML(it)) : `<p class="empty">沒有其他項目。</p>`, moreBtn("more", S.shownMore, L.more.length));
    more.firstElementChild.id = "h-more";
    $("empty-all").hidden = total > 0;
    return { L, total };
  }
  function baseList() { return ITEMS.filter(baseOK); }
  function renderRail(base) {
    const dueList = base.filter((it) => it._days !== null && it._days <= 14).sort((a, b) => a._days - b._days || b._fs - a._fs);
    const shown = dueList.slice(0, 10), groups = [];
    for (const it of shown) {
      const g = groups[groups.length - 1];
      if (g && g.d === it._days) g.items.push(it); else groups.push({ d: it._days, date: it.claim_deadline, items: [it] });
    }
    const rel = (d) => (d === 0 ? "今天" : d === 1 ? "明天" : `剩 ${d} 天`);
    $("due").innerHTML = `<h2 id="h-due">即將截止<small>14 天內 · ${dueList.length} 筆</small></h2>${groups.length ? `<ol class="dstream">${groups.map((g) =>
      `<li class="dg"><span class="dstamp"><b class="mono">${esc(md(g.date))}</b><span>${rel(g.d)}</span></span><span class="dnode" aria-hidden="true"></span><ul>${g.items.map((it) => {
        const cat = CAT[it.category] || { label: it.category, c: "bone" };
        return `<li><a href="#${esc(encodeURIComponent(it.id))}" data-jump class="c-${cat.c}"><span class="tile sm">${esc(cat.label)}</span><span class="dt">${esc(titleOf(it))}</span></a></li>`;
      }).join("")}</ul></li>`).join("")}</ol>${dueList.length > shown.length ? `<p class="cat-note">只列最近 ${shown.length} 筆。<button type="button" class="linkish" data-due-all>用「截止最近」排序看全部</button></p>` : ""}` : `<p class="empty">14 天內沒有截止的項目。</p>`}`;
    const cnt = {};
    for (const it of base) cnt[it.category] = (cnt[it.category] || 0) + 1;
    $("cats").innerHTML = `<h2 id="h-cats">分類入口<small>有效筆數</small></h2><ul class="cats">${CATS.map((c) =>
      `<li><button type="button" class="cat c-${c.c}" data-type="${c.key}" aria-pressed="${S.type === c.key}"><span class="tile" aria-hidden="true"></span><span class="cn">${c.full}</span><span class="cc mono">${cnt[c.key] || 0}</span></button></li>`).join("")}</ul><p class="cat-note">點分類會套用上方的類型篩選。</p>`;
  }
  function renderSignals() {
    const list = (SIG.items || []).slice(0, 6);
    $("signals").innerHTML = `<h2 id="h-sig">AI 動態<small>新模型、降價、免費上下架</small></h2>${list.length ? `<ul class="sig">${list.map((s) =>
      `<li><span class="sd mono">${esc(md(s.published_at || s.date))}</span><span class="sk">${esc(SIG_KIND[s.kind] || s.kind || "動態")}</span><a href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a></li>`).join("")}</ul>` : `<p class="empty">目前沒有 AI 動態。</p>`}`;
  }
  function renderFoot() {
    const attr = (META.attribution || []).filter((a) => a.url).map((a) => `<a href="${esc(safeUrl(a.url))}" target="_blank" rel="noopener noreferrer">${esc(a.name)}</a>${a.license ? `（${esc(a.license)}）` : ""}`).join("、");
    $("attr").innerHTML = attr ? `資料來自 ${attr}。本頁只彙整與連結，條件以官方頁面為準。` : "";
    if (META.generated_at) { const t = tpe(META.generated_at); $("foot-upd").innerHTML = `最後更新<b>${t.ymd} ${t.hm}（台北）</b>${esc(SITE.siteName)}`; }
  }

  /* ---------- 整體渲染 ---------- */
  function syncControls() {
    for (const k of Object.keys(sel)) { sel[k].value = S[k]; sel[k].classList.toggle("set", k !== "sort" && !!S[k]); }
    q.value = S.q;
    document.querySelectorAll(".tbtn").forEach((b) => b.setAttribute("aria-pressed", String((b.dataset.type || "") === S.type)));
    const n = activeCount();
    $("fcount").textContent = n ? String(n) : "";
  }
  let base = [];
  function render() {
    base = baseList();
    const { total } = renderLedger();
    renderRail(base);
    syncControls();
    $("res").textContent = `顯示 ${total}／${base.length} 筆`;
    $("st-soon").innerHTML = `7 天內截止 <b>${base.filter((it) => it._days !== null && it._days <= 7).length}</b>`;
    $("st-new").innerHTML = `本週新增 <b>${base.filter((it) => it._new && !it._feat).length}</b>`;
    $("st-all").innerHTML = `有效項目 <b>${base.length.toLocaleString("en-US")}</b> 筆`;
  }
  function renderStatus() {
    if (!META.generated_at) return;
    const t = tpe(META.generated_at), ageH = (Date.now() - Date.parse(META.generated_at)) / 3.6e6;
    $("st-upd").innerHTML = `${t.md} ${t.hm} 更新${ageH > 26 ? ` <span class="warn">（資料已 ${Math.round(ageH)} 小時沒更新）</span>` : ""}`;
  }

  /* ---------- 網址狀態（query string；hash 留給展開某筆） ---------- */
  function readURL() {
    const p = new URLSearchParams(location.search);
    for (const k of FILTER_KEYS) if (p.has(k)) S[k] = p.get(k);
    if (!CAT[S.type]) S.type = "";
    for (const k of Object.keys(sel)) if (![...sel[k].options].some((o) => o.value === S[k])) S[k] = k === "sort" ? "pick" : "";
  }
  function syncURL(keepHash) {
    const p = new URLSearchParams();
    for (const k of FILTER_KEYS) { const v = k === "q" ? S.q.trim() : S[k]; if (v && !(k === "sort" && v === "pick")) p.set(k, v); }
    history.replaceState(null, "", location.pathname + (p.toString() ? "?" + p.toString() : "") + (keepHash ? location.hash : ""));   // 預設順便清掉 #id，免得重新整理又被展開
  }
  function change(patch, opt = {}) {
    Object.assign(S, patch);
    S.shownNew = PAGE_NEW; S.shownMore = PAGE_MORE;
    clearNotice();
    syncURL(); render();
    if (opt.scroll) $("featured").scrollIntoView({ block: "start" });
  }
  const reset = () => { q.value = ""; change({ type: "", rg: "", due: "", amt: "", tw: "", sort: "pick", q: "" }); };

  /* ---------- 展開／收合 ---------- */
  const rowEls = () => [...document.querySelectorAll("#ledger .row")];
  const rowOf = (id) => rowEls().find((r) => r.dataset.id === id);
  function toggle(row, want) {
    const it = BYID.get(row.dataset.id);
    const on = want === undefined ? !row.classList.contains("open") : want;
    let d = row.querySelector(".detail");
    if (on && !d) row.insertAdjacentHTML("beforeend", detailHTML(it));
    d = row.querySelector(".detail");
    if (d) d.hidden = !on;
    row.classList.toggle("open", on);
    const b = row.querySelector(".xp"), t = titleOf(it);
    b.setAttribute("aria-expanded", String(on));
    b.setAttribute("aria-label", `${on ? "收合" : "展開"}「${t}」完整欄位`);
    if (on) { open.add(it.id); lastOpened = it.id; } else open.delete(it.id);
  }
  function showNotice(msg) {
    $("notice-slot").innerHTML = `<div class="notice" role="status"><span>${esc(msg)}</span><button type="button" class="btn" data-close-notice>知道了</button></div>`;
  }
  const clearNotice = () => { $("notice-slot").innerHTML = ""; };

  /* 深連結 #<id>：找出該筆、必要時放寬篩選與分頁、展開、捲到、閃一下 */
  function openHash() {
    let id = "";
    try { id = decodeURIComponent(location.hash.slice(1)); } catch { /* 壞掉的編碼當作沒有 */ }
    clearNotice();
    if (!id) return;
    const it = BYID.get(id);
    if (!it && document.getElementById(id)) return;   // 頁內錨點（如 skip link 的 #featured）交給瀏覽器，不當項目處理
    if (!it) { showNotice("找不到這筆，可能已移除"); return; }
    if (!it._live) { showNotice("這筆已下架或過期"); return; }
    const find = () => { const L = compute(); for (const k of ["featured", "fresh", "more"]) { const i = L[k].indexOf(it); if (i >= 0) return [k, i]; } return null; };
    let pos = find();
    let relaxed = false;
    if (!pos) { Object.assign(S, { type: "", rg: "", due: "", amt: "", q: "", sort: "pick" }); pos = find(); relaxed = true; }
    if (!pos) { S.tw = "all"; pos = find(); relaxed = true; }
    if (relaxed) syncURL(true);   // 篩選放寬了，網址跟著更新（保留 #id）
    if (pos[0] === "fresh") S.shownNew = Math.max(S.shownNew, pos[1] + 1);
    if (pos[0] === "more") S.shownMore = Math.max(S.shownMore, pos[1] + 1);
    open.add(id); lastOpened = id;
    render();
    const row = rowOf(id);
    if (!row) return;
    row.classList.remove("hit"); void row.offsetWidth; row.classList.add("hit");
    row.scrollIntoView({ block: "start" });
    row.querySelector(".ttl a").focus({ preventScroll: true });
  }

  /* ---------- 複製、分享 ---------- */
  async function copyText(t) {
    try { await navigator.clipboard.writeText(t); return true; } catch { /* 沒權限就改用 execCommand */ }
    try {
      const ta = document.createElement("textarea");
      ta.value = t; ta.style.cssText = "position:fixed;opacity:0"; document.body.appendChild(ta); ta.select();
      const ok = document.execCommand("copy"); ta.remove(); return ok;
    } catch { return false; }
  }
  async function doCopy(it, btn) {
    const lab = btn.querySelector("span"), url = shareUrl(it);
    if (await copyText(url)) { lab.textContent = "已複製"; setTimeout(() => { lab.textContent = "複製連結"; }, 1500); } else prompt("複製這個連結", url);
  }

  /* ---------- 事件 ---------- */
  document.addEventListener("click", (ev) => {
    const t = ev.target;
    const row = t.closest?.("#ledger .row");
    if (t.closest("[data-close-notice]")) { clearNotice(); return; }
    const jump = t.closest("[data-jump]");
    if (jump) { ev.preventDefault(); history.replaceState(null, "", location.pathname + location.search + jump.getAttribute("href")); openHash(); return; }
    if (t.closest("[data-due-all]")) { change({ sort: "due", due: "30" }); return; }
    const mb = t.closest("[data-more]");
    if (mb) { if (mb.dataset.more === "new") S.shownNew += PAGE_NEW; else S.shownMore += PAGE_MORE; render(); return; }
    const cat = t.closest(".cat");
    if (cat) { change({ type: S.type === cat.dataset.type ? "" : cat.dataset.type }, { scroll: true }); return; }
    const tb = t.closest(".tbtn");
    if (tb) { change({ type: tb.dataset.type || "" }); return; }
    if (t.closest("[data-reset]")) { reset(); return; }
    if (!row) return;
    const it = BYID.get(row.dataset.id);
    const c = t.closest("[data-copy]");
    if (c) { doCopy(it, c); return; }
    if (t.closest("[data-share]")) {
      const url = shareUrl(it);
      if (navigator.share) navigator.share({ title: `${titleOf(it)}｜${SITE.siteName}`, text: sumOf(it), url }).catch(() => {});
      else doCopy(it, row.querySelector("[data-copy]"));
      return;
    }
    if (t.closest(".detail")) return;                                  // 展開區內其他地方（連結、按鈕）不收合
    if (t.closest(".xp")) { toggle(row); return; }
    const a = t.closest(".ttl a");
    if (a) { ev.preventDefault(); toggle(row); a.focus({ preventScroll: true }); return; }
    if (t.closest("a,button")) return;
    toggle(row); row.querySelector(".ttl a").focus({ preventScroll: true });
  });
  for (const k of Object.keys(sel)) sel[k].addEventListener("change", () => change({ [k]: sel[k].value }));
  let qt;
  q.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(() => change({ q: q.value }), 120); });
  $("search").addEventListener("submit", (ev) => { ev.preventDefault(); clearTimeout(qt); change({ q: q.value }); const f = document.querySelector("#ledger .row .ttl a"); if (f) f.focus(); });
  window.addEventListener("hashchange", openHash);

  /* 鍵盤：j/k 上下、o 展開、/ 搜尋、Esc 收合 */
  const fo = $("fopen");
  function openDrawer() { document.body.classList.add("drawer"); fo.setAttribute("aria-expanded", "true"); setTimeout(() => sel.rg.focus(), 50); }
  function closeDrawer() { document.body.classList.remove("drawer"); fo.setAttribute("aria-expanded", "false"); fo.focus(); }
  fo.addEventListener("click", () => (document.body.classList.contains("drawer") ? closeDrawer() : openDrawer()));
  document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeDrawer));
  const hb = $("howbtn");
  hb.addEventListener("click", () => { const on = hb.closest(".intro").classList.toggle("show-legend"); hb.setAttribute("aria-expanded", String(on)); });
  const tys = document.querySelector(".types"), fr = tys.closest(".filter-row");
  const fade = () => fr.classList.toggle("at-end", tys.scrollLeft + tys.clientWidth >= tys.scrollWidth - 2);
  tys.addEventListener("scroll", fade, { passive: true }); window.addEventListener("resize", fade); fade();
  const focusRow = () => document.activeElement?.closest?.(".row") || null;
  document.addEventListener("keydown", (ev) => {
    if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
    const tag = (ev.target.tagName || "").toLowerCase();
    if (ev.key === "Escape") {
      if (document.body.classList.contains("drawer")) { closeDrawer(); return; }
      if (tag === "input" && ev.target === q && q.value) return;
      let r = focusRow();
      if (!(r && r.classList.contains("open"))) r = lastOpened ? rowOf(lastOpened) : null;
      if (r && r.classList.contains("open")) { toggle(r, false); r.querySelector(".ttl a").focus({ preventScroll: true }); }
      return;
    }
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    if (ev.key === "/") { ev.preventDefault(); q.focus(); q.select(); return; }
    if (ev.key === "j" || ev.key === "k") {
      const v = rowEls(); if (!v.length) return;
      const cur = focusRow();
      let i = v.indexOf(cur);
      i = ev.key === "j" ? Math.min(v.length - 1, i + 1) : Math.max(0, i < 0 ? 0 : i - 1);
      v[i].querySelector(".ttl a").focus(); v[i].scrollIntoView({ block: "nearest" }); ev.preventDefault();
    }
    if (ev.key === "o" || ev.key === "x") { const c = focusRow(); if (c) { toggle(c); ev.preventDefault(); } }
  });

  /* 深淺色：跟隨系統，切換鈕可覆寫並記住 */
  const isDark = () => { const t = root.getAttribute("data-theme"); return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches; };
  function syncTheme() {
    if (isDark()) root.setAttribute("data-dark", ""); else root.removeAttribute("data-dark");
    const b = $("theme"); b.setAttribute("aria-label", isDark() ? "切換為淺色" : "切換為深色"); b.setAttribute("aria-pressed", String(isDark()));
  }
  syncTheme();
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", syncTheme);
  $("theme").addEventListener("click", () => { const n = isDark() ? "light" : "dark"; root.setAttribute("data-theme", n); store.set("aic-theme", n); syncTheme(); });

  /* sticky 頂列高度（給表頭 sticky 與捲動定位用）；手機版頂列不黏，高度算 0 */
  const topEl = document.querySelector(".top");
  function measureTop() { root.style.setProperty("--top-h", (getComputedStyle(topEl).position === "sticky" ? Math.ceil(topEl.getBoundingClientRect().height) : 0) + "px"); }
  measureTop();
  if (window.ResizeObserver) new ResizeObserver(measureTop).observe(topEl); else window.addEventListener("resize", measureTop);

  /* ---------- 啟動：骨架先出現，資料到了才換 ---------- */
  async function loadData() {
    if (!STATIC) return getJSON(API.data, { cache: "no-store" });
    try { return await getJSON(API.data); } catch { return getJSON(API.full); }   // lite.json 404 就退回完整版
  }
  readURL();
  syncControls();
  const sitePromise = getJSON("site.json").catch(() => ({}));
  const sigPromise = getJSON(API.signals, STATIC ? undefined : { cache: "no-store" }).catch(() => ({ items: [] }));
  loadData().then(async (data) => {
    const site = await sitePromise;
    SITE = { ...DEFAULT_SITE, ...site, reportForm: { ...DEFAULT_SITE.reportForm, ...(site.reportForm || {}), entries: { ...DEFAULT_SITE.reportForm.entries, ...(site.reportForm?.entries || {}) } } };
    SITE.siteUrl = (SITE.siteUrl || DEFAULT_SITE.siteUrl).replace(/\/?$/, "/");
    /* cfBeaconToken：流量統計由 scripts/build_site.py 在唯讀版建置時插入，這裡不載入 */
    META = data.meta || {}; ITEMS = data.items || [];
    prepare();
    renderStatus(); renderFoot();
    render();
    window.__ledger = { S, items: ITEMS, byId: BYID, meta: META, site: SITE, shareUrl, reportUrl, titleOf, compute, toTrad, today: () => TODAY, labels: { CAT, REGION_LABEL, REGION_SHORT }, base: () => base };   // 給 scripts/smoke.py 驗收用
    document.body.dataset.ready = "1";
    if (location.hash.length > 1) openHash();
    sigPromise.then((s) => { SIG = s || { items: [] }; renderSignals(); document.body.dataset.sigReady = "1"; });
  }).catch((e) => {
    $("featured").innerHTML = `<h2 id="h-featured"><span class="gt">今日精選</span></h2><p class="js-err">資料載入失敗：${esc(e.message)}。請稍後重新整理，或改開<a href="tool.html">工具版</a>。</p>`;
  });
})();
