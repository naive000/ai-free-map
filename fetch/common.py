"""轉接器共用工具：HTTP（含本機快取）、日期、slug、item 建構。"""
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache"
UA = "ai-intel-dashboard/2.0 (+https://github.com)"
OFFLINE = os.environ.get("AIINTEL_OFFLINE") == "1"   # 1 = 只讀 .cache，不連網（開發用）
TZ = dt.timezone(dt.timedelta(hours=8))               # 「今天」以台灣時間計


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def today():
    override = os.environ.get("AIINTEL_TODAY")         # 測試用：假裝今天是某天
    return override or dt.datetime.now(TZ).date().isoformat()


def http_get(url, timeout=60, retries=2, binary=False):
    """GET 並寫入 .cache；AIINTEL_OFFLINE=1 時直接讀快取。"""
    CACHE.mkdir(exist_ok=True)
    key = CACHE / hashlib.sha1(url.encode()).hexdigest()
    if OFFLINE:
        if not key.exists():
            raise RuntimeError(f"離線模式但沒有快取：{url}")
        raw = key.read_bytes()
        return raw if binary else raw.decode("utf-8")
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            key.write_bytes(raw)
            return raw if binary else raw.decode("utf-8")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"GET {url} 失敗：{last}")


def get_json(url, **kw):
    return json.loads(http_get(url, **kw))


def raw_gh(repo, path, branch="main"):
    return f"https://raw.githubusercontent.com/{repo}/{branch}/{path}"


def slugify(s, maxlen=48):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[^\w一-鿿]+", "-", s).strip("-")
    return s[:maxlen].strip("-") or "x"


_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def to_date(s):
    """任意 ISO-ish 字串 → YYYY-MM-DD（UTC 時間轉台灣日期）；抓不到回 None。"""
    if not s or not isinstance(s, str):
        return None
    try:
        if "T" in s:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
            if d.tzinfo:
                d = d.astimezone(TZ)
            return d.date().isoformat()
    except ValueError:
        pass
    m = _DATE.search(s)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def short_value(s, maxlen=90):
    """長的額度說明 → 卡片用的短句：取第一個分號／括號前的片段。"""
    s = clean(s)
    if not s:
        return None
    head = re.split(r"\s*(?:;|；| \(|（| — | - )\s*", s, maxsplit=1)[0]
    return clean(head if len(head) >= 4 else s, maxlen)


def clean(s, maxlen=None):
    if s is None:
        return None
    s = re.sub(r"<[^>]+>", "", str(s))
    s = re.sub(r"\s+", " ", s).strip()
    if maxlen and len(s) > maxlen:
        s = s[: maxlen - 1].rstrip() + "…"
    return s or None


# ---- 受眾排除：學生、教師、K-12 ----
_CJK_EDU = r"学生|學生|教师|教師|老师|老師|教育公益|中小学|中小學"
STUDENT_CORE = re.compile(
    r"\b(students?|teachers?|educators?|k-?12|classrooms?)\b|" + _CJK_EDU, re.I)
EDU_PLAN = re.compile(
    r"\bfor education\b|\beducation(al)? (plan|pricing|program|discount|offer|edition)\b|\bedu (plan|pricing|discount)\b|"
    r"\beducation\s*$", re.I)
MIXED_AUDIENCE = re.compile(
    r"\b(startups?|maintainers?|developers?|researchers?|nonprofits?|open[- ]source|oss|everyone|anyone)\b|新用[户戶]|新人", re.I)
# 描述資格的句子：只有「限／僅限／must be／only」這類語氣才算只限學生，避免誤殺「no student verification needed」
STUDENT_ELIG = re.compile(
    r"^\W*(verified |current |enrolled |eligible |full-time )*(students?|teachers?|educators?|k-?12|faculty)\b|"
    r"\b(students?|teachers?|educators?|k-?12|faculty)( and (students?|teachers?|educators?|faculty))? (only|exclusively)\b|"
    r"\b(only|exclusively|limited to|restricted to|must be|available to|open to)( (an?|the|verified|current|enrolled|active|eligible|full-time))* "
    r"(students?|teachers?|educators?|k-?12|faculty)\b|"
    r"(僅|仅)?限(學生|学生|教師|教师|老師|老师)", re.I)


