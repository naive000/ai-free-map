#!/usr/bin/env python3
"""用 schema.json 驗證 data.json（只實作本專案用到的 JSON Schema 子集，免安裝 jsonschema）。

用法：python3 scripts/validate.py [data/data.json]
"""
import json
import collections
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch.common import (audience_of, is_domain_provider, has_tracking,  # noqa: E402
                          registrable_domain, has_contact, has_long_text, TITLE_BLACKLIST,
                          EXTRA_TEXT_MAX)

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
    meta = data.get("meta") or {}
    errs += hard_assertions(data.get("items", []), meta.get("attribution"), meta.get("featured"))
    return errs


# 常見簡體字（AI 產出的 title_zh／summary_zh 不可夾簡體；沿用 scripts/check_enrich.py 那組）
SIMPLIFIED = set("这个为发时国会过还开关应级亿务术员奖获" "额积领费户请认证资网络动态环线简体数据实现创办评选")


def has_simplified(s):
    return any(c in SIMPLIFIED for c in (s or ""))


NO_CARD_TEXT = re.compile(r"no credit card", re.I)
CJK_STUDENT_ELIG = re.compile(r"(?<!不)限學生")


def long_extra_text(extra):
    """extra 裡有超過 EXTRA_TEXT_MAX 字的字串值（網址不算；list、dict 裡的字串也看）的鍵名清單。
    判斷與 fetch.py 的 strip_extra 共用 fetch.common.has_long_text。"""
    return [k for k, v in (extra or {}).items() if has_long_text(v)]


def hard_assertions(items, attribution=None, featured=None):
    """資料品質硬斷言（任一筆違反就讓 validate / fetch 失敗）。
    attribution = meta.attribution（含各來源 usage）；沒給就略過斷言4。featured = meta.featured；沒給就略過斷言6。"""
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
    # 3. 只限教師、K-12 的不收；只限學生的要標 student_only（前端靠它預設隱藏）
    bad = [i["id"] for i in items if audience_of(i) == "exclude"]
    if bad:
        errs.append(f"斷言3 教師／K-12 項目 {len(bad)} 筆：{bad[:5]}")
    bad = [i["id"] for i in items if not i.get("student_only")
           and (audience_of(i) == "student" or CJK_STUDENT_ELIG.search(i.get("eligibility") or ""))]
    if bad:
        errs.append(f"斷言3b 只限學生卻沒標 student_only {len(bad)} 筆：{bad[:5]}")
    # 4. link-only 來源（授權只允許放名稱、日期、連結）的單一來源項目不可有 description、eligibility
    if attribution is not None:
        link_only = {a.get("source") for a in attribution if a.get("usage") == "link-only"}
        bad = [i["id"] for i in items
               if len(i.get("sources") or []) == 1 and i["sources"][0]["name"] in link_only
               and (i.get("description") or i.get("eligibility"))]
        if bad:
            errs.append(f"斷言4 link-only 來源卻有 description／eligibility {len(bad)} 筆：{bad[:5]}")
    # 4b. own-summary 來源（條款沒寫能否轉載：只公開名稱、金額、截止日、連結，摘要自己寫）的單一來源項目：
    #     不可有 description、eligibility（extra.curated 的人工清單是我們自己寫的，例外）；
    #     extra 不可有超過 80 字的字串（網址不算）——自由文字原文一律不公開。link-only 的 extra 同樣檢查。
    if attribution is not None:
        own = {a.get("source") for a in attribution if a.get("usage") == "own-summary"}
        restricted = own | {a.get("source") for a in attribution if a.get("usage") == "link-only"}
        single = [i for i in items if len(i.get("sources") or []) == 1 and i["sources"][0]["name"] in restricted]
        bad = [i["id"] for i in single if i["sources"][0]["name"] in own and not (i.get("extra") or {}).get("curated")
               and (i.get("description") or i.get("eligibility"))]
        if bad:
            errs.append(f"斷言4b own-summary 來源卻有 description／eligibility {len(bad)} 筆：{bad[:5]}")
        bad = [i["id"] for i in single if long_extra_text(i.get("extra"))]
        if bad:
            errs.append(f"斷言4c own-summary／link-only 來源的 extra 有超過 {EXTRA_TEXT_MAX} 字的原文 {len(bad)} 筆：{bad[:5]}")
    # 4d. tos_restricted 來源（服務條款禁止自動抓取、使用者知情後決定收錄）的授權列表一定要是 link-only
    if attribution is not None:
        bad = [a.get("source") for a in attribution if a.get("tos_restricted") and a.get("usage") != "link-only"]
        if bad:
            errs.append(f"斷言4d tos_restricted 來源的 usage 不是 link-only：{bad}")
    # 5. AI 加值：有 ai 的項目 title_zh、summary_zh 非空，而且不夾簡體字
    bad = [i["id"] for i in items if "ai" in i and not all(
        isinstance(i["ai"].get(k), str) and i["ai"][k].strip() and not has_simplified(i["ai"][k])
        for k in ("title_zh", "summary_zh"))]
    if bad:
        errs.append(f"斷言5 ai.title_zh／summary_zh 為空或含簡體字 {len(bad)} 筆：{bad[:5]}")
    # 6. 今日精選：id 都存在、都是 active、沒有重複
    if featured is not None:
        status = {i["id"]: i.get("status") for i in items}
        if len(set(featured)) != len(featured):
            errs.append(f"斷言6 meta.featured 有重複 id：{sorted({x for x in featured if featured.count(x) > 1})[:5]}")
        bad = [x for x in featured if status.get(x) != "active"]
        if bad:
            errs.append(f"斷言6 meta.featured 有不存在或非 active 的 id {len(bad)} 筆：{bad[:5]}")
    return errs


