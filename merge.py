"""合併各來源 item：供應商正規化 → 去重 → 沿用舊 id → 標記過期/消失 → 套用覆核。"""
import collections
import datetime as dt
import re
import unicodedata
from pathlib import Path

import yaml

from fetch.common import (slugify, merge_tags, normalize_regions, parse_domain, brand_domains,
                          to_date, today)

ROOT = Path(__file__).resolve().parent
PRIORITY = ["freetokens", "aifree", "sourcey", "free_llm", "mnfst", "tokenation",
            "devpost", "bhuntr", "kktix", "freebie_radar", "kaggle", "superteam", "grants_gov", "nsf",
            "moda_adi", "sbir", "ttms", "taiwanjobs", "nstc", "ida", "yourator",
            "modelscope", "tianchi", "aistudio", "cn_grants", "eu_ft", "innovate_uk", "nlnet", "nedo", "kstartup", "zindi",
            "competehub", "yangmao"]
GONE_KEEP_DAYS = 7
SUFFIX = re.compile(r"\b(ai|api|apis|inc|labs?|cloud|studio|platform|technologies|tech|io|dev|hq|co|com|llc|ltd)\b")
GLUED_SUFFIX = re.compile(r"(labs?|cloud|studio|platform|api|ai|hq|dev|tech)$")   # 網域主名黏在一起的尾綴（inceptionlabs）
STOP = set("""free tier tiers plan plans credit credits trial api apis access model models the a an of for and
with to on in new user users account accounts signup sign up limited time offer offers program programs
starter developer developers 免费 免費 额度 額度 每日 签到 簽到 · — - ai llm""".split())
SERIES_RE = re.compile(r"^(.*?)\s*[\(（]([^()（）]+)[\)）]\s*$")
YAML = ROOT / "aliases.yaml"


def _norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[^\w一-鿿]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _load_yaml():
    return (yaml.safe_load(YAML.read_text()) if YAML.exists() else None) or {}


def load_aliases():
    m = {}
    for key, names in _load_yaml().items():
        if key.startswith("_"):          # _domains 是顯示名稱表，不是別名
            continue
        k = _base_key(str(key))
        m[k] = k
        for n in names or []:
            m[_base_key(str(n))] = k
    return m


def load_domain_names():
    """aliases.yaml 的 _domains：網域（含子網域）→ 可讀的公司名，例如 cloud.google.com → Google Cloud。"""
    return {str(k).lower(): str(v) for k, v in (_load_yaml().get("_domains") or {}).items()}


def _base_key(name):
    s = _norm(name)
    s2 = re.sub(r"\s+", " ", SUFFIX.sub(" ", s)).strip()
    if len(s2.replace(" ", "")) < 3:      # 剝完剩不到 3 個字（b、y、lm）就不剝，避免撞名
        return s.replace(" ", "")
    return s2.replace(" ", "")


def provider_key(name, aliases, known=None):
    """供應商名稱 → 穩定 key。
    網域寫法（docs.cloud.google.com、console.groq.com）：拆子網域、去 TLD、取主名再查別名表。
    「Cognition (Devin)」「Qoder（阿里）」這類寫法：括號內外任一個在別名表裡就用它。
    known = 已出現的非網域寫法 key 集合；主名黏著尾綴（inceptionlabs）時用來還原成 inception。"""
    dom = parse_domain(name)
    if dom:
        main = dom[0]
        for cand in (main, _base_key(main), GLUED_SUFFIX.sub("", main)):
            if cand in aliases:
                return aliases[cand]
        stripped = GLUED_SUFFIX.sub("", main)
        if known is not None and len(stripped) >= 3 and stripped in known:
            return stripped
        return _base_key(main) if len(main) >= 3 else _base_key(".".join(dom[1].split(".")[-2:]).replace(".", " "))
    k = _base_key(name)
    if k in aliases:
        return aliases[k]
    for inner in re.findall(r"[(（]([^)）]+)[)）]", name or ""):
        ik = _base_key(inner)
        if ik in aliases:
            return aliases[ik]
    return k or "unknown"


