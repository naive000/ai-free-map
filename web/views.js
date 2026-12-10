"use strict";
/* 分流收件匣 + 供應商名錄。依賴 app.js 的全域：ITEMS、TODAY、S、$、esc、daysBetween、plusDays、
   isNew、isGoneToday、openDetail、render、CATS。 */

const CAT_LABEL = Object.fromEntries(CATS.map((c) => [c.key, c.label]));
const DEC_LABEL = { take: "收下", skip: "略過", later: "明天再看", done: "已領取／報名" };
let UNDO = null;   // 最近一次分流決定，可按 u 或 toast 的「復原」撤回
const TR = { dec: {}, folder: null, cat: "all", q: "", sel: null, reading: false, shown: 150 };
const TD = { open: {} };
const DR = { prov: null, cat: "all", q: "", reading: false };

async function loadTriage() {
  if (STATIC) { TR.dec = store.get("triage", {}); return; }   // 唯讀版：分流只存在這個瀏覽器
  try { TR.dec = await (await fetch("/api/triage", { cache: "no-store" })).json(); } catch { TR.dec = {}; }
}

/* ---------- 共用 ---------- */
const isLive = (it) => it.status === "active" && it.review?.status !== "broken" && prefOK(it);
const dLeft = (it) => (it.claim_deadline ? daysBetween(TODAY, it.claim_deadline) : null);
function decOf(it) {
  const d = TR.dec[it.id];
  if (!d) return null;
  if (d.decision === "later" && d.until && d.until <= localDay()) return null;   // 本機日期到了就回收件匣（資料延遲也不受影響）
  return d.decision;
}
function dlShort(it) {
  if (it.status === "gone") return "已消失";
  const n = dLeft(it);
  if (n === null) return it.category === "hackathon" ? "" : "無截止";
  if (n < 0) return "已截止";
  if (n === 0) return "今天截止";
  return `剩 ${n} 天`;
}
function dlCls(it) {
  const n = dLeft(it);
  if (it.status !== "active") return "dlx past";
  if (n === null) return "dlx";
  return n <= 1 ? "dl0" : n <= 7 ? "dl7" : "dlx";
}
function worth(it) { return (it.category === "hackathon" || it.category === "startup" ? it.prize_usd : it.score) ?? -1; }
function byUrgency(a, b) {
  const da = dLeft(a), db = dLeft(b);
  return (da ?? 9999) - (db ?? 9999) || worth(b) - worth(a) || a.title.localeCompare(b.title);
}
function matchQ(it, q) {
  const ws = q.trim().toLowerCase().split(/\s+/).filter(Boolean);   // _hay 含原標題、title_zh、summary_zh
  return !ws.length || ws.every((w) => it._hay.includes(w));
}
function catChips(cur, act) {
  return `<div class="chips">${["all", ...CATS.map((c) => c.key)].map((c) =>
    `<button type="button" class="chip ${cur === c ? "on" : ""}" data-act="${act}" data-v="${c}">${c === "all" ? "全部" : CAT_LABEL[c]}</button>`).join("")}</div>`;
}
function toast(msg, undoable = false) {
  const t = $("toast");
  t.innerHTML = esc(msg) + (undoable ? ` <button type="button" class="undo" data-undo>復原 <kbd>u</kbd></button>` : "");
  t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => { t.hidden = true; }, undoable ? 5000 : 1800);
}
const narrow = () => window.matchMedia("(max-width: 760px)").matches;

function renderView(view) {
  const root = $("viewRoot");
  root.className = "view-root v-" + view;
  root.innerHTML = view === "today" ? todayHTML() : view === "ask" ? askHTML() : view === "news" ? newsHTML() : view === "inbox" ? inboxHTML() : view === "dir" ? dirHTML() : "";
  if (view === "inbox") root.querySelector(".rw.on")?.scrollIntoView({ block: "nearest" });
}

/* ---------- AI 動態（signals.py → data/signals.json） ---------- */
let SIG = { items: [], sources: [] };
const NW = { kind: "all", shown: 60 };
async function loadSignals() {
  try { const r = await fetch(API.signals, { cache: "no-store" }); if (r.ok) SIG = await r.json(); } catch { /* 沒有動態也能用 */ }
  SIG.items = SIG.items || []; SIG.sources = SIG.sources || [];
}
const KIND = {
  free_added: ["免費模型上架", "free"], free_removed: ["免費模型下架", "gone"], price_drop: ["降價", "price"],
  model_new: ["新模型", "model"], expiring: ["即將下架", "warn"], official: ["官方公告", "official"],
  trending: ["熱門模型", "trend"], community: ["社群熱議", "community"], page_change: ["方案頁變動", "price"],
};
const SRC_LABEL = { openrouter: "OpenRouter", anthropic: "Anthropic", openai: "OpenAI", hf: "Hugging Face", hn: "Hacker News", pages: "大廠方案頁" };
const srcName = (s) => SRC_LABEL[s] || (s || "").replace(/^olshansk:/, "").replace(/_/g, " ");
function sigRow(s) {
  const k = KIND[s.kind] || [s.kind, "x"];
  const d = (s.published_at || s.date || "").slice(5).replace("-", "/");
  return `<a class="sg" href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener">
    <span class="kd k-${k[1]}">${esc(k[0])}</span><span class="tt">${esc(s.title)}</span><span class="dd">${esc(d)}</span>
    <span class="sub">${esc(srcName(s.source))}${s.summary ? " · " + esc(s.summary) : ""}</span></a>`;
}
const sigSince = () => SIG.items.filter((s) => s.date > BASE).sort((a, b) => (b.score || 0) - (a.score || 0));

