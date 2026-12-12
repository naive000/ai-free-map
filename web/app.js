"use strict";
const CATS = [
  { key: "credit", label: "免費額度" },
  { key: "hackathon", label: "黑客松" },
  { key: "startup", label: "新創雲端" },
  { key: "deal", label: "折扣" },
  { key: "grant", label: "補助與就業" },
  { key: "checkin", label: "中國平台積分" },
];
const REGION_LABEL = { global: "全球／線上", taiwan: "台灣", india: "印度", china: "中國", us: "美國", canada: "加拿大", uk: "英國", europe: "歐洲", asia: "亞洲", multi: "多國（限部分國家）", other: "其他地區", unknown: "未標示" };
/* 地區群組：篩選選到群組 key 時，群組內所有地區都算命中（歐洲含英國；亞洲含印度；台灣、中國各自獨立）。
   地區篩選（renderControls／filtered）與自然語句解析（views.js 的 parseAsk／askResults）都走這張表 */
const REGION_GROUP = { europe: ["europe", "uk"], asia: ["asia", "india"] };
function regionHit(it, key) {
  const set = REGION_GROUP[key] || [key];
  return (it.region || []).some((r) => set.includes(r));
}
const KIND_LABEL = { training: "培訓", job: "職缺" };   // grant 分類下的子類型（extra.kind）
function twdText(n) { return n >= 1e4 ? `NT$${+(n / 1e4).toFixed(1)} 萬` : `NT$${n.toLocaleString()}`; }
/* 金額文字：來源有 value 就用它；沒有時改用 extra.prize_twd／grant_twd 的台幣數字 */
function valText(it) {
  if (it.value) return it.value;
  const n = it.extra?.prize_twd || it.extra?.grant_twd;
  return n ? twdText(n) : "";
}
const REVIEW_LABEL = { verified: "有效", pending: "待確認", stale: "資訊過時", broken: "失效" };
const SORTS = {
  deadline: "截止日（近→遠）",
  value: "評分／獎金（高→低）",
  newest: "最新加入",
  verified: "最近驗證",
};
const PAGE = 60;
const $ = (id) => document.getElementById(id);
/* 唯讀版（GitHub Pages，scripts/build_site.py 產生）：讀靜態 JSON、不能覆核、分流存 localStorage */
const STATIC = document.documentElement.dataset.static === "1";
const API = STATIC ? { data: "data/lite.json", signals: "data/signals.json" } : { data: "/api/data", signals: "/api/signals" };
/* 公開檔（lite.json）沒有的欄位：來源驗證日、AA 評分（score）、消失紀錄、覆核與連結檢查。唯讀版不排序、不顯示它們，免得出現誤導的 0 或空白 */
if (STATIC) { delete SORTS.verified; SORTS.value = "獎金（高→低）"; }
const store = {
  get(k, d) { try { const v = localStorage.getItem("aiintel:" + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("aiintel:" + k, JSON.stringify(v)); } catch { /* 無痕模式等 */ } },
};

let DATA = null, ITEMS = [], TODAY = "";
let BASE = "", BOOT = new Set(), DIFF_READY = false;   // 「自上次造訪以來」的基準日；首次建立日（不算新增）
const VIEWS = ["today", "ask", "news", "cards", "inbox", "dir"];
const KEY_CATS = new Set(["credit", "startup", "hackathon", "grant"]);   // 「即將截止」只看這三類，折扣多為限時促銷
/* 網址：#today、#ask?q=…、#inbox、#dir，或卡片檢視 #credit?q=…&region=…&sort=…&tags=a,b&nocard=1（可加書籤） */
function parseHash() {
  const [key, qs] = location.hash.slice(1).split("?");
  return { key: decodeURIComponent(key || ""), p: new URLSearchParams(qs || "") };
}
const H0 = parseHash().key;
const S = {
  view: VIEWS.includes(H0) ? H0 : CATS.some((c) => c.key === H0) ? "cards" : "today",   // 每天打開預設「今天」
  tab: (CATS.some((c) => c.key === H0) ? H0 : store.get("tab", "credit")),
  q: "", region: "", mode: "", sort: "deadline", nocard: false,
  showOld: false, showBroken: false, showSkip: false, tags: new Set(), quick: "", shown: PAGE,
};
function applyParams(p) {
  S.q = p.get("q") || ""; S.region = p.get("region") || ""; S.mode = p.get("mode") || "";
  if (SORTS[p.get("sort")]) S.sort = p.get("sort");
  S.nocard = p.get("nocard") === "1";
  S.tags = new Set((p.get("tags") || "").split(",").filter(Boolean));
  $("q").value = S.q; $("nocard").checked = S.nocard;
}
function syncURL() {
  if (S.view !== "cards") return;
  const p = new URLSearchParams();
  if (S.q.trim()) p.set("q", S.q.trim());
  if (S.region) p.set("region", S.region);
  if (S.mode) p.set("mode", S.mode);
  if (S.sort !== "deadline") p.set("sort", S.sort);
  if (S.nocard) p.set("nocard", "1");
  if (S.tags.size) p.set("tags", [...S.tags].join(","));
  const qs = p.toString().replace(/%2C/g, ",");
  history.replaceState(null, "", "#" + S.tab + (qs ? "?" + qs : ""));
}

/* 雜訊過濾偏好（只存本機瀏覽器）：套用到今天、卡片、收件匣、名錄 */
const PREF = Object.assign({ hideCats: [], hideCard: false, hideRegions: [], showStudent: false, showNoTw: false }, store.get("prefs", {}));
function prefOK(it) {
  if (it.link?.dead === true) return false;                      // 連結失效＝下架，不提供開關（直接用網址仍能開詳情）
  if (it.ai?.tw === "no" && !PREF.showNoTw) return false;         // AI 判讀台灣不可申請：預設隱藏
  if (it.student_only && !PREF.showStudent) return false;   // 只限學生的方案預設隱藏
  if (PREF.hideCats.includes(it.category)) return false;
  if (PREF.hideCard && it.requires_card === true) return false;
  const rg = it.region || [];
  if (PREF.hideRegions.length && rg.length && rg.every((r) => PREF.hideRegions.includes(r))) return false;
  return true;
}
const visibleCats = () => CATS.filter((c) => !PREF.hideCats.includes(c.key));
let current = null;

/* ---------- AI 加值欄位（it.ai：title_zh、summary_zh、tw、tw_src、needs_company、needs_card；tw_reason 不顯示）的顯示 helper ---------- */
const titleOf = (it) => it.ai?.title_zh || it.title;                 // 中文標題優先，沒有就原標題
const summaryOf = (it) => it.ai?.summary_zh || "";                   // 一句話重點（沒有就不顯示）
const origTitleOf = (it) => (it.ai?.title_zh && it.ai.title_zh.trim() !== (it.title || "").trim() ? it.title : "");
const twOf = (it) => (["yes", "no"].includes(it.ai?.tw) ? it.ai.tw : "unknown");
const TW_LABEL = { yes: "台灣可", no: "台灣不可", unknown: "資格未寫明" };
const needsCard = (it) => it.requires_card === true || (it.requires_card == null && it.ai?.needs_card === true);
const isDead = (it) => it.link?.dead === true;
const AI_NOTE = "AI 判讀，以官方為準";
const DISCLAIMER = "資格判讀與中文摘要由 AI 產生，可能有誤，申請前請以官方頁面為準。";
const REPORT_URL = "https://github.com/naive000/ai-free-map/issues/new";
let ATTR = {};   // meta.attribution 依 source key 索引：{name 顯示名稱, url, license…}
const srcLabel = (key) => ATTR[key]?.name || key;
/* 標籤：台灣可否（有 ai 時帶「AI」記號與 title 提示）＋需公司＋需綁卡（只出現一個） */
function twPill(it) {
  const k = twOf(it), ai = !!it.ai;
  const tip = ai ? AI_NOTE + (it.ai.tw_src === "official" ? "；依官方頁判讀" : "") : "尚無 AI 判讀，資格請看官方頁面";
  return `<span class="pill tw tw-${k}" title="${esc(tip)}">${TW_LABEL[k]}${ai ? `<span class="ai-mark">AI</span>` : ""}</span>`;
}
function flagPills(it) {
  return twPill(it)
    + (it.ai?.needs_company === true ? `<span class="pill need" title="${esc(AI_NOTE)}">需公司</span>` : "")
    + (needsCard(it) ? `<span class="pill need">需綁卡</span>` : "");
}
function reportURL(it) {
  const body = `項目 id：${it.id}\n官方連結：${it.url || ""}\n\n請描述哪裡有誤：\n`;
  return `${REPORT_URL}?title=${encodeURIComponent("[回報] " + titleOf(it))}&body=${encodeURIComponent(body)}`;
}

function safeUrl(u) { return /^https?:\/\//i.test(u || "") ? u : "#"; }   // 外部來源的網址只收 http(s)
function esc(s) { return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function daysBetween(a, b) { return Math.round((Date.parse(b) - Date.parse(a)) / 86400000); }
function plusDays(d, n) { const t = new Date(d + "T00:00:00Z"); t.setUTCDate(t.getUTCDate() + n); return t.toISOString().slice(0, 10); }
function localDay() { return new Date().toLocaleDateString("sv-SE"); }   // 本機日期 YYYY-MM-DD（不受資料延遲影響）
function relTime(iso) {
  const m = Math.round((Date.now() - Date.parse(iso)) / 60000);
  if (m < 60) return `${Math.max(m, 1)} 分鐘前`;
  if (m < 1440) return `${Math.round(m / 60)} 小時前`;
  return `${Math.round(m / 1440)} 天前`;
}

async function load() {
  const r = await fetch(API.data, { cache: "no-store" });
  if (!r.ok) throw new Error((await r.json()).error || r.statusText);
  DATA = await r.json();
  ITEMS = DATA.items;
  if (STATIC) for (const it of ITEMS) it.status ??= "active";   // 公開檔只有公開（active）項目，不帶 status
  TODAY = DATA.meta.today;
  ATTR = Object.fromEntries((DATA.meta.attribution || []).map((a) => [a.source, a]));
  for (const it of ITEMS) {
    it._hay = [it.title, it.ai?.title_zh, it.ai?.summary_zh, it.provider, it.value, it.description, (it.tags || []).join(" "), it.location].join(" ").toLowerCase();
  }
  computeBaseline();
}

/* 基準日 = 上次造訪時看到的資料日期；同一天重開沿用前一次的基準，最多回看 7 天（消失項目只保留 7 天） */
function computeBaseline() {
  const hist = DATA.meta.history || [];
  BOOT = new Set(hist.filter((h) => h.bootstrap).map((h) => h.date));
  if (DATA.meta.bootstrap) BOOT.add(TODAY);
  const last = store.get("lastDay", null), prev = store.get("prevDay", null);
  let base;
  if (last && last > TODAY) base = TODAY;   // 拿到比上次更舊的資料（pull 失敗等）：不倒退基準
  else if (last && last !== TODAY) { base = last; store.set("prevDay", base); store.set("lastDay", TODAY); }
  else if (last === TODAY) base = prev || plusDays(TODAY, -1);
  else { base = plusDays(TODAY, -1); store.set("prevDay", base); store.set("lastDay", TODAY); }
  const floor = plusDays(TODAY, -7);
  BASE = base < floor ? floor : base;
  DIFF_READY = hist.some((h) => !h.bootstrap && h.date > BASE && h.date <= TODAY) || (!BOOT.has(TODAY) && !hist.length);
}
function sinceLabel() { return BASE === plusDays(TODAY, -1) ? "今日" : `${BASE.slice(5).replace("-", "/")} 之後`; }

function isSoon(it) { return it.status === "active" && it.claim_deadline && it.claim_deadline <= plusDays(TODAY, 7); }
function isNew(it) { return it.first_seen_at > BASE && it.first_seen_at <= TODAY && !BOOT.has(it.first_seen_at); }
function isGoneToday(it) { return it.status === "gone" && !!it.gone_at && it.gone_at > BASE; }   // 自基準日後消失
const decided = (it) => (typeof decOf === "function" ? decOf(it) : null);

function baseFilter(it) {
  if (!prefOK(it)) return false;
  if (!S.showBroken && it.review?.status === "broken") return false;
  if (!S.showSkip && decided(it) === "skip") return false;   // 分流略過的，卡片檢視也不再出現
  if (S.quick === "gone") return isGoneToday(it);
  if (!S.showOld && it.status !== "active") return false;
  if (S.quick === "new") return isNew(it);
  if (S.quick === "soon") return isSoon(it);
  return true;
}

function filtered() {
  const q = S.q.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const list = ITEMS.filter((it) => {
    if (it.category !== S.tab) return false;
    if (!baseFilter(it)) return false;
    if (q.length && !q.every((w) => it._hay.includes(w))) return false;
    if (S.region && !regionHit(it, S.region)) return false;
    if (S.mode && it.mode !== S.mode) return false;
    if (S.nocard && it.requires_card !== false) return false;
    for (const t of S.tags) if (!(it.tags || []).includes(t)) return false;
    return true;
  });
  const dl = (it) => it.claim_deadline || "9999-12-31";
  const val = (it) => (it.category === "hackathon" ? it.prize_usd : it.score) ?? -1;
  const ver = (it) => it.sources.map((s) => s.verified_at || "").sort().pop() || "";
  const cmp = {
    deadline: (a, b) => (b.status === "active") - (a.status === "active") || dl(a).localeCompare(dl(b)) || val(b) - val(a),
    value: (a, b) => val(b) - val(a) || dl(a).localeCompare(dl(b)),
    newest: (a, b) => b.first_seen_at.localeCompare(a.first_seen_at) || dl(a).localeCompare(dl(b)),
    verified: (a, b) => ver(b).localeCompare(ver(a)),
  }[S.sort];
  return list.sort(cmp);
}

function deadlinePill(it) {
  const d = it.claim_deadline;
  if (it.status === "gone") return `<span class="pill dl past">已從來源消失</span>`;
  if (!d) return it.category === "hackathon" ? "" : `<span class="pill dl open">無截止日</span>`;
  const n = daysBetween(TODAY, d);
  const label = it.category === "hackathon" ? "報名截止" : "截止";
  if (n < 0) return `<span class="pill dl past">${label} ${d}</span>`;
  if (n === 0) return `<span class="pill dl soon">今天${label}</span>`;
  if (n <= 7) return `<span class="pill dl soon">剩 ${n} 天</span>`;
  return `<span class="pill dl">${label} ${d}</span>`;
}

function card(it) {
  const rs = it.review?.status || "pending";
  const meta = [deadlinePill(it)];
  if (KIND_LABEL[it.extra?.kind]) meta.unshift(`<span class="pill kind">${KIND_LABEL[it.extra.kind]}</span>`);
  if (it.score != null) meta.push(`<span class="pill score">AA ${Math.round(it.score)}</span>`);
  if (it.mode) meta.push(`<span class="pill">${it.mode === "online" ? "線上" : it.mode === "offline" ? "線下" : "混合"}</span>`);
  meta.push(flagPills(it));
  if (it.requires_card === false) meta.push(`<span class="pill">免信用卡</span>`);
  if (it.student_only) meta.push(`<span class="pill">限學生</span>`);
  if (it.sources.length > 1) meta.push(`<span class="pill">${it.sources.length} 個來源</span>`);
  const d = decided(it);
  const badge = (it.status === "gone" ? `<span class="badge gone">已消失</span>` : isNew(it) ? `<span class="badge new">NEW</span>` : "")
    + (d === "take" ? `<span class="badge take">已收下</span>` : d === "skip" ? `<span class="badge gone">已略過</span>` : "");
  return `<article class="card ${it.status !== "active" ? "dim" : ""}" tabindex="0" data-id="${esc(it.id)}">
    <div class="c-top">${STATIC ? "" : `<span class="dot ${rs}" title="覆核：${REVIEW_LABEL[rs]}"></span>`}<span class="c-prov">${esc(it.provider)}</span>${badge}</div>
    <h3 class="c-title" ${origTitleOf(it) ? `title="${esc("原文標題：" + it.title)}"` : ""}>${esc(titleOf(it))}</h3>
    ${summaryOf(it) ? `<p class="c-sum">${esc(summaryOf(it))}</p>` : ""}
    <div class="c-value ${valText(it) ? "" : "none"}">${esc(valText(it) || (it.category === "hackathon" ? "獎金未公布" : "詳見官方頁面"))}</div>
    <div class="c-meta">${meta.join("")}</div>
    <div class="c-foot"><span class="c-foot-l"><span class="c-src">來源：${esc(srcLabel(it.sources[0]?.name || ""))}</span><span class="c-tags">${esc((it.tags || []).slice(0, 4).join(" · "))}</span></span>
      <a class="btn go" href="${esc(safeUrl(it.url))}" target="_blank" rel="noopener" data-go>前往 ↗</a></div>
  </article>`;
}

function renderHeader() {
  const m = DATA.meta;
  $("updated").textContent = `資料更新於 ${relTime(m.generated_at)}（${new Date(m.generated_at).toLocaleString("zh-TW", { hour12: false })}）· 共 ${m.total} 筆`;
  const soon = ITEMS.filter((it) => isSoon(it) && KEY_CATS.has(it.category) && decided(it) !== "skip" && prefOK(it)).length;
  const added = ITEMS.filter((it) => isNew(it) && it.status === "active" && decided(it) !== "skip" && prefOK(it)).length;
  const gone = ITEMS.filter((it) => isGoneToday(it) && prefOK(it)).length;
  const stat = (k, n, label) => `<button class="stat ${k} ${S.quick === k ? "on" : ""}" data-quick="${k}" aria-pressed="${S.quick === k}"><b>${n}</b><span>${label}</span></button>`;
  $("stats").innerHTML = stat("new", DIFF_READY ? added : "—", DIFF_READY ? `${sinceLabel()}新增` : "新增（首次建立）")
    + (STATIC ? "" : stat("gone", gone, `${sinceLabel()}消失`)) + stat("soon", soon, "7 天內截止");   // 公開檔只有有效項目，沒有消失紀錄：唯讀版不列「消失」
  renderBanner();
}

/* 新鮮度警示：資料太舊、來源失敗、啟動時 pull 失敗、品質警告 */
function renderBanner() {
  const m = DATA.meta, msgs = [];
  const ageH = (Date.now() - Date.parse(m.generated_at)) / 3.6e6;
  if (ageH > 26) msgs.push(`資料已 ${Math.round(ageH)} 小時沒更新（每天 07:30 由 GitHub Actions 更新，可能延遲或失敗）`);
  const bad = (m.sources || []).filter((s) => s.status !== "ok");
  if (bad.length) msgs.push(`${bad.length} 個來源這次抓取失敗${bad.every((s) => s.status !== "fail") ? "，沿用上一份資料" : ""}：${bad.map((s) => s.name).join("、")}`);   // 公開檔的 fail＝失敗且沒有上一份可沿用
  if (m.pull && !m.pull.ok) msgs.push(`啟動時 git pull 失敗，看到的可能不是最新資料（${m.pull.msg || "原因不明"}）`);
  const sigBad = (typeof SIG !== "undefined" ? SIG.sources || [] : []).filter((s) => s.status === "failed");
  if (sigBad.length) msgs.push(`AI 動態有 ${sigBad.length} 個來源抓取失敗：${sigBad.map((s) => s.name).join("、")}`);
  for (const w of m.warnings || []) msgs.push(typeof w === "string" ? w : w.msg || JSON.stringify(w));
  $("banner").hidden = !msgs.length;
  $("banner").innerHTML = msgs.map((x) => `<div>⚠ ${esc(x)}</div>`).join("");
  if (!visibleCats().some((c) => c.key === S.tab)) S.tab = (visibleCats()[0] || CATS[0]).key;
  $("tabs").innerHTML = visibleCats().map((c) => {
    const n = ITEMS.filter((it) => it.category === c.key && baseFilter(it)).length;
    return `<button class="tab" role="tab" aria-selected="${S.tab === c.key}" tabindex="${S.tab === c.key ? 0 : -1}" aria-controls="grid" data-tab="${c.key}">${c.label}<span class="n">${n}</span></button>`;
  }).join("");
}

function renderControls() {
  const inTab = ITEMS.filter((it) => it.category === S.tab && baseFilter(it));
  const regions = [...new Set(inTab.flatMap((it) => it.region || []))];
  for (const [g, members] of Object.entries(REGION_GROUP)) if (members.some((m) => regions.includes(m)) && !regions.includes(g)) regions.push(g);   // 只有英國／印度時也要有「歐洲」「亞洲」可選
  regions.sort();
  if (S.region && !regions.includes(S.region)) S.region = "";
  $("region").innerHTML = `<option value="">所有地區</option>` + regions.map((r) => `<option value="${r}" ${S.region === r ? "selected" : ""}>${REGION_LABEL[r] || r}</option>`).join("");
  $("region").hidden = regions.length < 2;
  const modes = [...new Set(inTab.map((it) => it.mode).filter(Boolean))];
  $("mode").hidden = modes.length < 2;
  $("mode").innerHTML = `<option value="">線上＋線下</option><option value="online" ${S.mode === "online" ? "selected" : ""}>只看線上</option><option value="offline" ${S.mode === "offline" ? "selected" : ""}>只看線下</option>`;
  $("cardWrap").hidden = !inTab.some((it) => it.requires_card === false);
  $("sort").innerHTML = Object.entries(SORTS).map(([k, v]) => `<option value="${k}" ${S.sort === k ? "selected" : ""}>${v}</option>`).join("");
  const freq = {};
  for (const it of inTab) for (const t of it.tags || []) freq[t] = (freq[t] || 0) + 1;
  const top = Object.entries(freq).filter(([, n]) => n >= 2).sort((a, b) => b[1] - a[1]).slice(0, 16).map(([t]) => t);
  for (const t of [...S.tags]) if (!top.includes(t)) top.unshift(t);
  $("tagbar").innerHTML = top.map((t) => `<button class="tagbtn ${S.tags.has(t) ? "on" : ""}" data-tag="${esc(t)}">${esc(t)}</button>`).join("");
  const qf = { new: `只顯示${sinceLabel()}新增`, gone: `只顯示${sinceLabel()}消失`, soon: "只顯示 7 天內截止" }[S.quick];
  $("activeFilter").hidden = !qf;
  if (qf) $("activeFilter").innerHTML = `<span>${qf}</span><button data-clear>清除</button>`;
}

function renderGrid() {
  const list = filtered();
  const slice = list.slice(0, S.shown);
  $("grid").innerHTML = slice.length ? slice.map(card).join("") : `<div class="empty">沒有符合條件的項目，試試清除搜尋或篩選。</div>`;
  $("resultline").textContent = `顯示 ${slice.length} / ${list.length} 筆`;
  $("more").hidden = list.length <= S.shown;
  syncURL();
}

/* ---------- 偏好對話框 ---------- */
function renderPrefs() {
  const regions = [...new Set(ITEMS.flatMap((it) => it.region || []))].filter((r) => r !== "global" && r !== "unknown").sort();
  const box = (group, v, label, on) => `<label class="pf"><input type="checkbox" data-pg="${group}" value="${esc(v)}" ${on ? "checked" : ""}> ${esc(label)}</label>`;
  $("prefBody").innerHTML = `<h3>隱藏整個分類</h3><div class="pf-row">${CATS.map((c) => box("cat", c.key, c.label, PREF.hideCats.includes(c.key))).join("")}</div>
    <h3>隱藏需要信用卡的</h3><div class="pf-row">${box("card", "1", "需要綁信用卡的額度／方案", PREF.hideCard)}</div>
    <h3>學生方案</h3><div class="pf-row">${box("student", "1", "顯示只限學生的額度、黑客松（預設隱藏）", PREF.showStudent)}</div>
    <h3>台灣不可申請</h3><div class="pf-row">${box("notw", "1", "顯示 AI 判讀台灣不可申請的項目（預設隱藏，卡片會標「台灣不可」）", PREF.showNoTw)}</div>
    <h3>隱藏「只限這些地區」的</h3><div class="pf-row">${regions.map((r) => box("region", r, REGION_LABEL[r] || r, PREF.hideRegions.includes(r))).join("")}</div>
    <p class="sm">${STATIC ? "偏好與分流決定都只存在這個瀏覽器，換裝置不會同步" : "只存在這台電腦的瀏覽器"}；不影響資料本身。全球／未標示地區的項目不會被地區偏好隱藏。</p>`;
}
function prefCount() { return PREF.hideCats.length + (PREF.hideCard ? 1 : 0) + PREF.hideRegions.length + (PREF.showStudent ? 1 : 0) + (PREF.showNoTw ? 1 : 0); }
function savePrefs() {
  store.set("prefs", PREF);
  $("prefN").textContent = prefCount() ? ` ${prefCount()}` : "";
  S.shown = PAGE;
  render();
}

function renderFoot() {
  const m = DATA.meta;
  const rows = (m.sources || []).map((s) => s.status === "ok"
    ? `<span class="ok">● ${esc(s.name)}${s.count != null ? " " + s.count : ""}</span>`   // 公開檔沒有各來源筆數
    : `<span class="bad" title="${esc(s.error || "")}">● ${esc(s.name)} 失敗${s.last_ok ? (s.status === "fail" ? "（上次成功 " : "（沿用 ") + esc(s.last_ok.slice(0, 10)) + "）" : ""}</span>`).join("");
  const attr = (m.attribution || []).map((a) => `<a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.name)}</a>${a.license ? `（${esc(a.license)}）` : ""}`).join("、");
  $("foot").innerHTML = `<div>來源狀態</div><div class="srcrow">${rows}</div><div>資料來自 ${attr}。本頁只彙整與連結，條件以官方頁面為準${STATIC ? "；這是每日自動更新的唯讀版，每筆的「最後確認」日期見詳情" : ""}。</div>`;
}

function render() {
  store.set("tab", S.tab);
  document.querySelectorAll("#views .view").forEach((b) => {
    const on = b.dataset.view === S.view;
    b.setAttribute("aria-selected", String(on)); b.tabIndex = on ? 0 : -1;
    b.setAttribute("aria-controls", b.dataset.view === "cards" ? "cardsView" : "viewRoot");
  });
  const cards = S.view === "cards";
  $("cardsView").hidden = !cards;
  $("viewRoot").hidden = cards;
  $("tabs").hidden = !cards;
  renderHeader();
  if (cards) { renderControls(); renderGrid(); }
  else if (typeof renderView === "function") renderView(S.view);
}

function openDetail(id) {
  const it = ITEMS.find((x) => x.id === id);
  if (!it) return;
  current = it;
  $("dProv").textContent = `${it.provider} · ${CATS.find((c) => c.key === it.category)?.label || ""}${KIND_LABEL[it.extra?.kind] ? " · " + KIND_LABEL[it.extra.kind] : ""}`;
  $("dTitle").textContent = titleOf(it);
  $("dOrig").textContent = origTitleOf(it) ? `原文標題：${it.title}` : "";
  $("dOrig").hidden = !origTitleOf(it);
  $("dValue").textContent = valText(it);
  $("dSum").textContent = summaryOf(it);
  $("dSum").hidden = !summaryOf(it);
  const why = it.ai ? AI_NOTE + (it.ai.tw_src === "official" ? "；依官方頁判讀" : "") : "尚無 AI 判讀，資格請看官方頁面。";
  $("dFlags").innerHTML = `<div class="flag-row">${flagPills(it)}${isDead(it) ? `<span class="pill dead">連結失效</span>` : ""}</div>
    <p class="tw-why">${esc(why)}</p>
    ${isDead(it) ? `<p class="dead-note">連結失效：官方連結連續多日打不開，這筆已從列表下架，僅供直接開網址時查看。</p>` : ""}`;
  const f = [];
  const add = (k, v) => { if (v != null && v !== "" && !(Array.isArray(v) && !v.length)) f.push(`<dt>${k}</dt><dd>${esc(v)}</dd>`); };
  const addHtml = (k, html) => f.push(`<dt>${k}</dt><dd>${html}</dd>`);
  add(it.category === "hackathon" ? "報名截止" : "領取截止", it.claim_deadline ? `${it.claim_deadline}（${((n) => n > 0 ? "剩 " + n + " 天" : n === 0 ? "今天截止" : "已截止")(daysBetween(TODAY, it.claim_deadline))}）` : (it.category === "hackathon" ? null : "無截止日"));
  add("額度有效期", it.validity);
  if (it.starts_at) add("活動期間", `${it.starts_at.slice(0, 10)} → ${(it.ends_at || "").slice(0, 10)}`);
  add("形式", it.mode && ({ online: "線上", offline: "線下", hybrid: "混合" }[it.mode]));
  add("地點", it.location);
  add("地區", (it.region || []).map((r) => REGION_LABEL[r] || r).join("、"));
  add("參賽／申請資格", it.eligibility);
  add("信用卡", it.requires_card == null ? null : it.requires_card ? "需要" : "不需要");
  add("註冊", it.signup == null ? null : it.signup ? "需要帳號" : "免註冊");
  add("AA 評分", it.score != null ? it.score.toFixed(1) : null);
  if (it.extra?.participants) add("報名人數", it.extra.participants.toLocaleString());
  if (it.extra?.price) add("價格", it.extra.price);
  if (it.extra?.promo_code) add("優惠碼", it.extra.promo_code);
  add("標籤", (it.tags || []).join("、"));
  add("首次出現", it.first_seen_at + (it.gone_at ? `；${it.gone_at} 從來源消失` : ""));
  add("最後確認", `${it.last_seen_at}（來源頁面最後一次還看得到這筆）`);
  { const v = verifiedOn(it); if (v) add("驗證／覆核", `${v}（來源標的驗證日或人工覆核日）`); }
  addHtml("來源", it.sources.map((s) => ATTR[s.name]?.url
    ? `<a href="${esc(safeUrl(ATTR[s.name].url))}" target="_blank" rel="noopener">${esc(srcLabel(s.name))}</a>` : esc(srcLabel(s.name))).join("、"));
  if (STATIC) { add("連結檢查", "線上版不提供（連結失效的已先下架）"); add("覆核狀態", "線上版不提供"); }   // 公開檔沒有 link／review，不能顯示「尚未檢查」「待確認」這種誤導的預設值
  else add("連結檢查", linkText(it));
  $("dFacts").innerHTML = f.join("");
  $("dDesc").textContent = it.description || "（來源沒有提供描述）";
  $("dDesc").hidden = !it.description;
  $("dSrcs").innerHTML = it.sources.map((s) => `<li><b>${esc(s.name)}</b>${s.status ? ` <span class="sm">· ${esc(s.status)}</span>` : ""}${s.verified_at ? ` <span class="sm">· 驗證 ${esc(s.verified_at)}</span>` : ""}
    ${s.value ? `<span class="sv">${esc(s.value)}</span>` : ""}${s.url ? `<a href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener">${esc(s.url.replace(/^https?:\/\//, "").slice(0, 70))}</a>` : ""}</li>`).join("");
  $("dReviewH").hidden = $("dReview").hidden = STATIC;   // 唯讀版不能覆核，狀態改列在上面的欄位
  const rs = it.review?.status || "pending";
  document.querySelectorAll('input[name="rs"]').forEach((r) => { r.checked = r.value === rs; });
  $("dNote").value = it.review?.note || "";
  $("dSaved").textContent = it.review?.reviewed_at ? `上次覆核：${it.review.reviewed_at.slice(0, 16).replace("T", " ")}` : "";
  $("dSaved").className = "saved";
  $("dGo").href = safeUrl(it.url);
  $("dReport").href = reportURL(it);
  $("detail").showModal();
}

/* 來源標的驗證日、人工覆核日取較新的（沒有就空字串） */
function verifiedOn(it) {
  const v = [...it.sources.map((s) => s.verified_at || ""), (it.review?.reviewed_at || "").slice(0, 10)].filter(Boolean).sort().pop();
  return v ? v.slice(0, 10) : "";
}
/* 連結檢查結果（linkcheck.py 的 it.link）：正常／被擋無法確認／尚未檢查；連續打不開＝連結失效 */
function linkText(it) {
  const l = it.link;
  if (!l || !l.state) return "尚未檢查";
  const at = l.checked_at ? `（${l.checked_at}）` : "";
  if (l.dead) return `連結失效${at}`;
  return ({ ok: "正常", unknown: "被擋無法確認", broken: "打不開，待複查" }[l.state] || "尚未檢查") + at;
}

async function saveReview() {
  const status = document.querySelector('input[name="rs"]:checked')?.value;
  if (!current || !status) return;
  $("dSave").disabled = true;
  try {
    const r = await fetch("/api/review", {
      method: "POST", headers: { "Content-Type": "application/json", "X-AIIntel": "1" },
      body: JSON.stringify({ id: current.id, status, note: $("dNote").value }),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    current.review = j.review;
    $("dSaved").textContent = "已儲存，正在 commit…";
    $("dSaved").className = "saved";
    setTimeout(async () => {
      try { const p = await (await fetch("/api/ping")).json(); if (p.git) $("dSaved").textContent = `已儲存（${p.git}）`; } catch { /* 忽略 */ }
    }, 2500);
    render();
  } catch (e) {
    $("dSaved").textContent = "儲存失敗：" + e.message;
    $("dSaved").className = "saved err";
  } finally {
    $("dSave").disabled = false;
  }
}

/* 分頁列：左右方向鍵／Home／End 切換（WAI-ARIA tabs 的 roving tabindex） */
function rovingKeys(container, sel) {
  container.addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    const btns = [...container.querySelectorAll(sel)];
    const i = btns.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    const j = e.key === "Home" ? 0 : e.key === "End" ? btns.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + btns.length) % btns.length;
    btns[j].click();
    [...container.querySelectorAll(sel)][j]?.focus();   // 重繪後節點會換掉，重新找
  });
}

function bind() {
  let qt;
  $("q").addEventListener("input", (e) => { clearTimeout(qt); qt = setTimeout(() => { S.q = e.target.value; S.shown = PAGE; renderGrid(); }, 120); });
  $("region").addEventListener("change", (e) => { S.region = e.target.value; S.shown = PAGE; renderGrid(); });
  $("mode").addEventListener("change", (e) => { S.mode = e.target.value; S.shown = PAGE; renderGrid(); });
  $("sort").addEventListener("change", (e) => { S.sort = e.target.value; store.set("sort", S.sort); renderGrid(); });
  $("nocard").addEventListener("change", (e) => { S.nocard = e.target.checked; S.shown = PAGE; renderGrid(); });
  $("showOld").addEventListener("change", (e) => { S.showOld = e.target.checked; S.shown = PAGE; render(); });
  $("showBroken").addEventListener("change", (e) => { S.showBroken = e.target.checked; S.shown = PAGE; render(); });
  $("showSkip").addEventListener("change", (e) => { S.showSkip = e.target.checked; S.shown = PAGE; render(); });
  $("more").addEventListener("click", () => { S.shown += PAGE; renderGrid(); });
  $("views").addEventListener("click", (e) => {
    const b = e.target.closest("[data-view]"); if (!b) return;
    S.view = b.dataset.view;
    const q = S.view === "ask" && typeof AK === "object" && AK.text?.trim() ? "?q=" + encodeURIComponent(AK.text.trim()) : "";
    history.replaceState(null, "", "#" + (S.view === "cards" ? S.tab : S.view) + q); render();
  });
  $("tabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-tab]"); if (!b) return;
    S.tab = b.dataset.tab; S.tags.clear(); S.region = ""; S.mode = ""; S.shown = PAGE;
    history.replaceState(null, "", "#" + S.tab); render();
  });
  $("stats").addEventListener("click", (e) => {
    const b = e.target.closest("[data-quick]"); if (!b) return;
    S.quick = S.quick === b.dataset.quick ? "" : b.dataset.quick; S.shown = PAGE;
    if (S.view !== "cards") { S.view = "cards"; history.replaceState(null, "", "#" + S.tab); }
    if (S.quick) { // 跳到有資料的第一個分頁
      const has = (k) => ITEMS.some((it) => it.category === k && baseFilter(it));
      if (!has(S.tab)) { const c = CATS.find((c) => has(c.key)); if (c) S.tab = c.key; }
    }
    render();
  });
  $("activeFilter").addEventListener("click", (e) => { if (e.target.closest("[data-clear]")) { S.quick = ""; render(); } });
  $("tagbar").addEventListener("click", (e) => {
    const b = e.target.closest("[data-tag]"); if (!b) return;
    const t = b.dataset.tag; S.tags.has(t) ? S.tags.delete(t) : S.tags.add(t); S.shown = PAGE; renderControls(); renderGrid();
  });
  $("grid").addEventListener("click", (e) => {
    if (e.target.closest("[data-go]")) return;
    const c = e.target.closest(".card"); if (c) openDetail(c.dataset.id);
  });
  $("grid").addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && e.target.classList.contains("card")) { e.preventDefault(); openDetail(e.target.dataset.id); }
  });
  window.addEventListener("hashchange", () => {   // 書籤／連結切換檢視或分頁
    const { key, p } = parseHash();
    if (key === "item") { if (DATA && p.get("id")) openDetail(p.get("id")); return; }   // #item?id=… 直接開某筆詳情（連結失效的也開得到）
    if (VIEWS.includes(key)) { S.view = key; if (key === "ask" && typeof askFromHash === "function") askFromHash(p); }
    else if (CATS.some((c) => c.key === key)) { S.view = "cards"; S.tab = key; applyParams(p); }
    else return;
    if (DATA) render();
  });
  rovingKeys($("views"), ".view");
  rovingKeys($("tabs"), ".tab");
  $("moreFilters").addEventListener("click", () => {
    const open = $("cardsView").classList.toggle("more-open");
    $("moreFilters").setAttribute("aria-expanded", String(open));
  });
  $("prefBtn").addEventListener("click", () => { renderPrefs(); $("prefs").showModal(); });
  $("prefs").addEventListener("click", (e) => { if (e.target === $("prefs")) $("prefs").close(); });
  $("prefBody").addEventListener("change", (e) => {
    const c = e.target.closest("[data-pg]"); if (!c) return;
    const list = { cat: PREF.hideCats, region: PREF.hideRegions }[c.dataset.pg];
    if (c.dataset.pg === "card") PREF.hideCard = c.checked;
    else if (c.dataset.pg === "student") PREF.showStudent = c.checked;
    else if (c.dataset.pg === "notw") PREF.showNoTw = c.checked;
    else if (c.checked) list.push(c.value);
    else list.splice(list.indexOf(c.value), 1);
    savePrefs();
  });
  $("prefReset").addEventListener("click", () => {
    PREF.hideCats = []; PREF.hideCard = false; PREF.hideRegions = []; PREF.showStudent = false; PREF.showNoTw = false;
    renderPrefs(); savePrefs();
  });
  $("dSave").addEventListener("click", saveReview);
  $("detail").addEventListener("click", (e) => { if (e.target === $("detail")) $("detail").close(); });
  if (!STATIC) setInterval(() => fetch("/api/ping").catch(() => {}), 60000);   // 頁面開著就維持 server 存活
}

(async function init() {
  S.sort = store.get("sort", "deadline");
  if (!SORTS[S.sort]) S.sort = "deadline";   // 唯讀版沒有「最近驗證」排序，存過的值要退回預設
  if (!CATS.some((c) => c.key === S.tab)) S.tab = "credit";
  if (S.view === "cards") applyParams(parseHash().p);
  $("prefN").textContent = prefCount() ? ` ${prefCount()}` : "";
  bind();
  try {
    await load();
    if (typeof loadTriage === "function") await loadTriage();
    if (typeof loadSignals === "function") await loadSignals();
    render(); renderFoot();
    const h = parseHash();
    if (h.key === "item" && h.p.get("id")) openDetail(h.p.get("id"));
  } catch (e) {
    $("grid").innerHTML = `<div class="empty">載入失敗：${esc(e.message)}</div>`;
    $("updated").textContent = "無法載入資料";
  }
})();