# ---- 品質警告（不讓流程失敗；超過門檻就寫進 meta.warnings / run.json，前端顯示成黃條）----
DUP_PAIR_LIMIT = 5          # 同主網域＋標題相似的重複對數
DOMAIN_PROVIDER_LIMIT = 10  # 網域寫法的 provider 筆數
SOURCE_DROP = 0.30          # 來源筆數比上次少這個比例就警告
COVERAGE_DROP = 10          # 覆蓋率掉超過這個百分點就警告
MIN_SOURCE_BASE = 20        # 上次筆數少於這個的小來源不比（少 1 筆就超過 30%，會天天誤報）
MIN_CAT_SIZE = 30           # 筆數少於這個的分類不比覆蓋率（一筆就差 10 個百分點以上）
CAT_NAME = {"credit": "額度", "hackathon": "比賽", "startup": "新創雲端", "deal": "折扣", "checkin": "中國平台積分", "grant": "補助與就業"}
# 這些網域是聚合平台，同網域不代表同一件事（每個黑客松各有自己的頁面）
HOST_PLATFORMS = ("devpost.com", "github.com", "mlh.io", "kaggle.com", "lu.ma", "hackerearth.com",
                  "superteam.fun", "grants.gov", "bhuntr.com", "kktix.com", "kktix.cc", "yourator.co", "competehub.dev", "taiwanjobs.gov.tw",
                  "ttms.etraining.gov.tw")


def _tokens(title, provider):
    import merge        # 延後匯入：merge 依賴 yaml，validate 單獨跑時才需要
    return merge._tokens(title, provider)


def duplicate_pairs(items):
    """同分類、同主網域、標題 token Jaccard ≥ 0.5、而且來源沒有交集的項目對（只看有效項目）。
    也就是「去重本來該併卻沒併」的疑似重複。聚合平台上的頁面（devpost、bhuntr、yourator…）不算。"""
    by_dom = {}
    for i in items:
        if i.get("status") == "gone" or not i.get("url"):
            continue
        dom = registrable_domain(i["url"])
        if not dom or dom.endswith(HOST_PLATFORMS):
            continue
        by_dom.setdefault((i["category"], dom), []).append(i)
    pairs = []
    for grp in by_dom.values():
        toks = [(_tokens(i["title"], i["provider"]), i) for i in grp]
        for a in range(len(toks)):
            for b in range(a + 1, len(toks)):
                (ta, ia), (tb, ib) = toks[a], toks[b]
                if not (ta and tb and len(ta & tb) / len(ta | tb) >= 0.5):
                    continue
                if {x["name"] for x in ia["sources"]} & {x["name"] for x in ib["sources"]}:
                    continue          # 同一來源的相鄰方案（Tier 2 / Tier 3）是刻意不併的，不算重複
                pairs.append((ia["id"], ib["id"]))
    return pairs