function newsHTML() {
  const kinds = Object.keys(KIND).filter((k) => SIG.items.some((s) => s.kind === k));
  const list = SIG.items.filter((s) => NW.kind === "all" || s.kind === NW.kind);
  const shown = list.slice(0, NW.shown);
  const byDate = {};
  for (const s of shown) (byDate[s.date] ||= []).push(s);
  const st = SIG.sources.map((s) => `<span class="${s.status === "ok" ? "ok" : s.status === "stale" ? "stale" : "bad"}" title="${esc(s.error || "")}">● ${esc(srcName(s.name))}${s.status === "ok" ? " " + (s.count ?? "") : s.status === "stale" ? " 久未更新" : " 失敗"}</span>`).join("");
  return `<div class="td-hero"><div><h2>AI 動態</h2><p>新模型、降價、免費模型上下架、官方公告、熱門模型、社群熱議；保留 30 天</p></div></div>
    <div class="chips"><button type="button" class="chip ${NW.kind === "all" ? "on" : ""}" data-act="nw-kind" data-v="all">全部 ${SIG.items.length}</button>${kinds.map((k) =>
      `<button type="button" class="chip ${NW.kind === k ? "on" : ""}" data-act="nw-kind" data-v="${k}">${KIND[k][0]} ${SIG.items.filter((s) => s.kind === k).length}</button>`).join("")}</div>
    ${SIG.missing || !SIG.items.length ? `<div class="td-note">還沒有動態資料：每天 07:30 由 GitHub Actions 跑 <code>signals.py</code> 產生。</div>` : ""}
    ${Object.entries(byDate).map(([d, a]) => `<section class="td-sec"><header><h3>${esc(d.slice(5).replace("-", "/"))}${d === TODAY ? "（今天）" : ""}<em>${a.length}</em></h3></header>
      <div class="tl-list">${a.map(sigRow).join("")}</div></section>`).join("")}
    ${list.length > shown.length ? `<button type="button" class="btn" data-act="nw-more">再顯示 60 則（共 ${list.length}）</button>` : ""}
    <p class="td-foot srcrow">${st}</p>`;
}

/* ---------- 問一句（把一句話拆成篩選條件，答案先講結論） ---------- */
const AK = { text: null, off: {}, cat: "all", shown: 30 };
const AK_SUG = ["7 天內截止 免綁卡 的免費額度", "獎金超過 10k 的線上黑客松", "AA 分數最高的", "中國平台 簽到", "新創 獎金最大",
  "新出現的", "已驗證 的 API 額度", "本週 折扣", "補助與就業"];
const fmtUsd = (v) => "$" + (v >= 1e6 ? +(v / 1e6).toFixed(1) + "M" : v >= 1e3 ? +(v / 1e3).toFixed(1) + "K" : v);

function parseAsk(s) {
  const toks = [];
  let rest = " " + s + " ";
  const take = (re, tok) => {
    const m = rest.match(re);
    if (!m) return false;
    rest = rest.replace(re, " ");
    toks.push(typeof tok === "function" ? tok(m) : tok);
    return true;
  };
  const dueOK = /截止|到期|deadline/i.test(s) || !/新的|新出現|新出现|新增/.test(s);   // 「今天新增的」是問新出現，不是問截止
  dueOK && (take(/今天|今日|今晚/, { k: "due", v: 0, l: "今天截止" }) || take(/明天/, { k: "due", v: 1, l: "明天前截止" })
    || take(/本週|這週|这周|一週|一周|7\s*天|七天/, { k: "due", v: 7, l: "7 天內截止" })
    || take(/本月|這個月|30\s*天|一個月/, { k: "due", v: 30, l: "30 天內截止" }));
  if (!dueOK) rest = rest.replace(/今天|今日|本週|這週/g, " ");
  take(/中國平台|簽到|签到|積分|积分/, { k: "cat", v: "checkin", l: "分類＝中國平台積分" })
    || take(/黑客松|hackathon|比賽|比赛|賞金|bounty/i, { k: "cat", v: "hackathon", l: "分類＝黑客松" })
    || take(/新創|新创|startup|雲端方案/i, { k: "cat", v: "startup", l: "分類＝新創雲端" })
    || take(/補助|补助|grant|資助|經費|就業|就业|職缺|职缺|培訓|培训|實習|实习|找工作|工作機會|工作机会|求職|求职/i, { k: "cat", v: "grant", l: "分類＝補助與就業" })
    || take(/折扣|優惠|优惠|deal|黑五/i, { k: "cat", v: "deal", l: "分類＝折扣" })
    || take(/免費額度|額度|额度|credit|\bapi\b/i, { k: "cat", v: "credit", l: "分類＝免費額度" });
  take(/免綁卡|免信用卡|不綁卡|不用卡|免卡|no\s*card/i, { k: "nocard", l: "標明免信用卡" });
  take(/線上|线上|online|遠端/i, { k: "mode", v: "online", l: "線上" }) || take(/線下|线下|實體|offline/i, { k: "mode", v: "offline", l: "線下" });
  take(/印度|india/i, { k: "region", v: "india", l: "地區＝印度（含全球）" }) || take(/美國|美国/, { k: "region", v: "us", l: "地區＝美國（含全球）" })
    || take(/台灣|臺灣|台湾/, { k: "region", v: "taiwan", l: "地區＝台灣（含全球）" }) || take(/中國|中国/, { k: "region", v: "china", l: "地區＝中國（含全球）" })
    || take(/歐洲|欧洲|europe/i, { k: "region", v: "europe", l: "地區＝歐洲（含英國、全球）" })
    || take(/亞洲|亚洲|日本|韓國|韩国|japan|korea/i, { k: "region", v: "asia", l: "地區＝亞洲（含印度、全球）" });
  // 金額：要有「獎金／超過／$／k／萬／美元／以上」其中一個，避免把 GPT-5 的 5 當成金額
  const mm = rest.match(/(獎金|奖金|價值)?\s*(超過|大於|至少|>=?|≥)?\s*(\$)?\s*(\d+(?:\.\d+)?)\s*(k|K|萬|万|千|m|M)?\s*(美元|美金|USD|usd)?\s*(以上)?/);
  if (mm && (mm[1] || mm[2] || mm[3] || mm[5] || mm[6] || mm[7])) {
    const v = +mm[4] * ({ k: 1e3, K: 1e3, 千: 1e3, 萬: 1e4, 万: 1e4, m: 1e6, M: 1e6 }[mm[5]] || 1);
    rest = rest.replace(mm[0], " ");
    toks.push({ k: "min", v, l: `獎金／額度 ≥ ${fmtUsd(v)}` });
  }
  take(/AA|分數|分数|評分|模型最強/i, { k: "sort", v: "score", l: "依 AA 分數排序" })
    || take(/最大|最高|最多|最值錢/, { k: "sort", v: "worth", l: "依獎金／評分排序" });
  take(/新的|新出現|新出现|新增/, { k: "new", l: `${sinceLabel()}新出現` });
  take(/已驗證|已验证|可信|驗證過/, { k: "ver", l: "只看覆核有效" });
  const STOP = /截止|到期|免費|免费|項目|东西|東西|資源|看看|全部|所有|獎金|奖金/g;
  const words = rest.replace(STOP, " ").replace(/[的有哪些什麼什么嗎吗呢？?，,。給我找列出可以要和跟與还還]/g, " ")
    .trim().split(/\s+/).filter((w) => w.length > 1);
  if (words.length) toks.push({ k: "q", v: words.join(" "), l: `關鍵字「${words.join(" ")}」` });
  return toks;
}