def _display_name(it, key, domains, shown):
    """網域寫法的供應商 → 可讀名稱。順序：品牌本名表 → _domains 表 → 同 key 的其他寫法（最常見者）→ 主名首字大寫。
    回傳 (名稱, 是否來自 _domains 表)；來自表的名稱要重新算 key（Grafana Labs → grafana，不是 typeform）。"""
    name = it["provider"].strip()
    if name.lower() in brand_domains():
        return brand_domains()[name.lower()], False
    main, host = parse_domain(name)
    for d, label in sorted(domains.items(), key=lambda kv: -len(kv[0])):
        if host == d or host.endswith("." + d):
            return label, True
    if shown.get(key):
        return shown[key].most_common(1)[0][0], False
    first = name.split(".")[0]
    if first.lower() == main and first != main:      # 原本就有大小寫（Fly.io、OCR.space）→ 沿用品牌寫法的主名
        return first, False
    return "-".join(p[:1].upper() + p[1:] for p in main.split("-")), False


def _stem(t):
    """簡單單複數處理：agents→agent、startups→startup、policies→policy。"""
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is")):
        return t[:-1]
    return t


def _tokens(title, provider):
    pt = {_stem(t) for t in _norm(provider).split()}
    out = set()
    for t in _norm(title).split():
        st = _stem(t)
        if t in STOP or st in STOP or st in pt or len(st) <= 1:
            continue
        out.add(st)
    return out


def _htitle(title):
    """黑客松跨平台比對用的標題：大小寫、標點、單複數都抹平，括號內容保留（分站不同不能合）。"""
    s = unicodedata.normalize("NFKC", title or "").lower()
    return " ".join(_stem(t) for t in re.sub(r"[^\w一-鿿]+", " ", s).split())


def _url_key(u):
    u = re.sub(r"^https?://(www\.)?", "", (u or "").lower()).split("?")[0].split("#")[0].rstrip("/")
    return u if "/" in u else None   # 只有網域不算（太多不同 offer 共用首頁）


# 同一個頁面上的額度、新創方案、中國平台積分是同一件事的不同分類寫法（freetokens 的 credit、aifree 的 startup、
# freebie_radar 的 checkin）：網址相同時可以跨這幾個分類互併。黑客松、補助、折扣各有自己的頁面，不跨分類。
URL_FAMILY = {"credit": "resource", "startup": "resource", "checkin": "resource"}


def _fam(cat):
    return URL_FAMILY.get(cat, cat)


def _prio(src):
    return PRIORITY.index(src) if src in PRIORITY else len(PRIORITY)


def _origin(it):
    """同一來源不互併；黑客松的來源是聚合器，所以以「來源＋平台」為單位（devfolio 與 unstop 才能互併）。"""
    return (it["_source"], it["provider"] if it["category"] == "hackathon" else "")


def _related_keys(a, b):
    """跨供應商用網址併項目時，兩家的 key 必須相同或一個是另一個的開頭（linear / linearapp）；
    否則同一個頁面上的別家優惠（PostHog 頁面上的 Chroma 額度）會被誤併。"""
    return a == b or (min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)))


def _dates_match(a, b):
    """同一場活動：開始日或結束日相同；或開始日相差不到 150 天
    （Unstop 的 startsAt 常是報名開放日，比 Devfolio 的活動開始日早兩三個月；同名活動每年一屆，相隔約 365 天）。"""
    sa, sb = to_date(a.get("starts_at")), to_date(b.get("starts_at"))
    ea, eb = to_date(a.get("ends_at")), to_date(b.get("ends_at"))
    if (sa and sa == sb) or (ea and ea == eb):
        return True
    if sa and sb:
        return abs((dt.date.fromisoformat(sa) - dt.date.fromisoformat(sb)).days) < 150
    return False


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
    base["student_only"] = bool(base.get("student_only") or it.get("student_only"))
    base["_generic"] = base["_generic"] and it["_generic"]
    base["_origins"] |= it["_origins"]


def _find_generic_target(it, bucket):
    """標題只剩泛用字（或供應商層級來源）的項目：該供應商只有一個候選就併入；多個就找泛用的或字最少的。"""
    cands = [b for b in bucket if not (b["_origins"] & it["_origins"])]
    if len(cands) == 1:
        return cands[0]
    if cands:
        return next((b for b in cands if b["_generic"]), None) or min(cands, key=lambda b: len(b["_toks"]))
    return None


def _norm_value(v):
    return re.sub(r"\W+", "", unicodedata.normalize("NFKC", v or "").lower())


_USD_AMT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?([kKmM])?")


