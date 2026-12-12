#!/usr/bin/env python3
"""查候補名單人數（Cloudflare D1），只在 stdout 印一個整數；不輸出任何 email。

環境變數（都從環境變數讀，token 用 Authorization header 帶，不上命令列、不印出）：
  CLOUDFLARE_API_TOKEN    需有 D1 讀取權限
  CLOUDFLARE_ACCOUNT_ID
  CF_D1_DATABASE_ID       選填：資料庫 UUID；沒設就用名字（預設 ai-free-map-waitlist，可用 CF_D1_DATABASE_NAME 覆寫）查 id

結束碼：0 成功（stdout 只有人數）；非 0 查不到（缺環境變數、網路／API 錯誤、回應格式不對）。查不到絕不回 0 當成功。
"""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.cloudflare.com/client/v4"
DEFAULT_DB_NAME = "ai-free-map-waitlist"
SQL = "SELECT COUNT(*) AS n FROM waitlist"


class CountError(Exception):
    pass


def _call(method, url, token, body=None, opener=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=30) as r:
            obj = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise CountError("Cloudflare API HTTP %s" % e.code) from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise CountError("Cloudflare API 失敗：%s" % type(e).__name__) from None
    if not isinstance(obj, dict) or obj.get("success") is not True:
        raise CountError("Cloudflare API 回 success=false")
    return obj


def find_db_id(account, name, token, opener=None):
    q = urllib.parse.urlencode({"name": name})
    obj = _call("GET", "%s/accounts/%s/d1/database?%s" % (API, account, q), token, opener=opener)
    rows = [d for d in obj.get("result") or [] if isinstance(d, dict) and d.get("name") == name and d.get("uuid")]
    if len(rows) != 1:
        raise CountError("找不到唯一的 D1 資料庫 %s" % name)
    return rows[0]["uuid"]


def parse_count(obj):
    """D1 query 回應 → 整數。格式不對就丟 CountError。"""
    try:
        n = obj["result"][0]["results"][0]["n"]
    except (KeyError, IndexError, TypeError):
        raise CountError("D1 回應格式不對") from None
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise CountError("D1 回傳的人數不是非負整數")
    return n


def get_count(env, opener=None):
    token, account = env.get("CLOUDFLARE_API_TOKEN", ""), env.get("CLOUDFLARE_ACCOUNT_ID", "")
    if not token or not account:
        raise CountError("缺 CLOUDFLARE_API_TOKEN 或 CLOUDFLARE_ACCOUNT_ID")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", account):
        raise CountError("CLOUDFLARE_ACCOUNT_ID 格式不對")
    db = (env.get("CF_D1_DATABASE_ID") or "").strip()
    if not db:
        db = find_db_id(account, (env.get("CF_D1_DATABASE_NAME") or DEFAULT_DB_NAME).strip(), token, opener)
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", db):
        raise CountError("資料庫 id 格式不對")
    obj = _call("POST", "%s/accounts/%s/d1/database/%s/query" % (API, account, db), token, {"sql": SQL}, opener)
    return parse_count(obj)


def main(env=None):
    try:
        n = get_count(os.environ if env is None else env)
    except CountError as e:
        print("waitlist_count：%s" % e, file=sys.stderr)
        return 1
    print(n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