function askResults() {
  const toks = parseAsk(AK.text || "").filter((t) => !AK.off[t.l]);
  let xs = ITEMS.filter((it) => isLive(it) && decOf(it) !== "skip");
  let sortHow = "urgency";
  for (const t of toks) {
    if (t.k === "due") xs = xs.filter((it) => { const n = dLeft(it); return n !== null && n >= 0 && n <= t.v; });
    else if (t.k === "cat") xs = xs.filter((it) => it.category === t.v);
    else if (t.k === "nocard") xs = xs.filter((it) => it.requires_card === false);
    else if (t.k === "mode") xs = xs.filter((it) => it.mode === t.v);
    else if (t.k === "region") xs = xs.filter((it) => regionHit(it, t.v) || (it.region || []).includes("global"));
    else if (t.k === "min") xs = xs.filter((it) => (it.prize_usd || 0) >= t.v);
    else if (t.k === "new") xs = xs.filter(isNew);
    else if (t.k === "ver") xs = xs.filter((it) => it.review?.status === "verified");
    else if (t.k === "q") xs = xs.filter((it) => matchQ(it, t.v));
    else if (t.k === "sort") sortHow = t.v;
  }
  const cats = new Set(xs.map((it) => it.category));
  if (AK.cat !== "all") xs = xs.filter((it) => it.category === AK.cat);
  xs.sort(sortHow === "score" ? (a, b) => (b.score ?? -1) - (a.score ?? -1) || byUrgency(a, b)
    : sortHow === "worth" ? (a, b) => worth(b) - worth(a) || byUrgency(a, b) : byUrgency);
  return { toks, xs, cats };
}

function askHTML() {
  if (AK.text === null) AK.text = parseHash().key === "ask" ? parseHash().p.get("q") || "" : "";
  const { toks, xs, cats } = askResults();
  const top = xs[0];
  const ds = xs.map(dLeft).filter((n) => n !== null && n >= 0);
  const soon = ds.length ? Math.min(...ds) : null;
  const newTok = toks.some((t) => t.k === "new") && !DIFF_READY;
  const ans = !xs.length
    ? `沒有符合的項目。${newTok ? "今天是首次建立日，還沒有「新出現」可以比較。" : "試著按 × 拿掉一個條件，或換個說法。"}`
    : `${toks.length ? "" : "還沒有條件，先列出全部有效項目。"}找到 <b>${xs.length}</b> 筆。最值得先看的是「${esc(titleOf(top))}」${top.value ? `（${esc(top.value.length > 40 ? top.value.slice(0, 40) + "…" : top.value)}）` : ""}。`
      + (soon !== null ? `最快的${soon === 0 ? "今天" : ` ${soon} 天後`}截止。` : "這些都沒有截止日。");
  const shown = xs.slice(0, AK.shown);
  return `<div class="aq">
    <h2>想領什麼？</h2>
    <form class="ask-box" id="akForm" role="search"><label class="vh" for="akIn">用一句話描述想找的資源</label>
      <input id="akIn" type="text" value="${esc(AK.text)}" placeholder="例如：獎金超過 10k 的線上黑客松" autocomplete="off" enterkeyhint="search">
      <button type="submit" class="btn primary">問</button></form>
    <div class="ask-sug" aria-label="範例問句">${AK_SUG.map((s) => `<button type="button" data-act="ak-sug" data-v="${esc(s)}">${esc(s)}</button>`).join("")}</div>
    <div class="ask-parse">解讀為：${toks.length ? toks.map((t) => `<span class="tok">${esc(t.l)}<button type="button" data-act="ak-drop" data-v="${esc(t.l)}" aria-label="移除條件：${esc(t.l)}">×</button></span>`).join("")
      : "<span class=\"sm\">（沒有條件）</span>"}${Object.keys(AK.off).length ? `<button type="button" class="linkbtn" data-act="ak-restore">還原拿掉的條件</button>` : ""}</div>
    <p class="ask-ans" aria-live="polite">${ans}</p>
    ${cats.size > 1 || AK.cat !== "all" ? `<div class="chips">${["all", ...CATS.map((c) => c.key).filter((c) => cats.has(c) || c === AK.cat)].map((c) =>
      `<button type="button" class="chip ${AK.cat === c ? "on" : ""}" data-act="ak-cat" data-v="${c}">${c === "all" ? "不限分類" : CAT_LABEL[c]}</button>`).join("")}</div>` : ""}
    <div class="tl-list ask-rs">${shown.map((it) => tdRow(it)).join("")}</div>
    ${xs.length > shown.length ? `<button type="button" class="btn" data-act="ak-more">再顯示 30 筆（共 ${xs.length}）</button>` : ""}
  </div>`;
}

