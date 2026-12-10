#!/usr/bin/env python3
"""AI 情報儀表板本地 server（純標準庫）。

- 127.0.0.1:7808，啟動時 git pull --ff-only（有 remote 才拉）
- GET  /                 web/index.html
- GET  /api/data         data/data.json，並即時套上 review.json
- POST /api/review       {"id","status","note"} → 寫 review.json → 背景 commit + push
- GET/POST /api/triage   分流決定 {"id","decision":take|skip|later|done|null,"until"} → triage.json（只留本機）
- GET  /api/signals      data/signals.json（AI 動態）
- GET  /api/ping         頁面開著時每分鐘打一次，維持存活
- 閒置 IDLE_MIN 分鐘沒有任何請求就自動結束

用法：python3 server.py [--port 7808] [--no-pull] [--no-push] [--idle 15] [--open]
"""
import argparse
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB, DATA, REVIEW = ROOT / "web", ROOT / "data" / "data.json", ROOT / "review.json"
SIGNALS = ROOT / "data" / "signals.json"   # AI 動態（signals.py 產生）
TRIAGE = ROOT / "triage.json"          # 分流決定：只留本機（.gitignore），不推到公開 repo
DECISIONS = {"take", "skip", "later", "done"}
STATUSES = {"pending", "verified", "stale", "broken"}
LOCK = threading.Lock()
STATE = {"last": time.time(), "push": True, "git_msg": None, "pull": None}
HISTORY = ROOT / "data" / "history"


def history_meta(days=14):
    """最近 N 天的每日差異摘要（前端用來算「自上次造訪以來」與排除首次建立日）。"""
    out = []
    for f in sorted(HISTORY.glob("*.json"))[-days:]:
        try:
            h = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        out.append({"date": h.get("date", f.stem), "bootstrap": bool(h.get("bootstrap")),
                    "added": len(h.get("added") or []), "gone": len(h.get("gone") or [])})
    return out


def build_data():
    """data.json 套上最新 review.json 與每日差異摘要（/api/data 與 scripts/build_site.py 共用）。"""
    data = json.loads(DATA.read_text())
    reviews = load_reviews()
    for it in data["items"]:
        r = reviews.get(it["id"])
        if r:
            it["review"] = r
    data["meta"]["history"] = history_meta()
    return data


def git(*args, timeout=60):
    try:
        r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


def has_remote():
    code, out = git("remote")
    return code == 0 and bool(out.strip())