def is_student_only(*texts, edu=True):
    """標題／價值這類短欄位：出現學生、教師、K-12、教育方案字樣就視為不收。
    標題同時點名新創、開發者、維護者等其他對象的混合方案（edu=True 時）放行。"""
    for t in texts:
        if not t:
            continue
        if STUDENT_CORE.search(t) or (edu and EDU_PLAN.search(t)):
            if edu and MIXED_AUDIENCE.search(t):
                continue
            return True
    return False


def is_student_eligibility(text):
    """資格說明句：只限學生／教師／K-12。"""
    return bool(text and STUDENT_ELIG.search(text))


def is_excluded_item(it):
    """轉接器輸出的 item 是否該排除（fetch.py 對所有來源統一套用）。"""
    edu = it.get("category") != "hackathon"
    return is_student_only(it.get("title"), it.get("value"), edu=edu) or is_student_eligibility(it.get("eligibility"))


# ---- 信用卡判斷 ----
NO_CARD = re.compile(r"\bno (credit |payment )?card\b|\bwithout (a |any )?(credit |payment )?card\b|\bcard (is )?not required\b", re.I)
NEEDS_CARD = re.compile(
    r"(credit|payment|debit) card (is )?(required|needed|on file)|\brequires? (verifying )?(a |an )?(valid )?(credit |payment |debit )?card\b|"
    r"\bcard (is )?required\b|\bneeds? a card\b", re.I)


def card_required(text):
    """文字 → True / False / None（判斷不出來就 None，不預設）。"""
    if not text:
        return None
    if NO_CARD.search(text):
        return False
    if NEEDS_CARD.search(text):
        return True
    return None


# ---- URL：去掉邀請碼／追蹤參數 ----
_TRACK_EXACT = {"ref", "referrer", "referrer_id", "referral", "referral_code", "refcode", "ref_code", "via", "aff",
                "affiliate", "invite", "invite_code", "invitecode", "invitation", "invitation_code", "gclid", "fbclid"}
_TRACK_PREFIX = ("utm_", "aff_", "affiliate_", "invite")
_KEEP_REF_HOSTS = ("github.com", "gitlab.com", "huggingface.co")   # 這些網站的 ref= 是分支／版本，不是推薦碼


def clean_url(u):
    if not u or not isinstance(u, str) or "?" not in u:
        return u
    parts = urllib.parse.urlsplit(u)
    keep_ref = any(parts.netloc.lower().endswith(h) for h in _KEEP_REF_HOSTS)
    kept = []
    for pair in parts.query.split("&"):
        k = pair.split("=", 1)[0].lower()
        if k == "ref" and keep_ref:
            kept.append(pair)
        elif k in _TRACK_EXACT or k.startswith(_TRACK_PREFIX):
            continue
        elif pair:
            kept.append(pair)
    return urllib.parse.urlunsplit(parts._replace(query="&".join(kept)))


# ---- 地區 ----
REGION_MAP = {
    "global": "global", "worldwide": "global", "cn": "china", "china": "china", "in": "india", "india": "india",
    "us": "us", "usa": "us", "united states": "us", "ca": "canada", "canada": "canada",
    "gb": "uk", "uk": "uk", "united kingdom": "uk", "tw": "taiwan", "taiwan": "taiwan",
    "unknown": "unknown", "other": "other", "multi": "multi",
}
MULTI_THRESHOLD = 5          # 超過這個國家數（但不到 150）就收斂成 multi
GLOBAL_THRESHOLD = 150       # 國家清單 ≥150 視為全球