function askSet(text) {
  AK.text = text; AK.off = {}; AK.cat = "all"; AK.shown = 30;
  history.replaceState(null, "", "#ask" + (text.trim() ? "?q=" + encodeURIComponent(text.trim()) : ""));
}
function askFromHash(p) { AK.text = p.get("q") || ""; AK.off = {}; AK.cat = "all"; AK.shown = 30; }
document.addEventListener("submit", (e) => {
  if (e.target.id !== "akForm") return;
  e.preventDefault();
  askSet($("akIn").value);
  render();
  $("akIn")?.focus();
});

/* ---------- 今天（每日首頁） ---------- */
const soonKey = (it) => KEY_CATS.has(it.category) && dLeft(it) !== null && dLeft(it) >= 0 && dLeft(it) <= 7;

function tdRow(it, showTw = false) {
  const d = decOf(it);
  return `<button type="button" class="tl" data-act="detail" data-id="${esc(it.id)}">
    <span class="cdot c-${it.category}" title="${CAT_LABEL[it.category]}"></span>
    <span class="tt">${esc(titleOf(it))}</span>
    <span class="dd ${dlCls(it)}">${dlShort(it)}</span>
    <span class="sub">${esc(it.provider)}${valText(it) ? " · " + esc(valText(it)) : ""}${showTw ? ` · <i class="tw-txt tw-${twOf(it)}">${TW_LABEL[twOf(it)]}</i>` : ""}${d ? ` · <b>${DEC_LABEL[d]}</b>` : ""}</span>
  </button>`;
}

function tdSection(key, title, hint, list, folder, limit = 8, rowFn = (it) => tdRow(it)) {
  if (!list.length) return "";
  const open = TD.open[key], shown = open ? list : list.slice(0, limit);
  return `<section class="td-sec" data-sec="${key}">
    <header><h3>${title}<em>${list.length}</em></h3>${hint ? `<span class="hint">${hint}</span>` : ""}
      ${folder ? `<button type="button" class="linkbtn" data-act="td-inbox" data-v="${folder}">到收件匣處理 →</button>` : ""}</header>
    <div class="tl-list">${shown.map((it) => rowFn(it)).join("")}</div>
    ${list.length > limit ? `<button type="button" class="linkbtn more" data-act="td-more" data-v="${key}">${open ? "收合" : `顯示全部 ${list.length} 筆`}</button>` : ""}
  </section>`;
}

function sigBlock() {
  if (!SIG.items.length) return "";
  const a = sigSince(), open = TD.open.sig, shown = open ? a : a.slice(0, 8);
  return `<section class="td-sec" data-sec="sig"><header><h3>AI 動態<em>${a.length}</em></h3><span class="hint">新模型、降價、免費模型、官方公告</span>
      <button type="button" class="linkbtn" data-act="td-news">看全部動態 →</button></header>
    ${a.length ? `<div class="tl-list">${shown.map(sigRow).join("")}</div>` : `<p class="sm">自上次之後沒有新動態。</p>`}
    ${a.length > 8 ? `<button type="button" class="linkbtn more" data-act="td-more" data-v="sig">${open ? "收合" : `顯示全部 ${a.length} 則`}</button>` : ""}
  </section>`;
}

/* 今日精選：照 meta.featured 的順序，套用隱藏規則（isLive：有效、非失效、非台灣不可、偏好）與略過／已領取分流；限學生的前端再擋一次 */
function featuredList() {
  const by = new Map(ITEMS.map((it) => [it.id, it]));
  return (DATA.meta.featured || []).map((id) => by.get(id))
    .filter((it) => it && isLive(it) && !it.student_only && !["skip", "done"].includes(decOf(it)))
    .slice(0, 12);
}

function todayHTML() {
  const live = (it) => isLive(it) && decOf(it) !== "skip";
  const added = ITEMS.filter((it) => live(it) && isNew(it)).sort(byUrgency);
  const gone = STATIC ? [] : ITEMS.filter((it) => isGoneToday(it) && prefOK(it));   // 公開檔沒有消失紀錄：唯讀版不列
  const soon = ITEMS.filter((it) => live(it) && soonKey(it) && decOf(it) !== "take").sort(byUrgency);
  const mine = ITEMS.filter((it) => decOf(it) === "take").sort(byUrgency);
  const mineSoon = mine.filter((it) => it.status !== "active" || (dLeft(it) !== null && dLeft(it) <= 7));
  const later = ITEMS.filter((it) => TR.dec[it.id]?.decision === "later" && !decOf(it) && live(it)).length;
  const dealSoon = ITEMS.filter((it) => live(it) && it.category === "deal" && dLeft(it) !== null && dLeft(it) >= 0 && dLeft(it) <= 7).length;
  const since = BASE === plusDays(TODAY, -1) ? "昨天" : BASE.slice(5).replace("-", "/");
  const byCat = CATS.map((c) => [c, added.filter((it) => it.category === c.key)]).filter(([, a]) => a.length);
  const pill = (n, label, cls = "") => `<span class="td-pill ${cls}"><b>${n}</b>${label}</span>`;
  const note = DIFF_READY ? "" : `<div class="td-note"><b>今天是首次建立資料。</b>所有項目都是第一次出現，所以先不列「新增」。
      每天 07:30 自動更新後，這裡會列出從你上次打開到現在的新增與消失。</div>`;
  const newBlock = !DIFF_READY ? "" : added.length
    ? `<section class="td-sec" data-sec="new"><header><h3>新出現<em>${added.length}</em></h3><span class="hint">自 ${esc(since)} 之後</span>
        <button type="button" class="linkbtn" data-act="td-inbox" data-v="new">到收件匣處理 →</button></header>
        ${byCat.map(([c, a]) => `<h4 class="td-cat"><span class="cdot c-${c.key}"></span>${c.label}<em>${a.length}</em></h4>
          <div class="tl-list">${(TD.open["new-" + c.key] ? a : a.slice(0, 6)).map((it) => tdRow(it)).join("")}</div>
          ${a.length > 6 ? `<button type="button" class="linkbtn more" data-act="td-more" data-v="new-${c.key}">${TD.open["new-" + c.key] ? "收合" : `顯示全部 ${a.length} 筆`}</button>` : ""}`).join("")}
      </section>`
    : `<section class="td-sec"><header><h3>新出現<em>0</em></h3><span class="hint">自 ${esc(since)} 之後沒有新項目</span></header></section>`;
  return `<div class="td-hero">
      <div><h2>今天 ${esc(localDay().slice(5).replace("-", "/"))}</h2>
        <p>${DIFF_READY ? `從你上次看到的資料（${esc(since)}）到現在的變化` : "第一次使用：先看即將截止的項目"}</p></div>
      <div class="td-pills">${pill(DIFF_READY ? added.length : "—", "新出現", "new")}${STATIC ? "" : pill(gone.length, "消失")}${pill(soon.length, "7 天內截止", "soon")}${pill(mine.length, "我收下")}${SIG.items.length ? pill(sigSince().length, "AI 動態") : ""}${later ? pill(later, "明天再看回來了") : ""}</div>
    </div>
    ${note}
    ${tdSection("featured", "今日精選", "自動挑選：新、快截止、金額高、台灣能拿", featuredList(), null, 12, (it) => tdRow(it, true))}
    ${tdSection("mine", "我收下、快到期", "收下的項目 7 天內截止或已失效", mineSoon, "take")}
    ${newBlock}
    ${sigBlock()}
    ${tdSection("soon", "即將截止", "免費額度、新創、黑客松、補助與就業，7 天內", soon, "week")}
    ${STATIC ? "" : tdSection("gone", "從來源消失", "可能已結束或被下架", gone, "gone", 5)}
    ${dealSoon ? `<p class="td-foot">另有 <b>${dealSoon}</b> 筆付費折扣 7 天內到期（多為限時促銷），在<button type="button" class="linkbtn" data-act="td-cards" data-v="deal">折扣分頁</button>看。</p>` : ""}`;
}

