"""合併各來源 item：供應商正規化 → 去重 → 沿用舊 id → 標記過期/消失 → 套用覆核。"""
import re
import unicodedata
from pathlib import Path

import yaml

from fetch.common import slugify, merge_tags, normalize_regions

ROOT = Path(__file__).resolve().parent
PRIORITY = ["freetokens", "aifree", "sourcey", "free_llm", "mnfst", "tokenation",
            "hackathons", "devpost", "freebie_radar"]
GONE_KEEP_DAYS = 7
SUFFIX = re.compile(r"\b(ai|api|apis|inc|labs?|cloud|studio|platform|technologies|tech|io|dev|hq|co|com|llc|ltd)\b")
STOP = set("""free tier tiers plan plans credit credits trial api apis access model models the a an of for and
with to on in new user users account accounts signup sign up limited time offer offers program programs
starter developer developers 免费 免費 额度 額度 每日 签到 簽到 · — - ai llm""".split())


def _norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[^\w一-鿿]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def load_aliases():
    p = ROOT / "aliases.yaml"
    table = yaml.safe_load(p.read_text()) if p.exists() else {}
    m = {}
    for key, names in (table or {}).items():
        k = _base_key(str(key))
        m[k] = k
        for n in names or []:
            m[_base_key(str(n))] = k
    return m


def _base_key(name):
    s = _norm(name)
    s2 = SUFFIX.sub(" ", s)
    s2 = re.sub(r"\s+", " ", s2).strip()
    return (s2 or s).replace(" ", "")


def provider_key(name, aliases):
    """「Cognition (Devin)」「Qoder（阿里）」這類寫法：括號內外任一個在別名表裡就用它。"""
    k = _base_key(name)
    if k in aliases:
        return aliases[k]
    for inner in re.findall(r"[(（]([^)）]+)[)）]", name or ""):
        ik = _base_key(inner)
        if ik in aliases:
            return aliases[ik]
    return k or "unknown"


def _tokens(title, provider):
    pt = set(_norm(provider).split())
    return {t for t in _norm(title).split() if t not in STOP and t not in pt and len(t) > 1}


def _url_key(u):
    u = re.sub(r"^https?://(www\.)?", "", (u or "").lower()).split("?")[0].rstrip("/")
    return u if "/" in u else None   # 只有網域不算（太多不同 offer 共用首頁）


def _prio(src):
    return PRIORITY.index(src) if src in PRIORITY else len(PRIORITY)


def _absorb(base, it):
    """把 it 併進 base（base 優先序較高）。"""
    for k in ("description", "value", "claim_deadline", "validity", "starts_at", "ends_at", "mode",
              "location", "requires_card", "signup", "eligibility", "prize_usd", "url"):
        if base.get(k) in (None, "", []) and it.get(k) not in (None, "", []):
            base[k] = it[k]
    if it.get("score") is not None:
        base["score"] = max(base.get("score") or 0, it["score"])
    base["region"] = normalize_regions(base["region"] + it["region"])
    base["tags"] = merge_tags(base["tags"], it["tags"], limit=14)
    base["refs"] = sorted(set(base["refs"]) | set(it["refs"]))
    base["sources"] += it["sources"]
    for k, v in it.get("extra", {}).items():
        base["extra"].setdefault(k, v)
    if it["review"]["status"] == "verified":
        base["review"]["status"] = "verified"
    base["_generic"] = base["_generic"] and it["_generic"]


