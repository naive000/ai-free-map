#!/usr/bin/env python3
"""從 s2t_table.py 產生 web/s2t.js（前端搜尋用的簡→繁對照）。

輸出 window.S2T = { c: {簡字: 繁字}, p: {簡詞: 繁詞} }，只放對照表；轉換邏輯在 web/ledger.js（先套詞、再逐字，同 s2t_table.to_trad）。
用法：python3 scripts/gen_s2t_js.py          寫入 web/s2t.js
      python3 scripts/gen_s2t_js.py --check  只檢查 web/s2t.js 是否與 s2t_table.py 同步（不同步 exit 1）
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import s2t_table  # noqa: E402

OUT = ROOT / "web" / "s2t.js"


def render():
    body = json.dumps({"c": s2t_table.CHARS, "p": s2t_table.PHRASES}, ensure_ascii=False, separators=(",", ":"))
    return ("/* 簡→繁對照表，由 scripts/gen_s2t_js.py 從 s2t_table.py 產生，請勿手改。 */\n"
            f"window.S2T={body};\n")


if __name__ == "__main__":
    text = render()
    if "--check" in sys.argv:
        same = OUT.exists() and OUT.read_text() == text
        print("✓ web/s2t.js 與 s2t_table.py 同步" if same else "✗ web/s2t.js 過期，請跑 python3 scripts/gen_s2t_js.py")
        sys.exit(0 if same else 1)
    OUT.write_text(text)
    print(f"✓ {OUT.relative_to(ROOT)}：{len(s2t_table.CHARS)} 字、{len(s2t_table.PHRASES)} 詞、{len(text.encode()) / 1024:.1f} KB")