/* ---------- 分流收件匣 ---------- */
const FOLDERS = [
  ["due", "今天截止", (it) => isLive(it) && !decOf(it) && dLeft(it) === 0],
  ["week", "7 天內截止", (it) => isLive(it) && !decOf(it) && dLeft(it) !== null && dLeft(it) >= 0 && dLeft(it) <= 7],
  ["new", "新出現", (it) => isLive(it) && !decOf(it) && isNew(it)],
  ["gone", "消失", (it) => isGoneToday(it) && prefOK(it)],
  ["inbox", "全部待決定", (it) => isLive(it) && !decOf(it)],
  ["take", "我的待辦", (it) => decOf(it) === "take"],
  ["done", "已領取／報名", (it) => decOf(it) === "done"],
  ["later", "明天再看", (it) => decOf(it) === "later"],
  ["skip", "已略過", (it) => decOf(it) === "skip"],
].filter((f) => !(STATIC && f[0] === "gone"));   // 公開檔沒有消失紀錄：唯讀版不列「消失」資料夾
const FOLDERS_TODAY_N = STATIC ? 3 : 4;            // 「今天」群組有幾個資料夾（due、week、new、gone）

function inboxRows() {
  if (!TR.folder) {   // 預設：有新出現就先看新的，否則今天截止，再否則 7 天內
    TR.folder = ["new", "due", "week"].find((k) => ITEMS.some(FOLDERS.find((f) => f[0] === k)[2])) || "inbox";
  }
  const f = FOLDERS.find((x) => x[0] === TR.folder) || FOLDERS[1];
  return ITEMS.filter((it) => (TR.cat === "all" || it.category === TR.cat) && f[2](it) && matchQ(it, TR.q)).sort(byUrgency);
}

function inboxHTML() {
  const rows = inboxRows();
  if (!TR.sel || !rows.some((r) => r.id === TR.sel)) TR.sel = rows[0]?.id || null;
  const sel = ITEMS.find((x) => x.id === TR.sel);
  const pool = ITEMS.filter((it) => isLive(it) && dLeft(it) !== null && dLeft(it) >= 0 && dLeft(it) <= 7 && (TR.cat === "all" || it.category === TR.cat));
  const done = pool.filter((it) => decOf(it)).length;
  const nTake = ITEMS.filter((it) => decOf(it) === "take").length;
  const cnt = (f) => ITEMS.filter((it) => (TR.cat === "all" || it.category === TR.cat) && f[2](it)).length;
  const fb = (f) => `<button type="button" class="fd ${TR.folder === f[0] ? "on" : ""}" data-act="tr-folder" data-v="${f[0]}"><span>${f[1]}</span><em>${cnt(f)}</em></button>`;
  const shown = rows.slice(0, TR.shown);
  const pct = pool.length ? Math.round((done / pool.length) * 100) : 100;
  return `<div class="ib-bar">
      <div class="ib-prog"><span>7 天內截止 <b>${pool.length}</b> 筆・已決定 <b>${done}</b>・收下 <b>${nTake}</b></span>
        <span class="track" aria-hidden="true"><i style="width:${pct}%"></i></span></div>
      <span class="keys">鍵盤 <kbd>j</kbd><kbd>k</kbd> 上下 · <kbd>y</kbd> 收下 · <kbd>n</kbd> 略過 · <kbd>l</kbd> 明天 · <kbd>d</kbd> 已領取 · <kbd>u</kbd> 復原 · <kbd>o</kbd> 開官網 · <kbd>Enter</kbd> 詳情</span>
    </div>
    ${catChips(TR.cat, "tr-cat")}
    <div class="ib ${TR.reading ? "reading" : ""}">
      <nav class="ib-fold" aria-label="資料夾"><h4>今天</h4>${FOLDERS.slice(0, FOLDERS_TODAY_N).map(fb).join("")}<h4>處理</h4>${FOLDERS.slice(FOLDERS_TODAY_N).map(fb).join("")}</nav>
      <div class="ib-list">
        <div class="ib-ctl"><input type="search" id="trQ" placeholder="在這個資料夾搜尋…" value="${esc(TR.q)}" autocomplete="off"></div>
        <div class="ib-rows" role="listbox" aria-label="${esc((FOLDERS.find((f) => f[0] === TR.folder) || [])[1] || "")}">
          ${shown.map((it) => {
            const d = decOf(it);
            return `<button type="button" class="rw ${it.id === TR.sel ? "on" : ""} ${d ? "dec" : ""}" role="option" aria-selected="${it.id === TR.sel}" data-act="tr-sel" data-id="${esc(it.id)}">
              <span class="cdot c-${it.category}" title="${CAT_LABEL[it.category]}"></span>
              <span class="tt">${esc(titleOf(it))}</span>
              <span class="dd ${dlCls(it)}">${dlShort(it)}</span>
              <span class="sub">${esc(it.provider)}${valText(it) ? " · " + esc(valText(it)) : ""}</span>
              ${d ? `<span class="tag">${DEC_LABEL[d]}</span>` : ""}
            </button>`;
          }).join("") || `<div class="empty">這個資料夾清空了 🎉</div>`}
          ${rows.length > shown.length ? `<button type="button" class="btn more-rows" data-act="tr-more">再顯示 ${Math.min(150, rows.length - shown.length)} 筆（共 ${rows.length}）</button>` : ""}
        </div>
      </div>
      <div class="ib-read">${sel ? readPane(sel) : `<div class="empty">左邊選一筆</div>`}</div>
    </div>`;
}