def dedupe(items, aliases):
    items = sorted(items, key=lambda x: _prio(x["_source"]))
    groups = {}   # (category, provider_key) -> [merged items]
    for it in items:
        it["provider_key"] = provider_key(it["provider"], aliases)
        bucket = groups.setdefault((it["category"], it["provider_key"]), [])
        toks, uk = _tokens(it["title"], it["provider"]), _url_key(it["url"])
        target = None
        if it["category"] == "hackathon":
            target = next((b for b in bucket if uk and _url_key(b["url"]) == uk), None)
        elif it["_generic"] or not toks:
            cands = [b for b in bucket if b["_source"] != it["_source"]]
            if len(cands) == 1:
                target = cands[0]
            elif cands:
                target = next((b for b in cands if b["_generic"]), None) or \
                         min(cands, key=lambda b: len(_tokens(b["title"], b["provider"])))
        else:
            best, best_j = None, 0.0
            for b in bucket:
                if b["_source"] == it["_source"]:
                    continue        # 同一來源的不同條目不互併
                if uk and _url_key(b["url"]) == uk:
                    best, best_j = b, 1.0
                    break
                bt = _tokens(b["title"], b["provider"])
                if not bt:
                    continue
                j = len(toks & bt) / len(toks | bt)
                if j > best_j:
                    best, best_j = b, j
            if best_j >= 0.5:
                target = best
        if target is None:
            bucket.append(it)
        else:
            _absorb(target, it)
    return [x for b in groups.values() for x in b]


def assign_ids(items, prev_items, today):
    """沿用前一版 id（任一 ref 對得上），新項目產生 id；回傳 (items, 新增 id 集合)。"""
    by_ref = {}
    for p in prev_items:
        for r in p.get("refs", []):
            by_ref.setdefault(r, p)
    used, new_ids = set(), set()
    for it in items:
        prev = next((by_ref[r] for r in it["refs"] if r in by_ref and by_ref[r]["id"] not in used), None)
        if prev:
            it["id"] = prev["id"]
            it["first_seen_at"] = prev.get("first_seen_at", today)
            # 舊項目的 refs 也帶著，避免來源 slug 改名後對不回來
            it["refs"] = sorted(set(it["refs"]) | set(prev.get("refs", [])))
        else:
            base = f"{it['category']}:{it['provider_key']}:{slugify(it['title'], 40)}"
            iid, n = base, 2
            while iid in used:
                iid, n = f"{base}-{n}", n + 1
            it["id"] = iid
            it["first_seen_at"] = today
            new_ids.add(iid)
        used.add(it["id"])
        it["last_seen_at"] = today
        it["gone_at"] = None
    return items, new_ids


def carry_gone(items, prev_items, today, failed_sources):
    """前一版有、這次沒有的項目：來源失敗→原樣沿用；否則標 gone，保留 GONE_KEEP_DAYS 天。"""
    import datetime as dt
    have = {i["id"] for i in items}
    gone_ids = set()
    t = dt.date.fromisoformat(today)
    for p in prev_items:
        if p["id"] in have:
            continue
        srcs = {s["name"] for s in p.get("sources", [])}
        if srcs and srcs <= failed_sources:
            items.append(p)            # 來源掛了，不算消失
            continue
        gone_at = p.get("gone_at") or today
        if (t - dt.date.fromisoformat(gone_at)).days > GONE_KEEP_DAYS:
            continue
        p = dict(p, status="gone", gone_at=gone_at)
        if gone_at == today and p.get("status") != "gone":
            gone_ids.add(p["id"])
        items.append(p)
    return items, gone_ids


def finalize(items, today, reviews):
    for it in items:
        it["region"] = normalize_regions(it.get("region"))      # 保證非空、詞彙固定
        it.pop("_generic", None)
        it.pop("_source", None)
        if it.get("status") != "gone":
            dl = it.get("claim_deadline")
            it["status"] = "expired" if dl and dl < today else "active"
        r = reviews.get(it["id"])
        if r:
            it["review"] = {"status": r.get("status", "pending"), "note": r.get("note"),
                            "reviewed_at": r.get("reviewed_at")}
        it["sources"] = sorted(it["sources"], key=lambda s: _prio(s["name"]))
    items.sort(key=lambda x: (x["category"], x["status"] != "active", x.get("claim_deadline") or "9999", x["title"]))
    return items
