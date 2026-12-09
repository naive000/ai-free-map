#!/usr/bin/env python3
"""重複率：算 active 項目裡「疑似同一件事卻有兩張以上的卡」的比例，並列出疑似重複組。

用法：python3 scripts/dupes.py [data/data.json]    重複率 > 1% 時 exit 1

重複的定義（兩條，任一成立就算同一組）：
  (a) 不同 id，網址正規化後相同
      正規化：去追蹤參數（utm、ref、invite…）、去 #fragment、去尾斜線、全小寫、去 http／www；
      有意義的 query（?id=、UUID=、HIRE_ID=）保留。
  (b) 同分類、標題正規化後相同（NFKC、小寫、去標點空白），而且 provider_key 相同或截止日相同

分辨「看起來像、其實不是」的規則（跟 merge.py 刻意不併的情況一致，不是白名單）：
  - 網址只有網域沒有路徑：太多不同方案共用首頁，不算 (a)
  - (a) 兩筆的來源有交集：同一來源裡相鄰的方案（Tier 2／Tier 3、同頁面的多家優惠）是刻意不併的
  - 學生版與一般版（student_only 不同）：merge 刻意不互併，兩邊都不算
  - 同供應商同標題但場次不同（截止日、開課日、梯次分署各不相同）：同校不同期課程，不算 (b)
  - 截止日都是空的不算「截止日相同」；職缺、課程不同供應商時，截止日相同也不算（不同公司的同名職缺）

重複筆數 ＝ 各組（筆數 − 1）的總和，也就是多出來的卡片數；重複率 ＝ 重複筆數 ÷ active 總數。

另有「同網址＋同分類」資訊檢查（不影響 exit code）：(a) 規則排除了來源有交集的對（同一來源裡的分層方案、同頁多方案），
這裡把它們單獨列出來給人看，分三類：
  - 同方案（merge 應已併）：同供應商、價值文字或美元金額相同、標題相近 —— merge.same_offer 的條件，剩下的代表規則漏了
  - 待人工判斷：同供應商、標題相近，但價值文字不同、標題也沒有分層字樣（Tier／Level／Stage／Cohort／金額…）—— 例如 Auth0 for Startups 與 …Plan
  - 分層／同頁多方案：其餘（Tier 2／Tier 3、同一頁面的多家優惠、OpenCode 模型清單），merge 刻意不併
"""
import collections
import json
import re
import sys
import unicodedata
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch.common import clean_url  # noqa: E402

LIMIT = 0.01                         # 重複率超過這個值：exit 1／品質警告
PERSON_KINDS = {"job", "training"}   # 不同供應商的同名項目不算重複（不同公司的同名職缺）


def norm_url(u):
    """網址正規化。回傳 (key, 有沒有路徑或 query)；沒有網址回 (None, False)。"""
    if not u or not isinstance(u, str):
        return None, False
    p = urllib.parse.urlsplit(clean_url(u.strip()))
    if not p.netloc:
        return None, False
    host = re.sub(r"^www\.", "", p.netloc.lower())
    path = urllib.parse.unquote(p.path).rstrip("/").lower()
    query = "&".join(sorted(q for q in p.query.lower().split("&") if q))
    return host + path + ("?" + query if query else ""), bool(path or query)


def norm_title(t):
    return re.sub(r"[^\w一-鿿]+", "", unicodedata.normalize("NFKC", t or "").lower())


def _sources(it):
    return {s.get("name") for s in it.get("sources") or []}


def _session_differs(a, b):
    """同供應商同標題，但場次明顯不同：截止日、開課日、梯次分署任一項兩邊都有值而且不同。"""
    for get in (lambda i: i.get("claim_deadline"),
                lambda i: (i.get("extra") or {}).get("class_starts"),
                lambda i: (i.get("extra") or {}).get("branch")):
        x, y = get(a), get(b)
        if x and y and x != y:
            return True
    return False


def _pair_reason(a, b, url_a, url_b):
    """a、b 是同分類／同標題或同網址的候選對；回傳重複原因或 None。"""
    if bool(a.get("student_only")) != bool(b.get("student_only")):
        return None
    # (a) 網址相同
    if url_a[0] and url_a[0] == url_b[0] and url_a[1] and not (_sources(a) & _sources(b)):
        return "同網址"
    # (b) 同分類、標題相同
    if a["category"] == b["category"] and norm_title(a["title"]) and norm_title(a["title"]) == norm_title(b["title"]):
        if a.get("provider_key") == b.get("provider_key"):
            return None if _session_differs(a, b) else "同標題同供應商"
        kind = (a.get("extra") or {}).get("kind")
        if (a.get("claim_deadline") and a.get("claim_deadline") == b.get("claim_deadline")
                and kind not in PERSON_KINDS and (b.get("extra") or {}).get("kind") not in PERSON_KINDS):
            return "同標題同截止日"
    return None