def _usd_amounts(v):
    """價值文字裡的美元金額集合（$200,000、$200K → 200000）。"""
    out = set()
    for num, suf in _USD_AMT.findall(unicodedata.normalize("NFKC", v or "")):
        try:
            out.add(float(num.replace(",", "")) * {"": 1, "k": 1e3, "m": 1e6}[suf.lower()])
        except ValueError:
            pass
    return out


# 兩個標題的差異裡出現這些字，代表是分層方案（Tier／Level／Stage／Cohort／Scale…），不當同一方案
TIER_WORDS = {"tier", "tiers", "level", "levels", "stage", "cohort", "build", "scale", "start", "seed", "grow", "growth", "prototype",
              "alumni", "batch", "founders", "portfolio", "early", "plus", "pro", "team", "business", "enterprise", "starter",
              "standard", "premium", "basic", "advanced", "lite", "yc", "student", "students"}


def title_diff(a, b):
    """兩個標題的字（含括號裡的，小寫、字母數字）→ (a 是 b 的子集或相反, 差異字集合)。"""
    wa, wb = set(re.findall(r"\w+", unicodedata.normalize("NFKC", a or "").lower())), set(re.findall(r"\w+", unicodedata.normalize("NFKC", b or "").lower()))
    return (wa <= wb or wb <= wa), wa ^ wb


# 標題差異裡「只是描述」的贅字：差異只剩這些字（或供應商名、或價值文字裡本來就有的字）才算同一方案的不同寫法。
FILLER_WORDS = {"program", "programs", "programme", "startup", "startups", "credit", "credits", "plan", "plans", "offer", "offers",
                "qualifying", "eligible", "official", "for", "the", "a", "an", "of", "and", "to", "with", "in", "on", "free"}


def _full_url(u):
    """含 query 的網址正規化（去協定、www、#、結尾斜線）。同方案比對要用完整網址：
    TTMS 這類站只靠 ?UUID= 區分不同班，去掉 query 會把不同期的班當同一頁。"""
    return re.sub(r"^https?://(www\.)?", "", (u or "").strip().lower()).split("#")[0].rstrip("/")


def _words(s):
    return {_stem(w) for w in re.findall(r"\w+", unicodedata.normalize("NFKC", s or "").lower())}


def _descriptive_only_diff(b, it, bvals, ivals):
    """兩個標題的差異字（去掉供應商名、贅字、價值文字裡本來就有的字）必須是空的。
    Spring／Fall、2026／2027、地名這類「只差一個有區別力的字」就不合併。"""
    prov = {_stem(t) for t in _norm(b["provider"]).split()} | {_stem(t) for t in _norm(it["provider"]).split()}
    allowed = prov | {_stem(w) for w in FILLER_WORDS}
    for v in bvals + ivals:
        allowed |= _words(v)
    diff = _words(b["title"]) ^ _words(it["title"])
    return not (diff - allowed)


def same_offer(b, it):
    """同一來源、同供應商、同分類、同網址（呼叫端已確認）的兩筆，是不是同一個方案被來源列了兩次（Redis Startup Program 與
    Free Redis for Qualifying Startups、Databricks for Startups Program 與 …Credits）。
    證據要夠硬才合併：
      - 完整網址（含 query）相同；開始日、結束日、截止日兩邊都有值時必須相同（TTMS 同名不同期的班不能併）；
      - 價值文字正規化後相同、或美元金額（prize_usd 或價值文字裡的 $ 金額）相同，而且標題 token Jaccard ≥ 0.5；
      - 標題差異只有描述性贅字（供應商名、Program／Credits／for…，或價值文字裡本來就有的字）；
        Spring／Fall、年份、地名這類有區別力的字不算贅字。
    分層方案（Tier 2／Tier 3、Scale／Start level、不同 cohort）金額或價值文字不同，不會被併。
    判不準的（Auth0 for Startups 與 …Plan：沒有金額、價值文字不同）刻意不併，由 scripts/dupes.py 列出供人看。"""
    if b["provider_key"] != it["provider_key"]:
        return False
    burls = {_full_url(b.get("url"))} | {_full_url(s.get("url")) for s in b.get("sources") or [] if s.get("url")}
    if _full_url(it.get("url")) not in burls:
        return False
    for k in ("claim_deadline", "starts_at", "ends_at"):
        if b.get(k) and it.get(k) and b[k] != it[k]:
            return False
    tb = b.get("_toks") or _tokens(b["title"], b["provider"])
    ti = it.get("_toks") or _tokens(it["title"], it["provider"])
    if not tb or not ti:
        return False
    bvals = [b.get("value")] + [s.get("value") for s in b.get("sources") or []]
    ivals = [it.get("value")] + [s.get("value") for s in it.get("sources") or []]
    same_val = bool({_norm_value(x) for x in ivals} & {_norm_value(x) for x in bvals} - {""})
    amt_b = {b["prize_usd"]} if b.get("prize_usd") else set()
    amt_i = {it["prize_usd"]} if it.get("prize_usd") else set()
    for x in bvals:
        amt_b |= _usd_amounts(x)
    for x in ivals:
        amt_i |= _usd_amounts(x)
    same_amt = bool(amt_b) and amt_b == amt_i
    if not (same_val or same_amt):
        return False
    if title_diff(b["title"], it["title"])[1] & TIER_WORDS:
        return False
    if not _descriptive_only_diff(b, it, bvals, ivals):
        return False
    return len(tb & ti) / len(tb | ti) >= 0.5


