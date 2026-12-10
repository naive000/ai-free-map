// 候補登記（Cloudflare Pages Function，路由 /api/waitlist）。
//
// 需要的設定（缺一個就回 503，不會假裝成功）：
//   - D1 binding：DB（表 waitlist，見 schema/waitlist.sql）
//   - 環境變數 TURNSTILE_SECRET（Turnstile 的 secret key；用 wrangler pages secret put 或 Dashboard 設成 Secret）
// 選用：環境變數 ALLOWED_HOSTS（逗號分隔的主機名）。Turnstile 驗證回傳的 hostname 必須是 request 自己的 hostname，
//   或在這份清單裡（例如同一個 Pages 專案掛了自訂網域與 *.pages.dev）。
//
// GET  → {"waitlist":"open","ready":true|false}：頁面用它探測後端存在且設定齊全；ready=false 時表單維持「即將開放」。
// POST → JSON 或 form：{ email, interest: [..], turnstile, website(蜜罐), source }
//   200 {ok:true}   登記成功；email 已在名單內也回一樣的 200，不透露是否已存在，也不改動舊資料
//   400             email 格式不對／太長、interest 不合法、缺 Turnstile token、內容格式不對
//   403             Turnstile 驗證沒過（含 hostname 或 action 對不上）、或跨站來源（Origin 與本站不同）
//   413 / 415       內容太大／不是 JSON 或 form
//   503             後端沒設好（缺 DB 或 TURNSTILE_SECRET）、Turnstile 服務連不到（不當成成功）
//   500             寫入失敗
// 不在任何 log 印 email、token 或整個 error 物件。
const EMAIL = /^[^\s@]{1,64}@[^\s@]{1,255}\.[^\s@]{2,}$/;
const SITEVERIFY = 'https://challenges.cloudflare.com/turnstile/v0/siteverify';
const INTERESTS = ['subsidy', 'contest', 'cloud', 'training', 'other']; // 和 scripts/guides_site.py 的 INTERESTS 一致
const ACTION = 'waitlist'; // 前端 widget 的 action（scripts/guides_site.py 的 waitlist.js）；siteverify 回傳的 action 要一致
// Cloudflare 文件的 Turnstile 測試用 secret（https://developers.cloudflare.com/turnstile/troubleshooting/testing/）：
// 通過時永遠回 hostname=example.com、不帶 action／cdata，所以只有 TURNSTILE_SECRET 本身是這三把之一時才略過 hostname／action 檢查
// （只看伺服器端環境變數，不看請求內容）。正式環境用真的 secret，兩項檢查照常執行。
const TEST_SECRETS = new Set(['1x0000000000000000000000000000000AA', '2x0000000000000000000000000000000AA', '3x0000000000000000000000000000000AA']);
const MAX_BODY = 4096;
const MAX_TOKEN = 2048;
const SOURCE_RX = /^[a-z0-9_-]{1,40}$/;

function json(status, body) {
  return Response.json(body, { status, headers: { 'Cache-Control': 'no-store' } });
}

async function readBody(request) {
  const len = Number(request.headers.get('Content-Length') || 0);
  if (len > MAX_BODY) return { status: 413 };
  const type = (request.headers.get('Content-Type') || '').toLowerCase();
  let raw;
  try {
    raw = await request.text();
  } catch {
    return { status: 400 };
  }
  if (raw.length > MAX_BODY) return { status: 413 };
  if (type.includes('application/json')) {
    try {
      const o = JSON.parse(raw);
      return o && typeof o === 'object' && !Array.isArray(o) ? { body: o } : { status: 400 };
    } catch {
      return { status: 400 };
    }
  }
  if (type.includes('application/x-www-form-urlencoded')) {
    const p = new URLSearchParams(raw);
    return { body: { email: p.get('email'), interest: p.getAll('interest'), turnstile: p.get('cf-turnstile-response') || p.get('turnstile'), website: p.get('website'), source: p.get('source') } };
  }
  return { status: 415 };
}

// 可接受的 Turnstile hostname：request 自己的 hostname，加上 ALLOWED_HOSTS 清單（兩者都算，清單只是「多允許」，不會取代自己的 hostname）
function allowedHosts(env, request) {
  const extra = typeof env.ALLOWED_HOSTS === 'string' ? env.ALLOWED_HOSTS.split(',').map((h) => h.trim().toLowerCase()).filter(Boolean) : [];
  return [new URL(request.url).hostname.toLowerCase(), ...extra];
}

