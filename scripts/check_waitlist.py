#!/usr/bin/env python3
"""functions/api/waitlist.js 的行為測試（用 node 跑，mock 掉 D1 與 Turnstile siteverify，不連網）。
重點：Turnstile 回傳的 hostname 必須「等於 request 自己的 hostname，或在 ALLOWED_HOSTS 清單裡」；action 必須是 waitlist。
用法：python3 scripts/check_waitlist.py（沒有 node 就略過並回 0）"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TEST_JS = r"""
import assert from 'node:assert/strict';
import * as wl from './waitlist.mjs';

let siteverify = null;   // 下一次 siteverify 要回的內容
let calls = 0;
globalThis.fetch = async (url) => {
  assert.equal(String(url), 'https://challenges.cloudflare.com/turnstile/v0/siteverify');
  calls += 1;
  return new Response(JSON.stringify(siteverify), { status: 200, headers: { 'Content-Type': 'application/json' } });
};
const rows = [];
const DB = { prepare: () => ({ bind: (...a) => ({ run: async () => { rows.push(a); } }) }) };

async function post(host, env, verify, body = {}) {
  siteverify = verify;
  const req = new Request('https://' + host + '/api/waitlist', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: 'a@example.com', interest: ['cloud'], turnstile: 'tok', ...body }),
  });
  const res = await wl.onRequestPost({ request: req, env: { DB, TURNSTILE_SECRET: 'real-secret', ...env } });
  return res.status;
}
const ok = (hostname, action = 'waitlist') => ({ success: true, hostname, action });
const results = [];
async function t(name, want, got) { assert.equal(await got, want, name); results.push(name); }

await t('自己的 hostname、沒設 ALLOWED_HOSTS → 200', 200, post('site.pages.dev', {}, ok('site.pages.dev')));
await t('ALLOWED_HOSTS=example.org，從 site.pages.dev 送、token 是 site.pages.dev 發的 → 200（自己的 hostname 一定算）', 200,
  post('site.pages.dev', { ALLOWED_HOSTS: 'example.org' }, ok('site.pages.dev')));
await t('ALLOWED_HOSTS=example.org，從 site.pages.dev 送、token 是 example.org 發的 → 200（清單內）', 200,
  post('site.pages.dev', { ALLOWED_HOSTS: 'example.org' }, ok('example.org')));
await t('ALLOWED_HOSTS 多個、含空白與大小寫 → 200', 200, post('site.pages.dev', { ALLOWED_HOSTS: ' Foo.com , EXAMPLE.org ' }, ok('Example.ORG')));
await t('hostname 不在自己也不在清單 → 403', 403, post('site.pages.dev', { ALLOWED_HOSTS: 'example.org' }, ok('evil.example')));
await t('沒設 ALLOWED_HOSTS、別的 hostname → 403', 403, post('site.pages.dev', {}, ok('evil.example')));
await t('action 不是 waitlist → 403', 403, post('site.pages.dev', {}, ok('site.pages.dev', 'other')));
await t('siteverify 回 success:false → 403', 403, post('site.pages.dev', {}, { success: false }));
await t('Turnstile 測試 secret：hostname／action 是假值也過（只看伺服器端 secret）', 200,
  post('site.pages.dev', { TURNSTILE_SECRET: '1x0000000000000000000000000000000AA' }, { success: true, hostname: 'example.com' }));
await t('request body 裡塞 hostname 沒用（只看 siteverify 的回應）', 403, post('site.pages.dev', {}, ok('evil.example'), { hostname: 'site.pages.dev' }));
await t('缺 DB → 503', 503, post('site.pages.dev', { DB: null }, ok('site.pages.dev')));
assert.equal(rows.length, 5, '成功的 5 次各寫一筆（200 的情境）');
console.log(JSON.stringify(results));
"""


def main():
    node = shutil.which("node")
    if not node:
        print("  （沒有 node：略過 waitlist.js 行為測試）")
        return 0
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        shutil.copy(ROOT / "functions" / "api" / "waitlist.js", td / "waitlist.mjs")   # .js 沒有 package.json type=module，複製成 .mjs 才能 import
        (td / "t.mjs").write_text(TEST_JS)
        r = subprocess.run([node, str(td / "t.mjs")], capture_output=True, text=True, cwd=td)
    if r.returncode != 0:
        print("✗ waitlist.js 行為測試失敗\n" + (r.stderr or r.stdout)[-1500:])
        return 1
    n = r.stdout.strip().count('","') + 1
    print("✓ waitlist.js 行為測試通過（%d 個情境，含 hostname 等於自己或在 ALLOWED_HOSTS 清單）" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