def dedupe(items, aliases):
    items = sorted(items, key=lambda x: _prio(x["_source"]))
    domains = load_domain_names()

    # 先決定每筆的 provider_key；網域寫法要等非網域寫法都算完（可用來還原 inceptionlabs → inception、取可讀名稱）
    known, shown = set(), collections.defaultdict(collections.Counter)
    for it in items:
        if not parse_domain(it["provider"]):
            it["provider_key"] = provider_key(it["provider"], aliases)
            known.add(it["provider_key"])
            shown[it["provider_key"]][it["provider"]] += 1
    for it in items:
        if parse_domain(it["provider"]):
            it["provider_key"] = provider_key(it["provider"], aliases, known)
            label, from_table = _display_name(it, it["provider_key"], domains, shown)
            if from_table:
                it["provider_key"] = provider_key(label, aliases, known)
            it["provider"] = label
    for it in items:
        it["_origins"] = {_origin(it)}
        it["_toks"] = _tokens(it["title"], it["provider"])
    # 同一個來源裡，「標題完全一樣的對應項目出現在優先序更高的來源」者先處理：
    # 否則標題相近的兄弟方案（AWS Activate AI Credits 與 AWS Activate Credits）會搶走對應位置，
    # 真正同名的那筆落單，變成兩張一樣的卡。
    seen_titles = collections.defaultdict(set)         # 來源名 -> {(分類, provider_key, 學生版, 正規化標題)}
    tkey = lambda it_: (it_["category"], it_["provider_key"], bool(it_.get("student_only")), _htitle(it_["title"]))  # noqa: E731
    for it in items:
        seen_titles[it["_source"]].add(tkey(it))
    earlier = {}
    for src in sorted(seen_titles, key=_prio):
        earlier[src] = set().union(*(seen_titles[o] for o in seen_titles if _prio(o) < _prio(src)), set())
    items.sort(key=lambda it_: (_prio(it_["_source"]), 0 if tkey(it_) in earlier[it_["_source"]] else 1))

    out = []
    buckets = collections.defaultdict(list)    # (category, provider_key, student_only) -> [merged]
    by_url = collections.defaultdict(list)     # (category 家族, url_key, student_only) -> [merged]，跨供應商
    by_title = collections.defaultdict(list)   # 黑客松：標題 -> [merged]，跨平台

    def register(t, it_):
        u = _url_key(it_["url"])
        k = (_fam(t["category"]), u, bool(t.get("student_only")))
        if u and t not in by_url[k]:
            by_url[k].append(t)

    for it in items:
        cat, uk = it["category"], _url_key(it["url"])
        so = bool(it.get("student_only"))      # 學生版與一般版不互併（否則一般方案會被當成限學生而預設隱藏）
        bucket = buckets[(cat, it["provider_key"], so)]
        toks = it["_toks"]
        target = None
        # 1. 網址相同（跨供應商；同一來源的不同條目不互併）
        if uk:
            target = next((b for b in by_url[(_fam(cat), uk, so)]
                           if not (b["_origins"] & it["_origins"]) and _related_keys(b["provider_key"], it["provider_key"])), None)
        # 1b. 同一來源把同一個方案列了兩次：同網址、同供應商、價值相同、標題相近（見 same_offer）
        if target is None and uk and cat != "hackathon":
            target = next((b for b in by_url[(_fam(cat), uk, so)] if (b["_origins"] & it["_origins"]) and same_offer(b, it)), None)
        # 2. 黑客松：正規化標題相同，且開始日或結束日相同（devfolio ↔ unstop ↔ devpost）
        if target is None and cat == "hackathon" and len(_htitle(it["title"]).split()) >= 2:
            target = next((b for b in by_title[_htitle(it["title"])]
                           if not (b["_origins"] & it["_origins"]) and _dates_match(b, it)), None)
        # 3. 其餘類別：同供應商下標題 token Jaccard ≥ 0.5，或泛用標題併入
        if target is None and cat != "hackathon":
            if it["_generic"] or not toks:
                target = _find_generic_target(it, bucket)
            else:
                best, best_j = None, 0.0
                for b in bucket:
                    if b["_origins"] & it["_origins"] or not b["_toks"]:
                        continue
                    j = len(toks & b["_toks"]) / len(toks | b["_toks"])
                    if j > best_j:
                        best, best_j = b, j
                if best_j >= 0.5:
                    target = best
                else:
                    # 泛用標題（剩下 0 個有意義字）的既有項目也能被併入，但每個泛用項目只收一個具體標題
                    gen = [b for b in bucket if not b["_toks"] and not (b["_origins"] & it["_origins"])]
                    if len(gen) == 1 and not any(b["_toks"] and not (b["_origins"] & it["_origins"]) for b in bucket):
                        target = gen[0]
                        target["_toks"] = set(toks)      # 之後的項目拿具體標題去比，不會再整批被泛用項目吞掉
        if target is None:
            bucket.append(it)
            out.append(it)
            target = it
            if cat == "hackathon":
                by_title[_htitle(it["title"])].append(it)
        else:
            _absorb(target, it)
        register(target, it)
    return merge_series(out)


