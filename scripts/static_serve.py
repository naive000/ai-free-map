#!/usr/bin/env python3
"""測試用靜態伺服器：模擬 Cloudflare Pages 的「乾淨網址」，讓測試不會因為伺服器比正式站寬鬆而假過。

- /x 找不到檔案 → 回 x.html（Cloudflare Pages 與 GitHub Pages 都是這樣）
- /x.html 與 /dir/index.html → 308 轉到 /x 與 /dir/（Cloudflare Pages 的行為；GitHub Pages 不轉，但站內連結本來就不該帶 .html）
- 其他檔案、目錄（含 index.html）照一般靜態伺服器處理

用法：python3 scripts/static_serve.py PORT --bind 127.0.0.1 -d DIR   或在程式裡呼叫 serve(root, port=0) 取得 (server, port)。
"""
import argparse
import http.server
import os
import threading
from urllib.parse import urlsplit


class CleanUrlHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        u = urlsplit(self.path)
        tail = ("?" + u.query) if u.query else ""
        if u.path.endswith("/index.html"):
            return self._redirect(u.path[: -len("index.html")] + tail)
        if u.path.endswith(".html"):
            return self._redirect(u.path[: -len(".html")] + tail)
        fs = self.translate_path(u.path)
        if not u.path.endswith("/") and not os.path.exists(fs) and os.path.isfile(fs + ".html"):
            self.path = u.path + ".html" + tail
        return super().do_GET()

    do_HEAD = do_GET

    def _redirect(self, to):
        self.send_response(308)
        self.send_header("Location", to or "/")
        self.send_header("Content-Length", "0")
        self.end_headers()


def serve(root, port=0, bind="127.0.0.1"):
    """背景執行緒起一個伺服器，回傳 (server, 實際 port)。用完呼叫 server.shutdown()。"""
    handler = lambda *a, **k: CleanUrlHandler(*a, directory=str(root), **k)  # noqa: E731
    srv = http.server.ThreadingHTTPServer((bind, port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("port", type=int)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("-d", "--directory", default=".")
    a = ap.parse_args()
    handler = lambda *x, **k: CleanUrlHandler(*x, directory=a.directory, **k)  # noqa: E731
    http.server.ThreadingHTTPServer((a.bind, a.port), handler).serve_forever()