function readPane(it) {
  const d = decOf(it);
  const facts = [
    [it.category === "hackathon" ? "報名截止" : "領取截止", it.claim_deadline ? `${it.claim_deadline}（${dlShort(it)}）` : (it.category === "hackathon" ? null : "無截止日")],
    ["分類", CAT_LABEL[it.category]],
    ["形式", it.mode && { online: "線上", offline: "線下", hybrid: "混合" }[it.mode]],
    ["地點", it.location],
    ["台灣可否", `${TW_LABEL[twOf(it)]}${it.ai ? `（${AI_NOTE}）` : ""}`],
    ["資格", it.eligibility],
    ["信用卡", it.requires_card == null ? null : it.requires_card ? "需要" : "不需要"],
    ["AA 評分", it.score != null ? it.score.toFixed(1) : null],
    ["來源", it.sources.map((s) => s.name).join("、")],
    ["覆核", STATIC ? "線上版不提供" : { verified: "有效", pending: "待確認", stale: "資訊過時", broken: "失效" }[it.review?.status || "pending"] + (it.review?.note ? "：" + it.review.note : "")],
  ].filter(([, v]) => v);
  return `<button type="button" class="btn back" data-act="tr-back">← 回清單</button>
    <div class="acts">
      <button type="button" class="take ${d === "take" ? "on" : ""}" data-act="tr-dec" data-v="take">收下<kbd>y</kbd></button>
      <button type="button" class="${d === "later" ? "on" : ""}" data-act="tr-dec" data-v="later">明天再看<kbd>l</kbd></button>
      <button type="button" class="${d === "skip" ? "on" : ""}" data-act="tr-dec" data-v="skip">略過<kbd>n</kbd></button>
      <button type="button" class="done ${d === "done" ? "on" : ""}" data-act="tr-dec" data-v="done">已領取／報名<kbd>d</kbd></button>
    </div>
    ${d ? `<button type="button" class="linkbtn" data-act="tr-dec" data-v="">撤銷決定（${DEC_LABEL[d]}）</button>` : ""}
    <p class="rp-prov">${esc(it.provider)} · ${CAT_LABEL[it.category]}</p>
    <h2 class="rp-title">${esc(titleOf(it))}</h2>
    ${origTitleOf(it) ? `<p class="rp-orig">原文標題：${esc(it.title)}</p>` : ""}
    ${summaryOf(it) ? `<p class="rp-sum">${esc(summaryOf(it))}</p>` : ""}
    ${valText(it) ? `<p class="rp-value">${esc(valText(it))}</p>` : ""}
    <dl class="facts">${facts.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
    ${it.description ? `<p class="desc">${esc(it.description)}</p>` : ""}
    <div class="rp-go"><a class="btn primary" href="${esc(safeUrl(it.url))}" target="_blank" rel="noopener">前往官方頁面 ↗</a>
      <button type="button" class="btn" data-act="detail" data-id="${esc(it.id)}">完整詳情／覆核</button></div>`;
}

async function triageDecide(decision) {
  const it = ITEMS.find((x) => x.id === TR.sel);
  if (!it) return;
  const before = inboxRows().map((r) => r.id);
  const prev = TR.dec[it.id];
  const until = decision === "later" ? plusDays(localDay(), 1) : null;
  if (decision) TR.dec[it.id] = { decision, until, at: new Date().toISOString() };
  else delete TR.dec[it.id];
  // 下一筆：原清單中這筆之後、仍未決定的第一筆
  const i = before.indexOf(it.id);
  const next = before.slice(i + 1).find((id) => !decOf(ITEMS.find((x) => x.id === id))) ||
               before.find((id) => id !== it.id && !decOf(ITEMS.find((x) => x.id === id)));
  if (decision && !["take", "later", "skip", "done"].includes(TR.folder)) TR.sel = next || null;
  if (narrow() && decision) TR.reading = !!TR.sel;
  render();
  UNDO = { id: it.id, prev: prev || null };
  toast(decision ? `${DEC_LABEL[decision]}：${titleOf(it).slice(0, 28)}` : "已撤銷", true);
  try {
    await postTriage(it.id, decision ? TR.dec[it.id] : null);
  } catch (e) {
    if (prev) TR.dec[it.id] = prev; else delete TR.dec[it.id];
    render();
    toast("儲存失敗：" + e.message);
  }
}

async function postTriage(id, rec) {
  if (STATIC) { store.set("triage", TR.dec); return; }   // TR.dec 已先更新
  const r = await fetch("/api/triage", {
    method: "POST", headers: { "Content-Type": "application/json", "X-AIIntel": "1" },
    body: JSON.stringify({ id, decision: rec?.decision || null, until: rec?.until || null }),
  });
  if (!r.ok) throw new Error((await r.json()).error || r.statusText);
}