// 回傳 'ok' | 'fail'（驗證沒過、hostname 或 action 對不上）| 'down'（驗證服務連不到，不可當成功）
async function verifyTurnstile(secret, token, ip, hosts) {
  const body = new URLSearchParams({ secret, response: token });
  if (ip) body.set('remoteip', ip);
  try {
    const res = await fetch(SITEVERIFY, { method: 'POST', body, signal: AbortSignal.timeout(5000) });
    if (!res.ok) return 'down';
    const out = await res.json();
    if (out.success !== true) return 'fail';
    if (TEST_SECRETS.has(secret)) return 'ok'; // 測試 secret：回應的 hostname／action 是假值（見上面 TEST_SECRETS 的說明）
    if (typeof out.hostname !== 'string' || !hosts.includes(out.hostname.toLowerCase())) return 'fail'; // token 是別的網站發的
    if (out.action !== ACTION) return 'fail'; // token 是同站別的表單發的
    return 'ok';
  } catch {
    console.error('waitlist: turnstile siteverify unreachable');
    return 'down';
  }
}

export async function onRequestGet({ env }) {
  return json(200, { waitlist: 'open', ready: Boolean(env.DB && env.TURNSTILE_SECRET) });
}

export async function onRequestPost({ request, env }) {
  if (!env.DB || !env.TURNSTILE_SECRET) {
    console.error('waitlist: not configured (need D1 binding DB and TURNSTILE_SECRET)');
    return json(503, { error: '候補登記尚未開放' });
  }
  const origin = request.headers.get('Origin');
  if (origin && origin !== new URL(request.url).origin) return json(403, { error: '來源不被允許' });

  const parsed = await readBody(request);
  if (!parsed.body) return json(parsed.status || 400, { error: parsed.status === 413 ? '內容太大' : '格式不對' });
  const b = parsed.body;

  // 蜜罐：真人看不到這一格，有填就當成功但不存
  if (typeof b.website === 'string' && b.website !== '') return json(200, { ok: true });

  const email = typeof b.email === 'string' ? b.email.trim().toLowerCase() : '';
  if (!email || email.length > 254 || !EMAIL.test(email)) return json(400, { error: 'Email 格式不對' });

  let interest = [];
  if (b.interest !== undefined && b.interest !== null && b.interest !== '') {
    const list = Array.isArray(b.interest) ? b.interest : [b.interest];
    if (list.length > INTERESTS.length || !list.every((x) => typeof x === 'string' && INTERESTS.includes(x))) {
      return json(400, { error: '想要的類別不在選項內' });
    }
    interest = INTERESTS.filter((x) => list.includes(x)); // 去重、固定順序
  }
  const sourceRaw = typeof b.source === 'string' ? b.source : '';
  const source = SOURCE_RX.test(sourceRaw) ? sourceRaw : '';

  const token = typeof b.turnstile === 'string' ? b.turnstile : '';
  if (!token || token.length > MAX_TOKEN) return json(400, { error: '缺少人機驗證，請重新整理再試' });
  const verdict = await verifyTurnstile(env.TURNSTILE_SECRET, token, request.headers.get('CF-Connecting-IP'), allowedHosts(env, request));
  if (verdict === 'fail') return json(403, { error: '人機驗證沒有通過，請重新整理再試' });
  if (verdict === 'down') return json(503, { error: '驗證服務暫時連不上，請稍後再試' });

  try {
    // 已存在就不動，回應一樣成功，不透露信箱是否已在名單
    await env.DB.prepare('INSERT INTO waitlist (email, interest, created_at, source) VALUES (?1, ?2, ?3, ?4) ON CONFLICT(email) DO NOTHING')
      .bind(email, interest.join(','), new Date().toISOString(), source)
      .run();
  } catch (err) {
    console.error('waitlist: insert failed', err && err.name);
    return json(500, { error: '系統忙碌，請稍後再試' });
  }
  return json(200, { ok: true });
}

export async function onRequest() {
  return json(405, { error: 'method not allowed' });
}