def normalize_regions(regions):
    """任意 region 清單 → 小而固定的詞彙：global/china/india/us/canada/uk/taiwan/multi/other/unknown。"""
    raw = {str(r).strip().lower() for r in (regions or []) if r and str(r).strip()}
    if not raw:
        return ["unknown"]
    if "global" in raw or "worldwide" in raw or len(raw) >= GLOBAL_THRESHOLD:
        return ["global"]
    if len(raw) > MULTI_THRESHOLD:
        return ["multi"]
    out = {REGION_MAP.get(r, "other") for r in raw}
    if len(out) > 1:
        out.discard("unknown")
    return sorted(out)


# ---- tags ----
PLATFORM_TAGS = ("devpost", "unstop", "devfolio", "mlh", "kaggle", "dorahacks", "hackerearth", "hackquest", "lablab", "taikai")
# 身分／科系類：不當 tag，改寫進 eligibility
IDENTITY_TAGS = {"undergraduate", "postgraduate", "graduate", "engineering students", "law", "medical", "management",
                 "arts, commerce, sciences & others", "school students", "students", "student", "fresher", "freshers",
                 "experienced professionals", "professionals", "working professionals"}
JUNK_TAGS = {"all", "other", "others", "n/a", "none"}


def merge_tags(*lists, limit=12):
    """依原順序去重；平台標籤（devpost、unstop、kaggle…）排最前，不會被截掉。"""
    seen, tags = set(), []
    for lst in lists:
        for t in lst or []:
            t = (t or "").strip().lower()
            if t and t not in seen:
                seen.add(t)
                tags.append(t)
    plat = [t for t in tags if t in PLATFORM_TAGS]
    return (plat + [t for t in tags if t not in PLATFORM_TAGS])[:limit]


def split_tags(tags):
    """回傳 (一般 tags, 身分標籤清單)。垃圾標籤直接丟掉。"""
    keep, ident = [], []
    for t in tags or []:
        k = (t or "").strip().lower()
        if not k or k in JUNK_TAGS:
            continue
        (ident if k in IDENTITY_TAGS else keep).append(k)
    return keep, ident


def make_item(*, source, ref, category, title, provider, url, fetched_at,
              value=None, description=None, claim_deadline=None, validity=None,
              starts_at=None, ends_at=None, region=None, mode=None, location=None,
              requires_card=None, signup=None, tags=None, score=None, prize_usd=None,
              eligibility=None, extra=None, verified_at=None, src_status=None,
              src_url=None, review_status="pending", generic=False):
    """轉接器輸出的單一來源 item（merge 前）。generic=True 代表供應商層級的泛用條目。"""
    tags, ident = split_tags(tags)
    eligibility = clean(eligibility, 500)
    if not eligibility and ident:
        eligibility = clean("適用對象：" + "、".join(dict.fromkeys(ident)), 500)
    url, src_url = clean_url(url), clean_url(src_url)
    return {
        "category": category,
        "title": clean(title, 160) or provider,
        "provider": clean(provider, 80) or "?",
        "description": clean(description, 1200),
        "value": short_value(value),
        "url": url or src_url or "",
        "claim_deadline": to_date(claim_deadline) if claim_deadline else None,
        "validity": clean(validity, 160),
        "starts_at": starts_at,
        "ends_at": ends_at,
        "region": normalize_regions(region),
        "mode": mode,
        "location": clean(location, 160),
        "requires_card": requires_card,
        "signup": signup,
        "tags": merge_tags(tags, limit=12),
        "score": score,
        "prize_usd": prize_usd,
        "eligibility": eligibility,
        "extra": extra or {},
        "refs": [f"{source}:{ref}"],
        "review": {"status": review_status, "note": None, "reviewed_at": None},
        "_generic": generic,
        "_source": source,
        "sources": [{
            "name": source,
            "url": src_url or url,
            "ref": str(ref),
            "value": clean(value, 220),
            "verified_at": verified_at,
            "status": src_status,
            "fetched_at": fetched_at,
        }],
    }
