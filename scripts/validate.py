#!/usr/bin/env python3
"""用 schema.json 驗證 data.json（只實作本專案用到的 JSON Schema 子集，免安裝 jsonschema）。

用法：python3 scripts/validate.py [data/data.json]
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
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
