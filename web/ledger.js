"use strict";
/* AI 情報儀表板：帳本首頁。獨立於 app.js／views.js（那兩個只給 tool.html 用）。
   資料：本機 /api/data、/api/signals；唯讀版（<html data-static="1">）先讀 data/home.json（首屏：精選、本週新增前 20 筆、即將截止、
   meta.home 的各項筆數）立刻畫出來，再背景讀 data/lite.json（公開白名單資料，只有公開項目）補齊「其他有效項目」並啟用篩選與搜尋，signals 讀 data/signals.json。
   不再有完整資料檔。
   網址帶篩選／排序參數時不走 home.json，直接等 lite.json。
   只用 lite.json 保證有的欄位（公開白名單，見 scripts/build_site.py 的 PUBLIC_KEYS）：id slug category title provider url value prize_usd claim_deadline starts_at ends_at validity
   region mode location requires_card signup student_only tags first_seen_at last_seen_at featured_score sources[name] ai{title_zh summary_zh tw tw_src needs_company needs_card}。
   公開檔沒有 status／link／gone_at／ai.tw_reason：沒有 status 就當 active（本機 /api/data 才有），不顯示判讀理由，「最後確認」用 last_seen_at。 */
(() => {
  const STATIC = document.documentElement.dataset.static === "1";
  const API = STATIC ? { home: "data/home.json", data: "data/lite.json", signals: "data/signals.json" } : { data: "/api/data", signals: "/api/signals" };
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
  let PARTIAL = false;              // 唯讀版首屏階段：ITEMS 只有 home.json 的幾十筆，lite.json 到了才變 false
  let PENDING_HASH = false;         // 深連結的項目不在 home.json 裡，等 lite.json 到了再開
  let FEAT = [];                    // 精選（依 meta.featured 順序，只留有效的），帶 _rank
  let BULK = new Set();
  /* 身分（M2-3）：只記在瀏覽器（localStorage），不登入。localStorage 不能用時 store 會吞掉例外，整頁照常運作、只是不記。
     ident：person 個人（上班族／自由工作者）隱藏 ai.needs_company=true 與 student_only=true；student 學生隱藏 ai.needs_company=true；company 新創／公司全部顯示；"" 不設定＝看全部。
     sure：只看確定拿得到的（ai.tw==='yes'），只在選了身分時有效。台灣可否預設只隱藏 'no' 沿用既有規則；'unknown' 照常顯示並標「資格未確認」。
     身分不進網址、不算進「篩選」件數、不被「清除條件」清掉（要清請按「顯示全部」）。 */
  const ME_KEY = "aic-ident", SURE_KEY = "aic-sure";
  const IDENTS = { person: { label: "個人", note: "上班族／自由工作者" }, student: { label: "學生", note: "" }, company: { label: "新創／公司", note: "" } };
  const ME = { ident: "", sure: false };
  { const v = store.get(ME_KEY); if (typeof v === "string" && Object.prototype.hasOwnProperty.call(IDENTS, v)) { ME.ident = v; ME.sure = store.get(SURE_KEY) === "1"; } }
  let HIDDEN = null;                // 被身分隱藏的筆數（完整資料還沒到時為 null）
  let peekId = "";                  // 深連結點到被身分隱藏的那一筆：只讓它暫時露出，換任何條件就收回
  const S = { type: "", rg: "", due: "", amt: "", tw: "", nocard: "", nocomp: "", sort: "pick", q: "", shownNew: PAGE_NEW, shownMore: PAGE_MORE, shownPartial: PAGE_MORE };
  const open = new Set();           // 展開中的 item id
  let lastOpened = "";
  const FILTER_KEYS = ["type", "rg", "due", "amt", "tw", "nocard", "nocomp", "sort", "q"];
  const sel = { rg: $("f-rg"), due: $("f-due"), amt: $("f-amt"), tw: $("f-tw"), sort: $("f-sort") };
  const q = $("q");

  /* ---------- 單筆判讀（規則同 app.js：twOf／needsCard／titleOf／summaryOf） ---------- */
  const twOf = (it) => (it.ai?.tw === "yes" ? "yes" : it.ai?.tw === "no" ? "no" : "unk");
  const titleOf = (it) => it.ai?.title_zh || it.title || "";
  const sumOf = (it) => it.ai?.summary_zh || it.ai?.summary || "";
  const cardOf = (it) => (it.requires_card === true ? "yes" : it.requires_card === false ? "no" : it.ai?.needs_card === true ? "yes" : it.ai?.needs_card === false ? "no" : "unk");
  const companyOf = (it) => (it.ai?.needs_company === true ? "yes" : it.ai?.needs_company === false ? "no" : "unk");
  /* ---------- 金額解析（純函式；scripts/smoke.py 用 __ledger.amountOf 做單元測試） ----------
     只給「金額篩選」與「金額最高」排序用的粗估，不會顯示給人看。
     規則：1. prize_usd 有就用它。2. 否則從 value 找「帶幣別」的數字（前綴 $／NT$／€…，或後綴 元／美元／USD…）；沒有幣別的數字（「500萬Tokens」「3000 积分」）不算。
          3. 單位只認緊接數字的 k／K／M／m／B／b（後面不能再接英文字母，所以「$100 more」「$594 monthly」不會被當成百萬）、萬／万／億／亿／千，
             以及整字 million／billion／thousand。4. 月薪、時薪、每月、per month、/hr 之類不是一次性獎金的，不算（回 null）。
          5. 資格門檻（under $10M raised、in revenue）與總預算（總預算 €3M）不是給申請人的金額，不算。多筆金額取最大。沒有可用金額回 null。 */
  const FX = { USD: 1, TWD: 0.031, EUR: 1.17, GBP: 1.34, CNY: 0.14, KRW: 0.00068, JPY: 0.0064, INR: 0.011 };   // 匯率常數：2026-12 的約略值（1 單位外幣≈多少美元）；只做篩選排序用，要更新就改這裡
  const UNIT_X = { "萬": 1e4, "万": 1e4, "億": 1e8, "亿": 1e8, "千": 1e3, k: 1e3, m: 1e6, b: 1e9, million: 1e6, billion: 1e9, thousand: 1e3 };
  const PRE_SRC = "US\\$|USD|NT\\$|NTD|TWD|新台幣|新臺幣|新台币|台幣|臺幣|台币|EUR|€|GBP|£|CNY|RMB|人民幣|人民币|JPY|KRW|INR|₩|₹|¥|￥|\\$";
  const SUF_SRC = "元人民幣|元人民币|美元|美金|新台幣|新臺幣|新台币|台幣|臺幣|台币|人民幣|人民币|日圓|日圆|日元|円|韓元|韩元|USD|TWD|NTD|EUR|GBP|CNY|RMB|JPY|KRW|INR|元|圓|圆|塊|块";
  const NUM_SRC = "\\d[\\d,]*(?:\\.\\d+)?";
  const UNIT_SRC = "(?:\\s?[萬万億亿千]|[kKmMbB](?![A-Za-z])|\\s(?:million|billion|thousand)(?![A-Za-z]))?";
  const MONEY_RX = new RegExp(`(?<pre>${PRE_SRC})?\\s*(?<n1>${NUM_SRC})(?<u1>${UNIT_SRC})(?:\\s*[-–—~～至到]\\s*(?:(?<pre2>${PRE_SRC})\\s*)?(?<n2>${NUM_SRC})(?<u2>${UNIT_SRC}))?(?:\\s*(?<suf>${SUF_SRC}))?`, "g");
  const WAGE_RX = /月薪|時薪|时薪|日薪|週薪|周薪|年薪/;   // 薪資不是一次性獎金：整串 value 都不算
  /* 金額「前面」緊接這些＝資格門檻、總預算、總獎池、要先儲值／消費才有的門檻，不是可領的金額 */
  const BEFORE_SKIP = /(?:\b(?:under|below|less than|fewer than|over|more than|above|at least|minimum(?: of)?|per|total budget(?: of)?|budget(?: of)?|after depositing|deposit(?:ing)?|spend(?:ing)?|spent|top(?:ping)?[- ]?up|raise[ds]?|revenues? (?:of|above|over)|(?:(?:total|prize|cash) )?pool(?: of)?(?: up to)?)|總預算(?:為)?|總經費(?:為)?|預算(?:為)?|(?:儲值|储值|充值|消費|消费|交易(?:額|额)?|營收|营收|營業額|营业额|募資|募资|融資|融资)(?:滿|满|達|达|超過|超过|逾|不低於|不低于)?|(?:滿|满|超過|超过|至少|最低|最少|不低於|不低于|低於|低于))\s*[:：]?\s*$/i;
  const BEFORE_REC = /(?:每月|每小時|每小时|每日|每天|每週|每周|每年|monthly|hourly|daily|weekly|yearly|annual(?:ly)?|\bper (?:month|hour|day|week|year))[^\d\n]{0,10}$/i;
  /* 金額「後面」0–4 個字內出現營收／帳單／交易量／花費／儲值／募資／總獎池這類詞＝門檻或規模，不是可領的金額（「USD 3 million in billed revenue」「$100,000 in processed transactions」「$5M+ revenue」）。
     中間只允許介系詞、形容詞這類填充字；碰到 credits／grants／prizes／cash／free 之類「可領的東西」或 when／for／with／who 之類子句分界就不算（所以「$200 in credits for startups with revenue」「$100 credit when you spend」不會被擋）。 */
  const Q_EN = "revenues?|billings?|billed|volumes?|transactions?|processed|processing|spend|spending|spent|deposits?|deposited|depositing|raised|funding|ARR|MRR|GMV|foreign exchange|FX|(?:(?:prize|cash|total|reward) )?pool|sales|valuation|capital|equity|turnover";
  const Q_FILL = "in|of|on|from|the|a|an|total|annual|yearly|annualized|prior|cumulative|gross|net|combined|first|lifetime|trailing|rolling|recurring|monthly|payment|payments|customer|card|online|eligible|qualifying|your|their|its|[a-z]+-year";
  const AFTER_QUAL_EN = new RegExp(`^[+＋\\s]*(?:(?:${Q_FILL})\\s+){0,4}?(?:${Q_EN})(?![A-Za-z])`, "i");
  const AFTER_QUAL_ZH = /^[+＋\s]*(?:以上|以下|的|之)?[^，。,;；、\d]{0,4}?(?:營收|营收|交易額|交易额|交易量|交易金額|交易金额|交易總額|儲值(?!金|點|点|卡)|储值(?!金|點|点|卡)|消費(?!券|金|抵)|消费(?!券|金|抵)|募資|募资|融資|融资|流水|營業額|营业额|成交額|成交额)/;
  const AFTER_SKIP = { test: (t) => AFTER_QUAL_EN.test(t) || AFTER_QUAL_ZH.test(t) };
  const AFTER_REC = /^\s*(?:[\/／]\s*(?:mo\b|month|hr\b|hour|h\b|day|week|wk\b|yr\b|year|seat|user|月|小時|小时|時|时|日|天|週|周|年|人)|(?:per|a|an|each|every)\s+(?:mo\b|month|hour|hr\b|day|week|wk\b|year|yr\b|seat|user|member|1\s?M\b|million|1,?000\b|token|request)|(?:monthly|hourly|daily|weekly|yearly|annually|annual)\b|[(（]?\s*(?:月薪|時薪|时薪|日薪|週薪|周薪|年薪|每月|每小時|每小时|每日|每天)|每\s*(?:月|小時|小时|日|天|週|周|年|人))/i;
  function curOf(tok, text, region) {
    if (/^(?:US\$|USD|\$|美元|美金)$/.test(tok)) return "USD";
    if (/^(?:元人民幣|元人民币|人民幣|人民币|CNY|RMB)$/.test(tok)) return "CNY";   // 「元人民币」「人民币」一律人民幣，不因 region=taiwan 當新台幣
    if (/^(?:NT\$|NTD|TWD|新台幣|新臺幣|新台币|台幣|臺幣|台币|圓|圆)$/.test(tok)) return "TWD";
    if (/^(?:EUR|€)$/.test(tok)) return "EUR";
    if (/^(?:GBP|£)$/.test(tok)) return "GBP";
    if (/^(?:KRW|₩|韓元|韩元)$/.test(tok)) return "KRW";
    if (/^(?:INR|₹)$/.test(tok)) return "INR";
    if (/^(?:JPY|日圓|日圆|日元|円)$/.test(tok)) return "JPY";
    if (/^(?:¥|￥)$/.test(tok)) return /JPY|日圓|日圆|日元|円|yen/i.test(text) ? "JPY" : "CNY";
    if (/^(?:塊|块)$/.test(tok)) return "CNY";
    if (tok === "元") return /人民[幣币]|RMB|CNY/.test(text) ? "CNY" : (region || []).includes("taiwan") || /新台[幣币]|新臺幣|台[幣币]|臺幣|NT\$|TWD/.test(text) ? "TWD" : "CNY";   // 單寫「元」：台灣項目當新台幣，其他當人民幣
    return "USD";
  }
  function amountFromText(text, region) {
    text = String(text ?? "");
    if (!text || WAGE_RX.test(text)) return null;
    let best = 0;
    for (const m of text.matchAll(MONEY_RX)) {
      const g = m.groups;
      if (!g.pre && !g.suf) continue;                                           // 沒有幣別的數字不是金額
      if (g.pre === "$" && /[A-Za-z]/.test(text[m.index - 1] || "")) continue;   // CA$、A$ 這類沒有匯率的
      const before = text.slice(Math.max(0, m.index - 20), m.index), after = text.slice(m.index + m[0].length, m.index + m[0].length + 32);
      if (BEFORE_SKIP.test(before) || BEFORE_REC.test(before) || AFTER_SKIP.test(after) || AFTER_REC.test(after)) continue;
      const unit = (u) => { u = (u || "").trim().toLowerCase(); return UNIT_X[u] || 1; };
      const val = (n, u) => parseFloat(n.replace(/,/g, "")) * unit(u);
      const u1 = g.u1 || (g.n2 && !g.pre2 ? g.u2 : "");                           // 「3-5 萬」前面的 3 跟著後面的單位
      let n = val(g.n1, u1);
      if (g.n2) n = Math.max(n, val(g.n2, g.u2 || g.u1));
      const cur = curOf(g.pre || g.suf, text, region);
      if (g.pre2 && g.pre2 !== g.pre && g.n2) {                                   // 兩端幣別不同（$10 - €20）：各算各的，取大
        n = Math.max(val(g.n1, u1) * FX[cur], val(g.n2, g.u2) * FX[curOf(g.pre2, text, region)]);
        if (n > best) best = n; continue;
      }
      n *= FX[cur] ?? 0;
      if (n > best) best = n;
    }
    return best > 0 ? best : null;
  }
  function amountOf(it) {   // 回美元（粗估）或 null
    if (it.prize_usd > 0) return it.prize_usd;
    return amountFromText(it.value, it.region);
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
    BULK = META.bulk_days ? new Set(META.bulk_days) : PARTIAL ? new Set() : new Set(Object.keys(perDay).filter((d) => perDay[d] >= BULK_DAY_MIN));   // 公開檔只有部分項目，整批匯入日由建置時（全部項目上）算好
    for (const it of ITEMS) {
      const dl = it.claim_deadline ? it.claim_deadline.slice(0, 10) : null;
      it._days = dl ? daysBetween(TODAY, dl) : null;
      it._live = (it.status == null || it.status === "active") && it.link?.dead !== true && (it._days === null || it._days >= 0);
      it._tw = twOf(it);
      it._amt = amountOf(it);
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

  /* 快速切換 pill：一鍵套用／取消，對應既有篩選狀態（tw、due）與新的 nocard、nocomp，都寫進網址 */
  const QUICK = {
    tw: { on: () => S.tw === "yes", patch: () => ({ tw: S.tw === "yes" ? "" : "yes" }) },
    due7: { on: () => S.due === "7", patch: () => ({ due: S.due === "7" ? "" : "7" }) },
    nocard: { on: () => S.nocard === "1", patch: () => ({ nocard: S.nocard === "1" ? "" : "1" }) },
    nocomp: { on: () => S.nocomp === "1", patch: () => ({ nocomp: S.nocomp === "1" ? "" : "1" }) },
  };

  /* ---------- 篩選與排序 ---------- */
  const idOK = (it) => {
    if (!ME.ident || it.id === peekId) return true;
    if (ME.ident === "person" && (it.ai?.needs_company === true || it.student_only === true)) return false;
    if (ME.ident === "student" && it.ai?.needs_company === true) return false;
    if (ME.sure && it._tw !== "yes") return false;
    return true;
  };
  const twOK = (it) => (S.tw === "" ? it._tw !== "no" : S.tw === "all" ? true : it._tw === S.tw);
  const baseOK = (it) => it._live && twOK(it) && idOK(it);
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
    if (S.nocard && cardOf(it) !== "no") return false;      // 免綁卡：只留「確定不用」（requires_card===false 或 ai.needs_card===false）；官方沒寫的不算
    if (S.nocomp && companyOf(it) !== "no") return false;   // 免公司：只留 ai.needs_company===false；未知的不算
    return true;
  }
  let termsQ = null, termsV = [];
  const terms = () => { if (S.q !== termsQ) { termsQ = S.q; termsV = toTrad(S.q.trim()).toLowerCase().split(/\s+/).filter(Boolean); } return termsV; };
  /* 搜尋：全部關鍵字都命中的是「完全符合」，照原本區塊與排序；多關鍵字時，命中至少一半關鍵字（>=1、>=ceil(n/2)）的另列「部分符合」，
     依命中個數、再依關鍵字稀有度（越少筆含有的詞權重越高，所以「Gemini 免費額度」會把含 Gemini 的排在只含「免費額度」的前面）排序。 */
  let planKey = null, planW = [];
  function termWeights(T) {
    const key = S.q + "|" + ITEMS.length;
    if (planKey !== key) {
      planKey = key;
      const live = ITEMS.filter((it) => it._live), n = live.length;
      planW = T.map((t) => Math.log((n + 1) / (live.filter((it) => it._hay.includes(t)).length + 1)));
    }
    return planW;
  }
  function splitByTerms(pool) {
    const T = terms();
    if (!T.length) return { full: pool, part: [] };
    const need = T.length >= 2 ? Math.max(1, Math.ceil(T.length / 2)) : 1, w = T.length >= 2 ? termWeights(T) : [];
    const full = [], part = [];
    for (const it of pool) {
      let h = 0, sw = 0;
      for (let i = 0; i < T.length; i++) if (it._hay.includes(T[i])) { h++; sw += w[i] || 0; }
      if (h === T.length) full.push(it); else if (T.length >= 2 && h >= need) { it._qh = h; it._qw = sw; part.push(it); }
    }
    part.sort((a, b) => b._qh - a._qh || b._qw - a._qw || cmp("more")(a, b));
    return { full, part };
  }
  function cmp(section) {
    const dd = (it) => (it._days === null ? 9999 : it._days);
    const tie = section === "featured" ? (a, b) => a._rank - b._rank
      : section === "new" ? (a, b) => b.first_seen_at.localeCompare(a.first_seen_at) || b._fs - a._fs
        : (a, b) => b._fs - a._fs || dd(a) - dd(b) || titleOf(a).localeCompare(titleOf(b));
    return (a, b) => {
      if (S.sort === "due" && dd(a) !== dd(b)) return dd(a) - dd(b);
      if (S.sort === "amt" && (a._amt || 0) !== (b._amt || 0)) return (b._amt || 0) - (a._amt || 0);   // 沒有金額的排最後
      if (S.sort === "new" && a.first_seen_at !== b.first_seen_at) return b.first_seen_at.localeCompare(a.first_seen_at);
      return tie(a, b);
    };
  }
  function compute() {
    const { full: pool, part } = splitByTerms(ITEMS.filter((it) => baseOK(it) && matchOthers(it)));
    return {
      partial: part,
      featured: pool.filter((it) => it._feat).sort(cmp("featured")),
      fresh: pool.filter((it) => !it._feat && it._new).sort(cmp("new")),
      more: pool.filter((it) => !it._feat && !it._new).sort(cmp("more")),
    };
  }
  /* 「依你的身分隱藏 N 筆」：其他條件（台灣可否、類型、地區、截止、金額、免卡免公司、搜尋）都符合、只差身分擋掉的筆數 */
  function hiddenByMe() {
    if (!ME.ident) return 0;
    const T = terms();
    let n = 0;
    for (const it of ITEMS) if (it._live && twOK(it) && !idOK(it) && matchOthers(it) && T.every((t) => it._hay.includes(t))) n++;
    return n;
  }
  const activeCount = () => ["type", "rg", "due", "amt", "tw", "nocard", "nocomp", "q"].filter((k) => (k === "q" ? S.q.trim() : S[k])).length;

  /* ---------- 列 HTML ---------- */
  const twLabel = (k) => (k === "unk" && ME.ident ? "資格未確認" : TW_LABEL[k]);   // 選了身分後，未確認的列直接寫明「資格未確認」
  function twBadge(it, ai = true) {
    const k = it._tw;
    return `<span class="tw ${k}">${IC[k]}<span class="twl">${twLabel(k)}</span>${ai && it.ai ? `<abbr class="ai" title="${AI_NOTE}">AI</abbr>` : ""}</span>`;
  }
  /* 沒有截止日時：資料明確是常態方案才寫「長期」，其餘寫「未標示」（不要替資料沒說的事背書）。
     常態方案＝類型是 credit／startup／checkin，或有 validity（額度有效期／重置週期），或 value／AI 重點明確寫永久、不會過期。賽事、補助就業、折扣沒寫截止日就是未標示。 */
  const STANDING_CATS = new Set(["credit", "startup", "checkin"]);
  const PERM_RX = /永久|長期有效|长期有效|無期限|无期限|不限期|常態受理|常态受理|常年受理|隨時申請|随时申请|\brolling(?![-\w])(?!\s+\d)|forever|no expir|never expire|(?:do|does) not expire/i;
  const LIMITED_RX = /limited[- ]time|限時|限时|限免|期間限定|期间限定|applications?\s+(?:are\s+|is\s+|currently\s+)?paused|暫停|暂停/i;   // 限時、暫停受理：就算沒列截止日也不是長期方案
  const ongoing = (it) => {
    if (it.category === "hackathon") return false;
    if (LIMITED_RX.test(`${it.title || ""} ${it.ai?.title_zh || ""} ${it.value || ""}`)) return false;
    return STANDING_CATS.has(it.category) || !!it.validity || PERM_RX.test(`${it.value || ""} ${it.ai?.summary_zh || ""}`);
  };
  function dueHTML(it) {
    const d = it._days;
    if (d === null) return ongoing(it) ? `<span class="due none" title="資料沒列截止日，屬長期方案">長期</span>` : `<span class="due none" title="資料沒有標示截止日，請看官方頁面">未標示</span>`;
    if (d <= 7) return `<span class="due urgent">${IC.clock}${d === 0 ? "今天截止" : `剩 <b>${d}</b> 天`}</span>`;
    return `<span class="due">${esc(md(it.claim_deadline))}</span>`;
  }
  const valText = (it) => (it.value ? toTrad(it.value) : (it.category === "hackathon" ? "獎金未公布" : "詳見官方頁面"));   // 只轉顯示，不改資料
  function reqHTML(it) {
    const c = companyOf(it), k = cardOf(it);
    return `<span class="req"><span class="rq ${c}" title="公司：${{ yes: "需要", no: "免", unk: "未載明" }[c]}">${{ yes: "要公司", no: "免公司", unk: "公司?" }[c]}</span><span class="rq ${k}" title="信用卡：${{ yes: "需要", no: "免", unk: "未載明" }[k]}">${{ yes: "要卡", no: "免卡", unk: "卡?" }[k]}</span></span>`;
  }
  const STU = `<span class="stu">限學生</span>`;
  function rowHTML(it, o = {}) {
    const cat = CAT[it.category] || { label: it.category, c: "bone" };
    const t = titleOf(it), isOpen = open.has(it.id);
    const rg = (it.region || []).map((r) => REGION_SHORT[r] || REGION_LABEL[r] || r)[0] || "—";
    return `<li class="row c-${cat.c}${o.lead ? " lead" : ""}${isOpen ? " open" : ""}" data-id="${esc(it.id)}" data-cat="${esc(it.category)}">
<div class="line"><span class="stamp">${o.rank ? String(o.rank).padStart(2, "0") : ""}</span><span class="tile">${esc(cat.label)}</span>
<h3 class="ttl"><a href="#${esc(encodeURIComponent(it.id))}">${esc(t)}</a>${it.student_only === true ? STU : ""}${sumOf(it) ? `<span class="sum">${esc(sumOf(it))}</span>` : ""}</h3>
<span class="meta">${twBadge(it)}<span class="val" title="${esc(valText(it))}">${esc(valText(it))}</span><span class="rg">${esc(rg)}</span>${dueHTML(it)}${reqHTML(it)}</span>
<button class="xp" type="button" aria-expanded="${isOpen}" aria-controls="d-${it._i}" aria-label="${isOpen ? "收合" : "展開"}「${esc(t)}」完整欄位">${IC.chev}</button></div>${isOpen ? detailHTML(it) : ""}</li>`;
  }

  /* ---------- 分享網址與回報 ---------- */
  function shareUrl(it) {   // 分享網址不帶 .html（Cloudflare Pages 會把 /x.html 308 到 /x）
    return it.slug ? `${SITE.siteUrl}i/${it.slug}` : `${SITE.siteUrl}#${encodeURIComponent(it.id)}`;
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
    const why = ai ? "" : "尚無 AI 判讀，資格請看官方頁面";   // 不顯示判讀理由（tw_reason 不公開），只顯示可以／不行／未確認
    const d = it._days;
    const dl = d === null ? (ongoing(it) ? "長期有效（資料沒列截止日）" : "未標示截止日") : `${it.claim_deadline.slice(0, 10)}（${d === 0 ? "今天截止" : `剩 ${d} 天`}）`;
    const yn = (v, y, n) => (v === "yes" ? y : v === "no" ? n : "官方未載明");
    const facts = [];
    const add = (label, html, wide) => { if (html) facts.push(`<div${wide ? ' class="wide"' : ""}><dt>${label}</dt><dd>${html}</dd></div>`); };
    facts.push(`<div class="wide"><dt>台灣人拿得到嗎${ai ? ` <abbr class="ai" title="${AI_NOTE}">AI 判讀</abbr>` : ""}</dt><dd><b class="tw ${k}">${IC[k]}${twLabel(k)}</b>${why ? "　" + why : ""}${ai ? `<span class="aiNote">（${AI_NOTE}${it.ai.tw_src === "official" ? "；依官方頁判讀" : ""}）</span>` : ""}</dd></div>`);
    add("價值", esc(valText(it)));
    add("截止", esc(dl));
    add("地區", esc((it.region || []).map((r) => REGION_LABEL[r] || r).join("、") || "未標示"));
    add("要公司", `${yn(companyOf(it), "需要公司", "不用，個人即可")}`);
    add("要信用卡", yn(cardOf(it), "需要", "不用"));
    if (it.student_only === true) add("資格", `${STU} 只限學生申請`);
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
  /* 本週新增：同一提供者、標題（去掉提供者名稱後）字元 bigram Jaccard ≥ 0.6（跟同組任一筆夠像就算）的（常是同一場活動的不同譯名或版本）只留第一筆，其餘收成「另有 N 筆類似」，點了才展開。
     只比同一提供者；提供者不同或沒寫提供者的不合併。同提供者、同截止日、同類型但標題不像的（Hostinger 的三檔不同促銷、Devpost 同一天結束的不同比賽）不合併。
     provider_key 不在 lite.json 裡，所以用 provider 顯示名（同一提供者的顯示名是穩定的）。 */
  const SIM_MIN = 0.6;
  const simOpen = new Set();   // 已展開類似項目的領頭 id
  const simGrams = (it) => {
    const clean = (s) => toTrad(s).toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
    const prov = clean(it.provider || "");
    let t = clean(titleOf(it));
    if (prov && t.includes(prov) && t.length > prov.length) t = t.split(prov).join("");
    const g = new Set();
    if (t.length < 2) g.add(t); else for (let i = 0; i < t.length - 1; i++) g.add(t.slice(i, i + 2));
    return g;
  };
  function titleSim(a, b) {   // 兩筆標題（去掉提供者名稱後）的字元 bigram Jaccard
    const A = a._g || (a._g = simGrams(a)), B = b._g || (b._g = simGrams(b));
    let n = 0;
    for (const x of A) if (B.has(x)) n++;
    const u = A.size + B.size - n;
    return u ? n / u : 1;
  }
  function groupSimilar(list) {   // 跟同提供者某個已收的成員（不只領頭）夠像就併進那一組：譯名一路漸變的（惡意→流氓→叛逃）也串得起來
    const byProv = new Map(), leaders = [], sims = new Map(), leaderOf = new Map();
    for (const it of list) {
      const pv = it.provider || "";
      const cs = pv ? (byProv.get(pv) || byProv.set(pv, []).get(pv)) : [];
      const c = cs.find((g) => g.some((x) => titleSim(x, it) >= SIM_MIN));
      if (!c) { cs.push([it]); leaders.push(it); leaderOf.set(it.id, it.id); } else { const l = c[0]; c.push(it); (sims.get(l.id) || sims.set(l.id, []).get(l.id)).push(it); leaderOf.set(it.id, l.id); }
    }
    return { leaders, sims, leaderOf };
  }
  function freshRows(G, shown) {
    return G.leaders.slice(0, shown).map((it) => {
      const sim = G.sims.get(it.id) || [], on = simOpen.has(it.id);
      return rowHTML(it) + (sim.length ? `<li class="simwrap"><button type="button" class="simbtn" data-sim="${esc(it.id)}" aria-expanded="${on}">${on ? `收起 ${sim.length} 筆類似` : `另有 ${sim.length} 筆類似`}</button></li>${on ? sim.map((x) => rowHTML(x)).join("") : ""}` : "");
    }).join("");
  }
  function renderLedger() {
    const L = compute(), filt = activeCount() > 0;
    const total = L.featured.length + L.fresh.length + L.more.length;
    const feat = $("featured"), fresh = $("new"), more = $("more"), partial = $("partial");
    const pick = S.sort === "pick";
    feat.hidden = filt && !L.featured.length;
    feat.innerHTML = L.featured.length
      ? groupHTML("今日精選", "依台灣可否、截止遠近與價值自動挑選", L.featured.length, rowsOf(L.featured, (it, i) => rowHTML(it, { rank: it._rank, lead: pick && i === 0 })))
      : `<h2 id="h-featured"><span class="gt">今日精選</span><span class="gn" data-count>0</span></h2><p class="empty">目前沒有精選。</p>`;
    feat.firstElementChild.id = "h-featured";
    const H = PARTIAL ? META.home : null;   // 首屏階段：筆數用 home.json 算好的整體數字，「其他有效項目」等 lite.json
    fresh.hidden = filt && !L.fresh.length;
    const G = groupSimilar(L.fresh);
    fresh.innerHTML = groupHTML("本週新增", "最近 7 天首次出現（不含精選，相似版本合併）", H ? H.fresh : L.fresh.length,
      G.leaders.length ? `<ol class="rows">${freshRows(G, S.shownNew)}</ol>` : `<p class="empty">這一週沒有新增項目。</p>`,
      H ? (H.fresh > L.fresh.length ? `<p class="empty">完整清單載入中…</p>` : "") : moreBtn("new", S.shownNew, G.leaders.length));
    fresh.firstElementChild.id = "h-new";
    more.hidden = filt && !L.more.length;
    more.innerHTML = H ? groupHTML("其他有效項目", "依精選分數排序", Math.max(0, H.base - FEAT.length - H.fresh), `<p class="empty">完整清單載入中…</p>`)
      : groupHTML("其他有效項目", "依精選分數排序", L.more.length,
        L.more.length ? rowsOf(L.more.slice(0, S.shownMore), (it) => rowHTML(it)) : `<p class="empty">沒有其他項目。</p>`, moreBtn("more", S.shownMore, L.more.length));
    more.firstElementChild.id = "h-more";
    partial.hidden = !L.partial.length;
    partial.innerHTML = L.partial.length ? groupHTML("部分符合", total ? "只符合部分關鍵字，命中越多越前面" : "找不到完全符合的，以下是部分符合", L.partial.length,
      rowsOf(L.partial.slice(0, S.shownPartial), (it) => rowHTML(it)), moreBtn("partial", S.shownPartial, L.partial.length)) : "";
    if (L.partial.length) partial.firstElementChild.id = "h-partial";
    $("empty-all").hidden = total + L.partial.length > 0;
    return { L, total };
  }
  function baseList() { return ITEMS.filter(baseOK); }
  function renderRail(base) {
    const dueList = base.filter((it) => it._days !== null && it._days <= 14).sort((a, b) => a._days - b._days || b._fs - a._fs);
    const dueN = PARTIAL ? META.home.due14 : dueList.length;
    const shown = dueList.slice(0, 10), groups = [];
    for (const it of shown) {
      const g = groups[groups.length - 1];
      if (g && g.d === it._days) g.items.push(it); else groups.push({ d: it._days, date: it.claim_deadline, items: [it] });
    }
    const rel = (d) => (d === 0 ? "今天" : d === 1 ? "明天" : `剩 ${d} 天`);
    $("due").innerHTML = `<h2 id="h-due">即將截止<small>14 天內 · ${dueN} 筆</small></h2>${groups.length ? `<ol class="dstream">${groups.map((g) =>
      `<li class="dg"><span class="dstamp"><b class="mono">${esc(md(g.date))}</b><span>${rel(g.d)}</span></span><span class="dnode" aria-hidden="true"></span><ul>${g.items.map((it) => {
        const cat = CAT[it.category] || { label: it.category, c: "bone" };
        return `<li><a href="#${esc(encodeURIComponent(it.id))}" data-jump class="c-${cat.c}"><span class="tile sm">${esc(cat.label)}</span><span class="dt">${esc(titleOf(it))}</span></a></li>`;
      }).join("")}</ul></li>`).join("")}</ol>${dueN > shown.length ? `<p class="cat-note">只列最近 ${shown.length} 筆。<button type="button" class="linkish" data-due-all>用「截止最近」排序看全部</button></p>` : ""}` : `<p class="empty">14 天內沒有截止的項目。</p>`}`;
    const cnt = {};
    if (PARTIAL) Object.assign(cnt, META.home.cats); else for (const it of base) cnt[it.category] = (cnt[it.category] || 0) + 1;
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
    document.querySelectorAll(".qbtn").forEach((b) => b.setAttribute("aria-pressed", String(QUICK[b.dataset.q].on())));
    const n = activeCount();
    $("fcount").textContent = n ? String(n) : "";
    syncMe();
  }
  /* 身分列：桌機膠囊、手機下拉（同一個狀態）＋有身分時才出現的提示列（目前身分、被隱藏幾筆、顯示全部、只看確定拿得到的） */
  function syncMe() {
    const on = !!ME.ident, d = IDENTS[ME.ident];
    root.classList.toggle("has-id", on);
    document.querySelectorAll(".mbtn").forEach((b) => b.setAttribute("aria-pressed", String((b.dataset.me || "") === ME.ident)));
    $("me-sel").value = ME.ident;
    $("mebar").hidden = !on;
    if (!on) return;
    $("me-name").textContent = d.label;
    $("me-note").textContent = d.note ? `（${d.note}）` : "";
    $("me-hid").textContent = HIDDEN == null ? "完整清單載入中…" : `依你的身分${ME.sure ? "與「只看確定拿得到的」" : ""}隱藏 ${HIDDEN.toLocaleString("en-US")} 筆`;
    document.querySelector("[data-me-sure]").setAttribute("aria-pressed", String(ME.sure));
  }
  function setMe(v, sure) {   // v：person／student／company／""（不設定）；sure 不給就沿用（換身分時保留，不設定時清掉）
    ME.ident = Object.prototype.hasOwnProperty.call(IDENTS, v) ? v : "";
    ME.sure = ME.ident ? (sure === undefined ? ME.sure : sure) : false;
    store.set(ME_KEY, ME.ident);
    store.set(SURE_KEY, ME.sure ? "1" : "");
    change({});   // 重畫（完整資料還沒到時先記下，到了再套用）；順便清掉 #id 與暫時露出的那一筆
  }
  let base = [];
  function render() {
    base = baseList();
    HIDDEN = PARTIAL ? null : hiddenByMe();
    const { L, total } = renderLedger();
    renderRail(base);
    syncControls();
    const H = PARTIAL ? META.home : null, nAll = H ? H.base : base.length;
    $("ledger").classList.remove("pending");
    $("res").textContent = H ? `共 ${nAll.toLocaleString("en-US")} 筆，完整清單載入中…` : `顯示 ${total}／${nAll} 筆${L.partial.length ? `　另有部分符合 ${L.partial.length} 筆` : ""}`;
    $("st-soon").innerHTML = `7 天內截止 <b>${H ? H.soon7 : base.filter((it) => it._days !== null && it._days <= 7).length}</b>`;
    $("st-new").innerHTML = `本週新增 <b>${H ? H.fresh : base.filter((it) => it._new && !it._feat).length}</b>`;
    $("st-all").innerHTML = `有效項目 <b>${nAll.toLocaleString("en-US")}</b> 筆`;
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
    for (const k of ["nocard", "nocomp"]) if (S[k] !== "1") S[k] = "";
    for (const k of Object.keys(sel)) if (![...sel[k].options].some((o) => o.value === S[k])) S[k] = k === "sort" ? "pick" : "";
  }
  function syncURL(keepHash) {
    const p = new URLSearchParams();
    for (const k of FILTER_KEYS) { const v = k === "q" ? S.q.trim() : S[k]; if (v && !(k === "sort" && v === "pick")) p.set(k, v); }
    history.replaceState(null, "", location.pathname + (p.toString() ? "?" + p.toString() : "") + (keepHash ? location.hash : ""));   // 預設順便清掉 #id，免得重新整理又被展開
  }
  function change(patch, opt = {}) {
    Object.assign(S, patch);
    peekId = "";
    S.shownNew = PAGE_NEW; S.shownMore = PAGE_MORE; S.shownPartial = PAGE_MORE;
    clearNotice();
    syncURL();
    if (PARTIAL) { syncControls(); $("ledger").classList.add("pending"); $("res").textContent = "完整資料載入中…載入後套用篩選與搜尋"; return; }   // lite.json 還沒到：先記下條件，到了再套用
    render();
    if (opt.scroll) $("featured").scrollIntoView({ block: "start" });
  }
  const reset = () => { q.value = ""; change({ type: "", rg: "", due: "", amt: "", tw: "", nocard: "", nocomp: "", sort: "pick", q: "" }); };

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
    if (!it && PARTIAL) { PENDING_HASH = true; return; }   // 不在 home.json 裡：等 lite.json 到了再找
    if (!it) { showNotice("找不到這筆，可能已移除"); return; }
    if (!it._live) { showNotice("這筆已下架或過期"); return; }
    const find = () => {
      const L = compute();
      for (const k of ["featured", "fresh", "more"]) {
        if (k === "fresh") { const G = groupSimilar(L.fresh), lid = G.leaderOf.get(it.id); if (lid) return [k, G.leaders.findIndex((x) => x.id === lid), lid]; continue; }
        const i = L[k].indexOf(it); if (i >= 0) return [k, i];
      }
      return null;
    };
    peekId = "";
    let pos = find();
    let relaxed = false;
    if (!pos && ME.ident) { peekId = id; pos = find(); relaxed = !!pos; }   // 先只讓身分放行這一筆、不動其他篩選；沒露出來就帶著 peek 往下放寬（別在放寬時丟掉，否則「身分隱藏＋又不符搜尋」的項目會誤報已移除）
    if (!pos) { Object.assign(S, { type: "", rg: "", due: "", amt: "", nocard: "", nocomp: "", q: "", sort: "pick" }); pos = find(); relaxed = true; }
    if (!pos) { S.tw = "all"; pos = find(); relaxed = true; }
    if (!pos) { peekId = ""; showNotice("找不到這筆，可能已移除"); return; }   // 這筆確定有效（_live）卻放寬到底還找不到：才當作不在清單
    if (peekId) {   // 身分放行過這一筆：只有真的被身分擋住才提示，其他情況（只是被搜尋或篩選擋住）當一般放寬
      const keep = peekId; peekId = "";
      const hidden = !idOK(it);
      peekId = keep;
      if (hidden) showNotice("這筆被你選的身分隱藏，先為你顯示；換個條件就會收回去");
      else peekId = "";
    }
    if (relaxed) syncURL(true);   // 篩選放寬了，網址跟著更新（保留 #id）
    if (PARTIAL && pos[0] === "more") { open.add(id); lastOpened = id; PENDING_HASH = true; syncControls(); showNotice("完整清單載入中，載入後會展開這一筆"); return; }   // 首屏階段沒畫「其他有效項目」
    if (pos[0] === "fresh") { S.shownNew = Math.max(S.shownNew, pos[1] + 1); if (pos[2] !== id) simOpen.add(pos[2]); }   // 被收合在「另有 N 筆類似」裡的，把那一組展開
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
    const mb0 = t.closest("[data-me]");
    if (mb0) { setMe(mb0.dataset.me); return; }
    if (t.closest("[data-me-clear]")) { setMe(""); const f = [...document.querySelectorAll(".mbtn[data-me='']")].find((b) => b.offsetParent) || $("me-sel"); f.focus({ preventScroll: true }); return; }
    if (t.closest("[data-me-sure]")) { setMe(ME.ident, !ME.sure); return; }
    const jump = t.closest("[data-jump]");
    if (jump) { ev.preventDefault(); history.replaceState(null, "", location.pathname + location.search + jump.getAttribute("href")); openHash(); return; }
    if (t.closest("[data-due-all]")) { change({ sort: "due", due: "30" }); return; }
    const mb = t.closest("[data-more]");
    if (mb) { const k = mb.dataset.more; if (k === "new") S.shownNew += PAGE_NEW; else if (k === "partial") S.shownPartial += PAGE_MORE; else S.shownMore += PAGE_MORE; render(); return; }
    const sb = t.closest("[data-sim]");
    if (sb) { const id = sb.dataset.sim; if (simOpen.has(id)) simOpen.delete(id); else simOpen.add(id); render(); [...document.querySelectorAll("[data-sim]")].find((b) => b.dataset.sim === id)?.focus({ preventScroll: true }); return; }
    const qb = t.closest(".qbtn");
    if (qb) { change(QUICK[qb.dataset.q].patch()); return; }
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
  $("me-sel").addEventListener("change", (ev) => setMe(ev.target.value));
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
  const tys = document.querySelector(".pills"), fr = tys.closest(".filter-row");   // 手機版類型 pill＋快速 pill 合成一條水平捲動列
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
  /* 本機 server：/api/data 一次到位。唯讀版：home.json（首屏）→ 立刻畫 → 背景 lite.json（完整）→ 補齊並套用篩選；
     網址帶篩選／排序參數、或 home.json 讀不到時，直接等 lite.json（不先畫首頁）。lite.json 要等首屏畫完才開始抓，不跟 home.json 搶頻寬。 */
  const fetchFull = () => getJSON(API.data, STATIC ? undefined : { cache: "no-store" });
  readURL();
  syncControls();
  const sitePromise = getJSON("site.json").catch(() => ({}));
  let sigPromise = null;
  const loadSignals = () => {
    if (!sigPromise) {
      sigPromise = getJSON(API.signals, STATIC ? undefined : { cache: "no-store" }).catch(() => ({ items: [] }));
      sigPromise.then((s) => { SIG = s || { items: [] }; renderSignals(); document.body.dataset.sigReady = "1"; });
    }
  };
  async function apply(data, partial) {
    const site = await sitePromise;
    SITE = { ...DEFAULT_SITE, ...site, reportForm: { ...DEFAULT_SITE.reportForm, ...(site.reportForm || {}), entries: { ...DEFAULT_SITE.reportForm.entries, ...(site.reportForm?.entries || {}) } } };
    SITE.siteUrl = (SITE.siteUrl || DEFAULT_SITE.siteUrl).replace(/\/?$/, "/");
    /* cfBeaconToken：流量統計由 scripts/build_site.py 在唯讀版建置時插入，這裡不載入 */
    PARTIAL = partial;
    META = data.meta || {}; ITEMS = data.items || [];
    prepare();
    renderStatus(); renderFoot();
    render();
    window.__ledger = { S, items: ITEMS, byId: BYID, meta: META, site: SITE, shareUrl, reportUrl, titleOf, compute, toTrad, amountOf, amountFromText, FX, ongoing, groupSimilar, titleSim, today: () => TODAY, me: ME, idOK, hiddenByMe, setMe, labels: { CAT, REGION_LABEL, REGION_SHORT }, base: () => base, partial: PARTIAL };   // 給 scripts/smoke.py 驗收用
    document.body.dataset.ready = "1";
    if (!partial) document.body.dataset.full = "1";
  }
  const fail = (e) => {
    $("featured").innerHTML = `<h2 id="h-featured"><span class="gt">今日精選</span></h2><p class="js-err">資料載入失敗：${esc(e.message)}。請稍後重新整理，或改開<a href="tool">工具版</a>。</p>`;
  };
  async function startFull(first) {
    const data = await fetchFull();
    if (first) { await apply(data, false); if (location.hash.length > 1) openHash(); loadSignals(); return; }
    const hadPending = PENDING_HASH;
    PENDING_HASH = false;
    await apply(data, false);   // 同一份 S 與展開狀態，換成完整資料重畫並套用篩選
    if (hadPending) openHash();   // 首屏階段找不到的深連結，現在才找得到
  }
  const wantFull = !STATIC || activeCount() > 0 || S.sort !== "pick" || !!ME.ident;   // 選了身分：home.json 的筆數不分身分，直接等完整資料才不會先錯後對
  if (wantFull) startFull(true).catch(fail);
  else getJSON(API.home).then((h) => apply(h, true)).then(() => {
    if (location.hash.length > 1) openHash();
    loadSignals();
    setTimeout(() => startFull(false).catch((e) => {   // lite.json 失敗：保留首屏，說明還沒載到
      $("more").innerHTML = `<h2 id="h-more"><span class="gt">其他有效項目</span></h2><p class="js-err">完整清單載入失敗：${esc(e.message)}。請重新整理。</p>`;
    }), 0);
  }, () => startFull(true)).catch(fail);   // home.json 讀不到：退回一次載完整資料
})();