def load_reviews():
    try:
        return json.loads(REVIEW.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_review(iid, status, note):
    with LOCK:
        reviews = load_reviews()
        reviews[iid] = {"status": status, "note": (note or "").strip()[:500] or None,
                        "reviewed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        tmp = REVIEW.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(reviews, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        os.replace(tmp, REVIEW)
        return reviews[iid]


def load_triage():
    try:
        return json.loads(TRIAGE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_triage(iid, decision, until):
    with LOCK:
        t = load_triage()
        if decision is None:
            t.pop(iid, None)
        else:
            t[iid] = {"decision": decision, "until": until, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        tmp = TRIAGE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(t, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        os.replace(tmp, TRIAGE)
        return t.get(iid)


def commit_and_push(iid, status):
    """背景執行：只 commit review.json；有 remote 才 pull --rebase + push。"""
    with LOCK:
        git("add", "review.json")
        code, out = git("commit", "-m", f"review: {iid} → {status}", "--", "review.json")
        msg = "已 commit" if code == 0 else f"commit 略過：{out[-120:]}"
        if code == 0 and STATE["push"] and has_remote():
            c1, o1 = git("pull", "--rebase", "--autostash", timeout=90)
            c2, o2 = git("push", timeout=90)
            msg = "已 commit 並 push" if c1 == 0 and c2 == 0 else f"push 失敗：{(o1 + ' ' + o2)[-200:]}"
        STATE["git_msg"] = msg
        print(f"[review] {iid} → {status}｜{msg}", flush=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "AIIntel/2"

    def log_message(self, format, *args):  # noqa: A002
        if "/api/ping" not in str(args[0] if args else ""):
            sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), format % args))

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        STATE["last"] = time.time()
        path = self.path.split("?")[0]
        if path == "/api/ping":
            return self._send(200, {"ok": True, "git": STATE["git_msg"], "pull": STATE["pull"]})
        if path == "/api/data":
            try:
                data = build_data()
            except FileNotFoundError:
                return self._send(404, {"error": "data/data.json 不存在，先跑 python3 fetch.py"})
            data["meta"]["pull"] = STATE["pull"]
            return self._send(200, data)
        if path == "/api/triage":
            return self._send(200, load_triage())
        if path == "/api/signals":
            try:
                return self._send(200, json.loads(SIGNALS.read_text()))
            except (FileNotFoundError, json.JSONDecodeError):
                return self._send(200, {"items": [], "sources": [], "missing": True})
        if path == "/healthz":
            return self._send(200, {"ok": True})
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (WEB / rel).resolve()
        if not f.is_file() and not rel.endswith("/"):   # 乾淨網址：/tool 找 tool.html（和 Cloudflare Pages、GitHub Pages 一樣）
            f = (WEB / (rel + ".html")).resolve()
        if not str(f).startswith(str(WEB.resolve())) or not f.is_file():
            return self._send(404, {"error": "not found"})
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        return self._send(200, f.read_bytes(), ctype)

    def do_POST(self):  # noqa: N802
        STATE["last"] = time.time()
        if self.path not in ("/api/review", "/api/triage"):
            return self._send(404, {"error": "not found"})
        if self.headers.get("X-AIIntel") != "1":       # 擋掉跨站表單
            return self._send(403, {"error": "missing header"})
        if self.path == "/api/triage":
            try:
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(min(n, 10000)) or b"{}")
                iid, dec = str(body["id"]), body.get("decision")
                if dec is not None and dec not in DECISIONS:
                    raise ValueError("decision 不合法")
                until = body.get("until")
                if until is not None and not (isinstance(until, str) and len(until) == 10):
                    raise ValueError("until 要是 YYYY-MM-DD")
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"error": str(e)})
            return self._send(200, {"ok": True, "triage": save_triage(iid, dec, until)})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(min(n, 10000)) or b"{}")
            iid, status = str(body["id"]), body["status"]
            if status not in STATUSES:
                raise ValueError("status 不合法")
        except Exception as e:  # noqa: BLE001
            return self._send(400, {"error": str(e)})
        saved = save_review(iid, status, body.get("note"))
        threading.Thread(target=commit_and_push, args=(iid, status), daemon=True).start()
        return self._send(200, {"ok": True, "review": saved})


def idle_watch(httpd, minutes):
    while True:
        time.sleep(20)
        if time.time() - STATE["last"] > minutes * 60:
            print(f"閒置 {minutes} 分鐘，自動結束", flush=True)
            httpd.shutdown()
            return


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("AIINTEL_PORT", 7808)))
    ap.add_argument("--idle", type=float, default=15)
    ap.add_argument("--no-pull", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--open", action="store_true", help="啟動後用預設瀏覽器打開")
    a = ap.parse_args()
    STATE["push"] = not a.no_push
    url = f"http://127.0.0.1:{a.port}/"
    if not a.no_pull and has_remote():
        code, out = git("pull", "--ff-only", "--autostash", timeout=90)
        STATE["pull"] = {"ok": code == 0, "msg": (out.splitlines()[-1] if out else "")[:200],
                         "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        print(f"git pull：{'OK' if code == 0 else '失敗'} {out.splitlines()[-1] if out else ''}", flush=True)
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    except OSError:
        print(f"port {a.port} 已被占用（可能已經開著）→ {url}")
        if a.open:
            webbrowser.open(url)
        return
    threading.Thread(target=idle_watch, args=(httpd, a.idle), daemon=True).start()
    print(f"AI 情報儀表板：{url}（閒置 {a.idle:g} 分鐘自動結束）", flush=True)
    if a.open:
        webbrowser.open(url)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