async function triageUndo() {
  if (!UNDO) return;
  const { id, prev } = UNDO;
  UNDO = null;
  const cur = TR.dec[id];
  if (prev) TR.dec[id] = prev; else delete TR.dec[id];
  if (S.view === "inbox") TR.sel = id;
  render();
  toast("已復原");
  try { await postTriage(id, prev); } catch (e) {
    if (cur) TR.dec[id] = cur; else delete TR.dec[id];
    render(); toast("復原失敗：" + e.message);
  }
}
$("toast").addEventListener("click", (e) => { if (e.target.closest("[data-undo]")) triageUndo(); });

/* 只更新選取狀態與閱讀窗格，保留清單捲動位置與焦點 */
function inboxSelect(id) {
  const root = $("viewRoot");
  const it = ITEMS.find((x) => x.id === id);
  if (!it) return;
  TR.sel = id;
  let row = null;
  root.querySelectorAll(".rw").forEach((r) => {
    const on = r.dataset.id === id;
    r.classList.toggle("on", on); r.setAttribute("aria-selected", String(on));
    if (on) row = r;
  });
  const rp = root.querySelector(".ib-read");
  if (rp) rp.innerHTML = readPane(it);
  row?.scrollIntoView({ block: "nearest" });
  row?.focus({ preventScroll: true });
}

/* ---------- 供應商名錄 ---------- */
function letterOf(name) {
  const c = (name.replace(/^[^\p{L}\p{N}]+/u, "")[0] || "?").toUpperCase();
  return /[A-Z]/.test(c) ? c : /[0-9]/.test(c) ? "#" : "中";
}
function monoColor(n) { let h = 0; for (const ch of n) h = (h * 31 + ch.charCodeAt(0)) >>> 0; return `hsl(${h % 360} 42% 40%)`; }
function initials(n) {
  const w = n.replace(/^[^\p{L}\p{N}]+/u, "").split(/[\s\-_.]+/).filter(Boolean);
  const a = [...(w[0] || "?")][0], b = w[1] ? [...w[1]][0] : "";
  return (a + (/[A-Za-z]/.test(a) ? b : "")).toUpperCase();
}
function providers() {
  const map = new Map();
  for (const it of ITEMS) {
    if (!isLive(it)) continue;
    if (DR.cat !== "all" && it.category !== DR.cat) continue;
    const pk = it.provider_key || it.provider;   // 公開版不帶 provider_key，改用提供者顯示名分組
    let g = map.get(pk);
    if (!g) { g = { key: pk, names: {}, items: [] }; map.set(pk, g); }
    g.names[it.provider] = (g.names[it.provider] || 0) + 1;
    g.items.push(it);
  }
  const q = DR.q.trim().toLowerCase();
  const out = [];
  for (const g of map.values()) {
    g.name = Object.entries(g.names).sort((a, b) => b[1] - a[1] || a[0].length - b[0].length)[0][0];
    if (q && !g.name.toLowerCase().includes(q) && !g.items.some((it) => matchQ(it, q))) continue;
    g.L = letterOf(g.name);
    g.cats = [...new Set(g.items.map((it) => it.category))];
    const ds = g.items.map(dLeft).filter((d) => d !== null && d >= 0);
    g.soon = ds.length ? Math.min(...ds) : null;
    g.items.sort(byUrgency);
    out.push(g);
  }
  const rank = (L) => (L === "#" ? "0" : L === "中" ? "~" : L);
  for (const g of out) g.hit = q ? (g.name.toLowerCase().includes(q) || g.key.includes(q.replace(/\s+/g, ""))) : false;
  // 搜尋時：公司名稱符合的排前面，只在描述裡提到的排後面
  return out.sort((a, b) => (b.hit - a.hit) || rank(a.L).localeCompare(rank(b.L)) || a.name.localeCompare(b.name, "zh-Hant"));
}

function dirHTML() {
  const provs = providers();
  if (!DR.prov || !provs.some((p) => p.key === DR.prov)) {
    DR.prov = (DR.q.trim() ? provs[0] : provs.slice().sort((a, b) => b.items.length - a.items.length)[0] || {})?.key || null;
  }
  const nHit = provs.filter((p) => p.hit).length;
  const P = provs.find((p) => p.key === DR.prov);
  const letters = ["#", ..."ABCDEFGHIJKLMNOPQRSTUVWXYZ", "中"];
  const has = new Set(provs.map((p) => p.L));
  const multi = provs.filter((p) => p.items.length > 1).length;
  let last = null, section = null;
  const list = provs.map((p, i) => {
    let head = "";
    if (DR.q.trim() && nHit && section !== p.hit) {
      section = p.hit;
      head = `<div class="lt">${p.hit ? "名稱符合" : "內容提到「" + esc(DR.q.trim()) + "」"}</div>`;
      last = null;
    } else if (!DR.q.trim() || !nHit) {
      head = p.L !== last ? `<div class="lt" id="L-${p.L === "#" ? "num" : p.L === "中" ? "zh" : p.L}">${p.L}</div>` : "";
      last = p.L;
    }
    const soon = p.soon === null ? "無截止" : p.soon === 0 ? "今天截止" : `${p.soon} 天`;
    return `${head}<button type="button" class="pv ${P && P.key === p.key ? "on" : ""}" data-act="dr-prov" data-v="${esc(p.key)}">
      <span class="mono" style="background:${monoColor(p.name)}">${esc(initials(p.name))}</span>
      <span class="pv-main"><span class="nm">${esc(p.name)}</span>
        <span class="ct">${p.cats.map((c) => `<span class="cdot c-${c}"></span>${CAT_LABEL[c]}`).join(" ")} · ${p.items.length} 筆</span></span>
      <span class="rt ${p.soon !== null && p.soon <= 7 ? "dl7" : ""} ${p.soon === 0 ? "dl0" : ""}">${soon}</span>
    </button>`;
  }).join("");
  return `<div class="dr-head"><div><h2>供應商名錄</h2><p>${provs.length} 家供應商，其中 ${multi} 家有多筆優惠。同一家的免費層、試用金、新創方案、黑客松收在一起。</p></div>
      <input type="search" id="drQ" placeholder="搜尋公司或優惠…" value="${esc(DR.q)}" autocomplete="off"></div>
    ${catChips(DR.cat, "dr-cat")}
    <div class="dr ${DR.reading ? "reading" : ""}">
      <nav class="rail" aria-label="字母索引">${letters.map((l) => `<button type="button" data-act="dr-jump" data-v="${l}" ${has.has(l) ? "" : "disabled"}>${l}</button>`).join("")}</nav>
      <div class="book">${list || `<div class="empty">沒有符合的供應商</div>`}</div>
      <aside class="pp">${P ? provPanel(P) : `<div class="empty">選一家供應商</div>`}</aside>
    </div>`;
}