def _series_organizer(it):
    return _norm((it.get("extra") or {}).get("organizer") or it["provider"])


def merge_series(items):
    """同主辦方、同系列名、括號裡只差城市／分站的黑客松 → 合併成一筆，分站放 extra.editions。
    括號內有數字（年份、獎金、第幾屆）不當分站；至少兩個不同分站才合併。"""
    groups = collections.defaultdict(list)
    for it in items:
        if it["category"] != "hackathon":
            continue
        m = SERIES_RE.match(it["title"])
        if m and len(m.group(1)) >= 3 and not re.search(r"\d", m.group(2)):
            groups[(_norm(m.group(1)), _series_organizer(it))].append((it, m.group(1).strip(), m.group(2).strip()))
    drop = set()
    t = today()
    for members in groups.values():
        if len({x[2].lower() for x in members}) < 2:
            continue
        members.sort(key=lambda x: (x[0]["claim_deadline"] or "9999", x[0]["title"]))
        base = members[0][0]
        series = members[0][1]
        its = [x[0] for x in members]
        eds = [{"title": x[0]["title"], "url": x[0]["url"], "location": x[0].get("location"),
                "claim_deadline": x[0]["claim_deadline"]} for x in members]
        top = max(its, key=lambda x: x.get("prize_usd") or 0)
        for o in its[1:]:
            _absorb(base, o)
            drop.add(id(o))
        base["title"] = series
        if top.get("prize_usd"):
            base["value"], base["prize_usd"] = top["value"], top["prize_usd"]
        dls = sorted(x["claim_deadline"] for x in its if x["claim_deadline"])
        base["claim_deadline"] = next((d for d in dls if d >= t), dls[-1] if dls else None)
        starts = [x["starts_at"] for x in its if x.get("starts_at")]
        ends = [x["ends_at"] for x in its if x.get("ends_at")]
        base["starts_at"], base["ends_at"] = (min(starts) if starts else None), (max(ends) if ends else None)
        locs = {x.get("location") for x in its}
        base["location"] = locs.pop() if len(locs) == 1 else None
        modes = {x.get("mode") for x in its}
        base["mode"] = modes.pop() if len(modes) == 1 else None
        base["url"] = next((e["url"] for e in eds if e["claim_deadline"] == base["claim_deadline"]), base["url"])
        parts = [x["extra"].get("participants") for x in its if x["extra"].get("participants")]
        base["extra"]["editions"] = eds
        if parts:
            base["extra"]["participants"] = sum(parts)
    return [x for x in items if id(x) not in drop]


