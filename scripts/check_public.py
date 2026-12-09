#!/usr/bin/env python3
"""公開資料掃描（data/data.json 與 data/sources/*.json 都會進公開 repo）：五個數字都必須是 0。

用法：python3 scripts/check_public.py
  1. own-summary 來源的 description／eligibility 非空筆數（extra.curated 的人工清單除外）；link-only 來源（含 tos_restricted）的
     description／eligibility 非空筆數
  2. own-summary／link-only 來源 extra 裡超過 80 字的字串（網址不算）
  3. description／eligibility／title／value／location／validity 命中電話或 email 樣式、或 sources[].value 含 email 的筆數
  4. sources（或 refs）還含已移除來源（不在 fetch.SOURCES 裡，例如 hackathons）的項目
  5. tos_restricted 來源（服務條款禁止自動抓取、使用者知情後決定只列名稱日期連結）：授權列表 usage 不是 link-only，
     或其單一來源項目帶了 value／sources[].value（額度、薪資說明）、extra 有超過 80 字的字串
"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fetch.common import EMAIL_RX, has_contact  # noqa: E402
from scripts.validate import long_extra_text  # noqa: E402

spec = importlib.util.spec_from_file_location("_fetch_entry", ROOT / "fetch.py")
F = importlib.util.module_from_spec(spec)
spec.loader.exec_module(F)

TEXT_KEYS = ("title", "description", "eligibility", "value", "location", "validity")


def main():
    own = {a["source"] for a in F.ATTRIBUTION if a["usage"] == "own-summary"}
    restricted = own | {a["source"] for a in F.ATTRIBUTION if a["usage"] == "link-only"}
    tos = {a["source"] for a in F.ATTRIBUTION if a.get("tos_restricted")}
    link_only = {a["source"] for a in F.ATTRIBUTION if a["usage"] == "link-only"}
    known = set(F.SOURCES)
    data = json.loads((ROOT / "data" / "data.json").read_text())
    rows = [("data.json", it) for it in data["items"]]
    for p in sorted((ROOT / "data" / "sources").glob("*.json")):
        for it in json.loads(p.read_text()):
            rows.append((p.name, it))
    n_text = n_extra = n_contact = n_removed = n_tos = 0
    detail = []
    for src in sorted(tos - link_only):
        n_tos += 1
        detail.append(("tos_restricted 來源 usage 不是 link-only", "ATTRIBUTION", src))
    for src in sorted(tos - set(known)):
        n_tos += 1
        detail.append(("tos_restricted 來源不在 SOURCES", "ATTRIBUTION", src))
    for where, it in rows:
        srcs = [s["name"] for s in it.get("sources") or []]
        single = len(srcs) == 1 and srcs[0] in restricted
        curated = bool((it.get("extra") or {}).get("curated"))
        if single and srcs[0] in own and not curated and (it.get("description") or it.get("eligibility")):
            n_text += 1
            detail.append(("own-summary 原文", where, it.get("id") or it["refs"][0]))
        if single and srcs[0] in link_only and (it.get("description") or it.get("eligibility")):
            n_text += 1
            detail.append(("link-only 有說明文字", where, it.get("id") or it["refs"][0]))
        if len(srcs) == 1 and srcs[0] in tos and (it.get("value") or any(s.get("value") for s in it.get("sources") or [])):
            n_tos += 1
            detail.append(("tos_restricted 項目帶了 value", where, it.get("id") or it["refs"][0]))
        if len(srcs) == 1 and srcs[0] in tos and long_extra_text(it.get("extra")):
            n_tos += 1
            detail.append(("tos_restricted extra 長字串", where, it.get("id") or it["refs"][0]))
        if single and long_extra_text(it.get("extra")):
            n_extra += 1
            detail.append(("extra 長字串", where, it.get("id") or it["refs"][0], long_extra_text(it["extra"])))
        if any(has_contact(it.get(k)) for k in TEXT_KEYS) or any(
                EMAIL_RX.search(s.get("value") or "") for s in it.get("sources") or []):
            n_contact += 1
            detail.append(("電話／email", where, it.get("id") or it["refs"][0]))
        if any(s not in known for s in srcs) or any(r.split(":", 1)[0] not in known for r in it.get("refs") or []):
            n_removed += 1
            detail.append(("已移除來源", where, it.get("id") or it["refs"][0]))
    print(f"掃描 data.json {len(data['items'])} 筆＋data/sources/*.json 共 {len(rows) - len(data['items'])} 筆")
    print(f"  own-summary 原文（description／eligibility 非空，curated 除外）：{n_text}")
    print(f"  extra 內超過 80 字的字串（own-summary／link-only 來源）：{n_extra}")
    print(f"  電話／email 樣式命中：{n_contact}")
    print(f"  sources／refs 含已移除來源（hackathons 等）的項目：{n_removed}")
    print(f"  tos_restricted 來源（授權列表、value、extra 長字串）違規：{n_tos}")
    for d in detail[:20]:
        print("   ", d)
    return 1 if (n_text or n_extra or n_contact or n_removed or n_tos) else 0


if __name__ == "__main__":
    sys.exit(main())