def coverage(items):
    """各分類 value、claim_deadline 的覆蓋率（% ，只算有效項目）。寫進 run.json 當下次比較的基準。"""
    out = {}
    for cat in sorted({i["category"] for i in items}):
        act = [i for i in items if i["category"] == cat and i.get("status") == "active"]
        if act:
            out[cat] = {f: round(100 * sum(1 for i in act if i.get(f)) / len(act)) for f in ("value", "claim_deadline")}
    return out


def quality_warnings(items, prev_meta=None, cur_sources=None):
    """回傳給人看的警告字串清單；正常資料下應該是空的。
    prev_meta = 上一次的 run.json（含 sources 各來源筆數、coverage）；cur_sources = 這次各來源狀態（fetch.py 的 status）。
    沒有就略過比較類檢查。"""
    prev_meta = prev_meta or {}
    w = []
    pairs = duplicate_pairs(items)
    if len(pairs) > DUP_PAIR_LIMIT:
        w.append(f"重複疑似 {len(pairs)} 組（同主網域、標題相似），超過門檻 {DUP_PAIR_LIMIT}")
    from scripts import dupes      # 延後匯入，理由同 _tokens
    groups, n_dup, _, dup_rate = dupes.rate(items)
    if dup_rate > dupes.LIMIT:
        w.append(f"重複率 {dup_rate * 100:.1f}%（疑似重複 {n_dup} 筆、{len(groups)} 組），超過門檻 {dupes.LIMIT * 100:.0f}%；"
                 f"跑 python3 scripts/dupes.py 看清單")
    n = sum(1 for i in items if i.get("status") != "gone" and is_domain_provider(i.get("provider")))
    if n > DOMAIN_PROVIDER_LIMIT:
        w.append(f"供應商名稱還是網域寫法的有 {n} 筆，超過門檻 {DOMAIN_PROVIDER_LIMIT}")
    n = sum(1 for i in items if has_tracking(i.get("url")) or any(has_tracking(s.get("url")) for s in i.get("sources", [])))
    if n:
        w.append(f"有 {n} 筆網址帶追蹤或邀請參數（utm、ref 等）")
    bad = [i for i in items if i.get("status") == "active"
           and any(has_contact(i.get(k)) for k in ("title", "description", "eligibility", "value", "location", "validity"))]
    if bad:
        w.append(f"有 {len(bad)} 筆文字欄位含電話或 email 樣式（個資疑慮）：{'、'.join(i['id'][:40] for i in bad[:3])}")
    bad = [i for i in items if i["category"] == "hackathon" and TITLE_BLACKLIST.search(i.get("title") or "")]
    if bad:
        w.append(f"有 {len(bad)} 筆比賽標題疑似測試或內部活動：{'、'.join(i['title'] for i in bad[:3])}")
    prev_src = {s["name"]: s for s in prev_meta.get("sources", [])}
    cur_src = {s["name"]: s for s in cur_sources or []}
    for name, cur in cur_src.items():
        old = prev_src.get(name)
        if not old or old.get("status") != "ok" or cur.get("status") != "ok" or (old.get("count") or 0) < MIN_SOURCE_BASE:
            continue          # 失敗的來源前端已另外顯示；沒有基準就不比
        if cur["count"] < old["count"] * (1 - SOURCE_DROP):
            w.append(f"來源 {name} 筆數從 {old['count']} 掉到 {cur['count']}，少了 {round(100 * (1 - cur['count'] / old['count']))}%")
    old_cov, cov = prev_meta.get("coverage") or {}, coverage(items)
    size = collections.Counter(i["category"] for i in items)
    for cat, fields in cov.items():
        if size[cat] < MIN_CAT_SIZE:
            continue
        for f, pct in fields.items():
            before = (old_cov.get(cat) or {}).get(f)
            if before is not None and before - pct > COVERAGE_DROP:
                w.append(f"{CAT_NAME.get(cat, cat)}的{'價值' if f == 'value' else '截止日'}覆蓋率從 {before}% 掉到 {pct}%")
    return w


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
    shown = data.get("meta", {}).get("warnings") or []
    fresh = quality_warnings(data["items"])
    for x in shown + [f for f in fresh if f not in shown]:
        print("  ⚠", x)
    print(f"  meta.warnings：{len(shown)} 則；重新計算（不含與上次比較）：{len(fresh)} 則")


if __name__ == "__main__":
    main()