def assign_ids(items, prev_items, today):
    """沿用前一版 id（任一 ref 對得上），新項目產生 id；回傳 (items, 新增 id 集合)。"""
    by_ref = collections.defaultdict(list)     # ref -> [前一版項目]；舊項目帶著別筆併進來的 ref，同一個 ref 可能對到好幾筆
    for p in prev_items:
        for r in p.get("refs", []):
            by_ref[r].append(p)
    used, new_ids = set(), set()
    for it in items:
        base = f"{it['category']}:{it['provider_key']}:{slugify(it['title'], 40)}"
        # 候選：任一 ref 對得上、id 還沒被別筆用掉的前一版項目。重疊 ref 多者優先，再來 id 剛好等於這筆的 id 者優先，
        # 否則兄弟方案（AWS Activate Credits／AWS credits for AI startups）會因舊的 refs 殘留而每天被當成新增。
        cands = {}
        for r in it["refs"]:
            for p in by_ref.get(r, ()):
                if p["id"] not in used:
                    cands.setdefault(p["id"], p)
        prev = min(cands.values(), key=lambda p: (-len(set(it["refs"]) & set(p.get("refs", []))), p["id"] != base),
                   default=None) if cands else None
        if prev:
            it["id"] = prev["id"]
            it["first_seen_at"] = prev.get("first_seen_at", today)
            # 舊項目的 refs 也帶著，避免來源 slug 改名後對不回來
            it["refs"] = sorted(set(it["refs"]) | set(prev.get("refs", [])))
        else:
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


def drop_removed_sources(prev_items, known):
    """前一版 data.json 的項目：來源已經不在目前的來源清單（known）裡的處理。
    所有來源都已移除（例如授權有問題而拿掉的 hackathons）→ 整筆丟掉，不保留 GONE_KEEP_DAYS 天的「消失」狀態，
    也不算當日「消失」；只部分來源移除 → 保留項目，把已移除來源的 sources／refs 拿掉（不留舊來源的內容）。
    回傳 (清理後的前一版項目, 被整筆丟掉的 id 集合)。沒有 sources 的項目原樣保留。"""
    known = set(known)
    kept, dropped = [], set()
    for p in prev_items:
        srcs = p.get("sources") or []
        names = {s.get("name") for s in srcs}
        if srcs and not (names & known):
            dropped.add(p["id"])
            continue
        refs = [r for r in p.get("refs", []) if r.split(":", 1)[0] in known]
        if len(refs) != len(p.get("refs", [])) or any(n not in known for n in names):
            p = dict(p, sources=[s for s in srcs if s.get("name") in known], refs=refs or p.get("refs", []))
        kept.append(p)
    return kept, dropped


def carry_gone(items, prev_items, today, failed_sources):
    """前一版有、這次沒有的項目：來源失敗→原樣沿用；否則標 gone，保留 GONE_KEEP_DAYS 天。"""
    import datetime as dt
    have = {i["id"] for i in items}
    have_refs = {r for i in items for r in i.get("refs", [])}
    gone_ids = set()
    t = dt.date.fromisoformat(today)
    for p in prev_items:
        if p["id"] in have:
            continue
        if p.get("refs") and set(p["refs"]) <= have_refs:
            continue                   # 被別筆合併掉了（去重規則變嚴、黑客松分站併成系列），不算消失
        srcs = {s["name"] for s in p.get("sources", [])}
        if srcs and srcs <= failed_sources:
            items.append(p)            # 來源掛了，不算消失
            continue
        gone_at = p.get("gone_at") or today
        if (t - dt.date.fromisoformat(gone_at)).days > GONE_KEEP_DAYS:
            continue
        newly = p.get("status") != "gone"          # 要在覆寫 status 之前判斷，否則「本次消失」永遠是 0
        p = dict(p, status="gone", gone_at=gone_at)
        if gone_at == today and newly:
            gone_ids.add(p["id"])
        items.append(p)
    return items, gone_ids


def finalize(items, today, reviews):
    for it in items:
        it["region"] = normalize_regions(it.get("region"))      # 保證非空、詞彙固定
        it["student_only"] = bool(it.get("student_only"))
        for k in ("_generic", "_source", "_origins", "_toks"):
            it.pop(k, None)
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
