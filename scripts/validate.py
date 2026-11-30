#!/usr/bin/env python3
"""用 schema.json 驗證 data.json（只實作本專案用到的 JSON Schema 子集，免安裝 jsonschema）。

用法：python3 scripts/validate.py [data/data.json]
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch.common import is_student_only, is_student_eligibility  # noqa: E402
TYPES = {
    "object": dict, "array": list, "string": str, "integer": int,
    "number": (int, float), "boolean": bool, "null": type(None),
}


def _is_type(v, t):
    if t in ("integer", "number") and isinstance(v, bool):
        return False
    return isinstance(v, TYPES[t])


def check(v, s, path, errs):
    if len(errs) > 50:
        return
    t = s.get("type")
    if t is not None:
        ts = t if isinstance(t, list) else [t]
        if not any(_is_type(v, x) for x in ts):
            errs.append(f"{path}: 型別應為 {t}，實際 {type(v).__name__}")
            return
    if "enum" in s and v not in s["enum"]:
        errs.append(f"{path}: {v!r} 不在 {s['enum']}")
    if isinstance(v, str):
        if len(v) < s.get("minLength", 0):
            errs.append(f"{path}: 字串太短")
        if "pattern" in s and not re.search(s["pattern"], v):
            errs.append(f"{path}: {v!r} 不符合 {s['pattern']}")
    if isinstance(v, dict):
        for k in s.get("required", []):
            if k not in v:
                errs.append(f"{path}: 缺欄位 {k}")
        for k, sub in s.get("properties", {}).items():
            if k in v:
                check(v[k], sub, f"{path}.{k}", errs)
    if isinstance(v, list):
        if len(v) < s.get("minItems", 0):
            errs.append(f"{path}: 至少要 {s['minItems']} 筆")
        if len(v) > s.get("maxItems", 10 ** 9):
            errs.append(f"{path}: 最多 {s['maxItems']} 筆，實際 {len(v)}")
        if "items" in s:
            for i, x in enumerate(v):
                check(x, s["items"], f"{path}[{i}]", errs)


def validate(data):
    schema = json.loads((ROOT / "schema.json").read_text())
    errs = []
    check(data, schema, "$", errs)
    ids = [i.get("id") for i in data.get("items", [])]
    dup = {x for x in ids if ids.count(x) > 1} if len(ids) < 5000 else set()
    if dup:
        errs.append(f"重複 id：{sorted(dup)[:5]}")
    errs += hard_assertions(data.get("items", []))
    return errs


NO_CARD_TEXT = re.compile(r"no credit card", re.I)
CJK_STUDENT_ELIG = re.compile(r"僅限(學生|教師)|限(學生|教師)")


def hard_assertions(items):
    """資料品質硬斷言（任一筆違反就讓 validate / fetch 失敗）。"""
    errs = []
    # 1. 文字寫「no credit card」卻標需要信用卡
    bad = [i["id"] for i in items if i.get("requires_card") is True
           and NO_CARD_TEXT.search(f"{i.get('description') or ''} {i.get('value') or ''}")]
    if bad:
        errs.append(f"斷言1 信用卡誤標 {len(bad)} 筆：{bad[:5]}")
    # 2. region 太長（國碼清單沒收斂）
    bad = [i["id"] for i in items if len(i.get("region") or []) > 50]
    if bad:
        errs.append(f"斷言2 region 長度 > 50 的有 {len(bad)} 筆：{bad[:5]}")
    # 3. 只限學生、教師、K-12
    bad = [i["id"] for i in items
           if is_student_only(i.get("title"), edu=i.get("category") != "hackathon")
           or is_student_eligibility(i.get("eligibility")) or CJK_STUDENT_ELIG.search(i.get("eligibility") or "")]
    if bad:
        errs.append(f"斷言3 學生／教師／K-12 項目 {len(bad)} 筆：{bad[:5]}")
    return errs


def main():
    p = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "data.json"
    data = json.loads(p.read_text())
    errs = validate(data)
    if errs:
        print(f"✗ {p}：{len(errs)} 個錯誤")
        for e in errs[:30]:
            print("  -", e)
        sys.exit(1)
    print(f"✓ {p}：{len(data['items'])} 筆通過 schema 驗證")


if __name__ == "__main__":
    main()