function provPanel(P) {
  const groups = CATS.map((c) => [c, P.items.filter((it) => it.category === c.key)]).filter(([, a]) => a.length);
  return `<button type="button" class="btn back" data-act="dr-back">← 回名錄</button>
    <div class="ph"><span class="mono big" style="background:${monoColor(P.name)}">${esc(initials(P.name))}</span>
      <div><h3>${esc(P.name)}</h3><p>${P.items.length} 筆有效優惠${Object.keys(P.names).length > 1 ? ` · 也寫作 ${esc(Object.keys(P.names).filter((n) => n !== P.name).slice(0, 3).join("、"))}` : ""}</p></div></div>
    ${groups.map(([c, a]) => `<h4>${c.label}<em>${a.length}</em></h4><div class="offs">${a.map((it) => `
      <button type="button" class="off" data-act="detail" data-id="${esc(it.id)}">
        <span class="tt">${esc(titleOf(it))}</span><span class="dd ${dlCls(it)}">${dlShort(it)}</span>
        <small>${esc(valText(it) || "詳見官方頁面")}${it.sources.length > 1 ? ` · ${it.sources.length} 個來源` : ""}</small>
        ${decOf(it) ? `<span class="tag">${DEC_LABEL[decOf(it)]}</span>` : ""}
      </button>`).join("")}</div>`).join("")}`;
}

/* ---------- 事件 ---------- */
document.addEventListener("click", (e) => {
  const b = e.target.closest("#viewRoot [data-act]");
  if (!b) return;
  const v = b.dataset.v, id = b.dataset.id;
  switch (b.dataset.act) {
    case "tr-folder": TR.folder = v; TR.sel = null; TR.shown = 150; TR.reading = false; break;
    case "tr-cat": TR.cat = v; TR.sel = null; TR.shown = 150; break;
    case "tr-sel":
      if (!narrow()) { inboxSelect(id); return; }   // 桌面：只換選取與右側，不整塊重繪（焦點不會掉）
      TR.sel = id; TR.reading = true; break;
    case "tr-back": TR.reading = false; break;
    case "tr-more": TR.shown += 150; break;
    case "tr-dec": triageDecide(v || null); return;
    case "td-more": TD.open[v] = !TD.open[v]; break;
    case "td-news": S.view = "news"; history.replaceState(null, "", "#news"); break;
    case "ak-sug": askSet(v); break;
    case "ak-drop": AK.off[v] = 1; AK.shown = 30; break;
    case "ak-restore": AK.off = {}; break;
    case "ak-cat": AK.cat = v; AK.shown = 30; break;
    case "ak-more": AK.shown += 30; break;
    case "nw-kind": NW.kind = v; NW.shown = 60; break;
    case "nw-more": NW.shown += 60; break;
    case "td-inbox": S.view = "inbox"; TR.folder = v; TR.cat = "all"; TR.sel = null; TR.shown = 150; history.replaceState(null, "", "#inbox"); break;
    case "td-cards": S.view = "cards"; S.tab = v; S.quick = ""; history.replaceState(null, "", "#" + v); break;
    case "dr-cat": DR.cat = v; DR.prov = null; break;
    case "dr-prov": DR.prov = v; DR.reading = narrow(); break;
    case "dr-back": DR.reading = false; break;
    case "dr-jump": {
      const el = document.getElementById("L-" + (v === "#" ? "num" : v === "中" ? "zh" : v));
      el?.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    case "detail": openDetail(id); return;
    default: return;
  }
  render();
  if (narrow() && (TR.reading || DR.reading)) window.scrollTo({ top: $("viewRoot").offsetTop - 8 });
});

let qTimer;
document.addEventListener("input", (e) => {
  if (e.target.id !== "trQ" && e.target.id !== "drQ") return;
  const id = e.target.id, val = e.target.value;
  clearTimeout(qTimer);
  qTimer = setTimeout(() => {
    if (id === "trQ") { TR.q = val; TR.sel = null; } else { DR.q = val; DR.prov = null; }
    const pos = e.target.selectionStart;
    render();
    const inp = $(id);   // 重繪後把焦點與游標放回去
    if (inp) { inp.focus(); inp.setSelectionRange(pos, pos); }
  }, 150);
});

document.addEventListener("keydown", (e) => {
  if (S.view !== "inbox" || e.metaKey || e.ctrlKey || e.altKey) return;
  if ($("detail").open || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || "")) return;
  const k = e.key.toLowerCase();
  if (k === "y" || k === "n" || k === "l" || k === "d") { e.preventDefault(); triageDecide({ y: "take", n: "skip", l: "later", d: "done" }[k]); }
  else if (k === "u") { e.preventDefault(); triageUndo(); }
  else if (k === "j" || k === "k") {
    e.preventDefault();
    const ids = inboxRows().slice(0, TR.shown).map((r) => r.id);
    const i = ids.indexOf(TR.sel);
    const n = ids[Math.max(0, Math.min(ids.length - 1, i + (k === "j" ? 1 : -1)))];
    if (n) inboxSelect(n);
  } else if (k === "o") {
    const it = ITEMS.find((x) => x.id === TR.sel);
    if (safeUrl(it?.url) !== "#") window.open(it.url, "_blank", "noopener");
  } else if (k === "enter" && TR.sel) { e.preventDefault(); openDetail(TR.sel); }
});

// 覆核存檔後，名錄／收件匣的覆核文字也要更新
$("detail").addEventListener("close", () => { if (S.view !== "cards") render(); });
