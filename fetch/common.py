"""轉接器共用工具：HTTP（含本機快取）、日期、slug、item 建構。"""
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import time
import unicodedata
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


STUDENT_WORDS = re.compile(r"\b(student|students|k-12|edu(cation)? plan|university students?)\b", re.I)


def is_student_only(*texts):
    return any(t and STUDENT_WORDS.search(t) for t in texts)


def make_item(*, source, ref, category, title, provider, url, fetched_at,
              value=None, description=None, claim_deadline=None, validity=None,
              starts_at=None, ends_at=None, region=None, mode=None, location=None,
              requires_card=None, signup=None, tags=None, score=None, prize_usd=None,
              eligibility=None, extra=None, verified_at=None, src_status=None,
              src_url=None, review_status="pending", generic=False):
    """轉接器輸出的單一來源 item（merge 前）。generic=True 代表供應商層級的泛用條目。"""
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
        "region": sorted(set(region or [])),
        "mode": mode,
        "location": clean(location, 160),
        "requires_card": requires_card,
        "signup": signup,
        "tags": sorted({t.strip().lower() for t in (tags or []) if t and t.strip()})[:12],
        "score": score,
        "prize_usd": prize_usd,
        "eligibility": clean(eligibility, 500),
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