def find_dupes(items):
    """只看 active。回傳 (組清單, 重複筆數, active 總數)。組 = {"ids": [...], "reasons": [...]}，穩定排序。"""
    act = sorted((i for i in items if i.get("status") == "active"), key=lambda i: i["id"])
    urls = {i["id"]: norm_url(i.get("url")) for i in act}
    cand = collections.defaultdict(list)       # 候選索引：同網址、同分類同標題
    for i in act:
        if urls[i["id"]][1]:
            cand[("u", urls[i["id"]][0])].append(i)
        if norm_title(i["title"]):
            cand[("t", i["category"], norm_title(i["title"]))].append(i)
    parent = {i["id"]: i["id"] for i in act}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    reasons = collections.defaultdict(set)
    seen = set()
    for grp in cand.values():
        for x in range(len(grp)):
            for y in range(x + 1, len(grp)):
                a, b = grp[x], grp[y]
                if (a["id"], b["id"]) in seen:
                    continue
                seen.add((a["id"], b["id"]))
                r = _pair_reason(a, b, urls[a["id"]], urls[b["id"]])
                if r:
                    parent[find(a["id"])] = find(b["id"])
                    reasons[a["id"]].add(r)
                    reasons[b["id"]].add(r)
    groups = collections.defaultdict(list)
    for i in act:
        groups[find(i["id"])].append(i["id"])
    out = [{"ids": ids, "reasons": sorted(set().union(*(reasons[x] for x in ids)))}
           for ids in groups.values() if len(ids) > 1]
    out.sort(key=lambda g: g["ids"][0])
    return out, sum(len(g["ids"]) - 1 for g in out), len(act)


def rate(items):
    groups, n, total = find_dupes(items)
    return groups, n, total, (n / total if total else 0.0)




def same_url_category(items):
    """只看 active。回傳 (組清單, 多出筆數, active 總數)；組 = {"ids", "kind"}，kind 見模組說明。
    只收 (a) 規則排除掉的對：同分類、同網址（有路徑）、學生旗標相同、來源有交集。"""
    import merge
    act = sorted((i for i in items if i.get("status") == "active"), key=lambda i: i["id"])
    by = collections.defaultdict(list)
    for i in act:
        k, has = norm_url(i.get("url"))
        if has:
            by[(i["category"], k, bool(i.get("student_only")))].append(i)
    out = []
    for grp in by.values():
        if len(grp) < 2:
            continue
        kind = "分層／同頁多方案"
        for x in range(len(grp)):
            for y in range(x + 1, len(grp)):
                a, b = grp[x], grp[y]
                if a.get("provider_key") != b.get("provider_key") or not (_sources(a) & _sources(b)):
                    continue
                ta, tb = merge._tokens(a["title"], a["provider"]), merge._tokens(b["title"], b["provider"])
                if not ta or not tb or len(ta & tb) / len(ta | tb) < 0.5:
                    continue
                same = merge.same_offer(a, b)
                if same:
                    kind = "同方案（merge 應已併）"
                    break
                subset, diff = merge.title_diff(a["title"], b["title"])
                # 一邊的字是另一邊的子集（只多了 Plan、Credits 這類字），而且多的字不是分層字樣或數字
                if kind == "分層／同頁多方案" and subset and not (diff & merge.TIER_WORDS or any(w.isdigit() for w in diff)):
                    kind = "待人工判斷"
            if kind == "同方案（merge 應已併）":
                break
        out.append({"ids": [i["id"] for i in grp], "kind": kind})
    out.sort(key=lambda g: g["ids"][0])
    return out, sum(len(g["ids"]) - 1 for g in out), len(act)


def main():
    p = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "data.json"
    data = json.loads(p.read_text())
    byid = {i["id"]: i for i in data["items"]}
    groups, n, total, r = rate(data["items"])
    involved = sum(len(g["ids"]) for g in groups)
    print(f"重複率 {r * 100:.2f}%：疑似重複 {n} 筆（{len(groups)} 組、涉及 {involved} 筆）÷ active {total} 筆；門檻 {LIMIT * 100:.0f}%")
    for g in groups:
        print(f"  [{'、'.join(g['reasons'])}]")
        for x in g["ids"]:
            it = byid[x]
            print(f"     {x}｜{it['title'][:40]}｜{','.join(s['name'] for s in it['sources'])}｜{it['url'][:70]}")
    sg, sn, st = same_url_category(data["items"])
    print(f"\n[資訊] 同網址＋同分類（含同來源分層方案）：{len(sg)} 組、多出 {sn} 筆 ÷ active {st} 筆 = {sn / st * 100 if st else 0:.2f}%（不影響 exit code）")
    for kind in ("同方案（merge 應已併）", "待人工判斷", "分層／同頁多方案"):
        ks = [g for g in sg if g["kind"] == kind]
        print(f"  {kind}：{len(ks)} 組、多出 {sum(len(g['ids']) - 1 for g in ks)} 筆")
        if kind == "分層／同頁多方案":
            continue
        for g in ks:
            for x in g["ids"]:
                it = byid[x]
                print(f"     {x}｜{it['title'][:40]}｜{','.join(s['name'] for s in it['sources'])}｜{it['url'][:60]}")
            print("     --")
    if r > LIMIT:
        print("✗ 超過門檻")
        sys.exit(1)
    print("✓ 在門檻內")


if __name__ == "__main__":
    main()
