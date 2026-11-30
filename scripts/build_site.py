#!/usr/bin/env python3
"""產生 GitHub Pages 唯讀版：web/ ＋ 前端用到的資料 → 輸出資料夾（預設 _site/）。

- index.html 加上 data-static="1"：前端改讀靜態 JSON、關掉覆核編輯、分流存 localStorage
- data/data.json：套上 review.json 與每日差異摘要（同本機 /api/data）
- data/signals.json：AI 動態（沒有就給空的）

用法：python3 scripts/build_site.py [輸出資料夾]
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server  # noqa: E402


def build(out):
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "web", out)
    idx = out / "index.html"
    html = idx.read_text()
    assert html.count('<html lang="zh-Hant">') == 1, "index.html 的 <html> 標籤變了，build_site 要跟著改"
    idx.write_text(html.replace('<html lang="zh-Hant">', '<html lang="zh-Hant" data-static="1">'))
    (out / "data").mkdir()
    data = server.build_data()
    (out / "data" / "data.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    try:
        sig = json.loads(server.SIGNALS.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        sig = {"items": [], "sources": [], "missing": True}
    (out / "data" / "signals.json").write_text(json.dumps(sig, ensure_ascii=False, separators=(",", ":")))
    (out / ".nojekyll").write_text("")
    return out, len(data["items"])


if __name__ == "__main__":
    o, n = build(sys.argv[1] if len(sys.argv) > 1 else ROOT / "_site")
    print(f"✓ 唯讀版輸出到 {o}（{n} 筆）")
