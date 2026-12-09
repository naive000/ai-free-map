"""轉接器共用工具：HTTP（含本機快取）、日期、slug、item 建構。"""
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache"
UA = "ai-intel-dashboard/2.0 (+https://github.com/naive000/ai-free-map)"
OFFLINE = os.environ.get("AIINTEL_OFFLINE") == "1"   # 1 = 只讀 .cache，不連網（開發用）
TZ = dt.timezone(dt.timedelta(hours=8))               # 「今天」以台灣時間計
DEFAULT_TIMEOUT = 30       # http_get／post_json／post_form 單次請求逾時秒數（要更久的轉接器自己帶 timeout=）
PRIVATE_TEXT = CACHE / "private_text.json"   # own-summary 來源的原文（description／eligibility）：只留本機，供 enrich 組 prompt


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def today():
    override = os.environ.get("AIINTEL_TODAY")         # 測試用：假裝今天是某天
    return override or dt.datetime.now(TZ).date().isoformat()


def load_private_text():
    """讀 .cache/private_text.json：{"<來源>:<ref>": {"description":…, "eligibility":…}}；沒有或壞掉回 {}。"""
    try:
        d = json.loads(PRIVATE_TEXT.read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def save_private_text(d):
    """原子寫入 .cache/private_text.json（.cache/ 已 gitignore，不會公開）。"""
    CACHE.mkdir(exist_ok=True)
    tmp = PRIVATE_TEXT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n")
    os.replace(tmp, PRIVATE_TEXT)


def cache_write(path, raw):
    """原子寫入 .cache：先寫唯一名稱的暫存檔再 os.replace，逾時後還留在背景的執行緒不會留下寫到一半的快取。"""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


class Redirected(RuntimeError):
    """http_get(follow_redirects=False) 收到 3xx：由呼叫端決定要不要跟（fetch/restricted.py 用）。"""

    def __init__(self, url, code, location):
        super().__init__(f"GET {url} 回 {code}，轉址到 {location}")
        self.url, self.code, self.location = url, code, location


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirect)


def http_get(url, timeout=DEFAULT_TIMEOUT, retries=2, binary=False, headers=None, follow_redirects=True):
    """GET 並寫入 .cache；AIINTEL_OFFLINE=1 時直接讀快取。headers 可覆寫預設（例如 {"User-Agent": BROWSER_UA}）。
    follow_redirects=False：不自動跟隨轉址，收到 3xx 就丟 Redirected（不重試）。"""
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
            hdr = {"User-Agent": UA, "Accept-Encoding": "gzip"}
            hdr.update(headers or {})
            req = urllib.request.Request(url, headers=hdr)
            opener = urllib.request.urlopen if follow_redirects else _NO_REDIRECT_OPENER.open
            with opener(req, timeout=timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            cache_write(key, raw)
            return raw if binary else raw.decode("utf-8")
        except urllib.error.HTTPError as e:
            if not follow_redirects and 300 <= e.code < 400:
                loc = e.headers.get("Location") if e.headers else None
                e.close()
                raise Redirected(url, e.code, loc or "") from None
            last = e
            time.sleep(2 * (i + 1))
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"GET {url} 失敗：{last}")


SNAP_DIR = ROOT / "data" / "sources"        # 各來源上一份輸出（fetch.py 每次成功後寫入）


def item_ref(it):
    """make_item 產生的 item → 來源內的 ref（不含 'source:' 前綴）。"""
    srcs = it.get("sources") or []
    if srcs and srcs[0].get("ref") is not None:
        return str(srcs[0]["ref"])
    return str((it.get("refs") or [""])[0]).split(":", 1)[-1]


def previous_items(name, pred=None):
    """上一份快照（data/sources/<name>.json）裡符合 pred(item) 的項目，給「部分失敗時沿用舊資料」用。
    已過截止日的不沿用（和新抓時一樣會被丟掉）；快照不存在或壞掉回 []。"""
    try:
        items = json.loads((SNAP_DIR / f"{name}.json").read_text())
    except (OSError, ValueError):
        return []
    if not isinstance(items, list):
        return []
    day = today()
    return [it for it in items if isinstance(it, dict) and (pred is None or pred(it))
            and not (it.get("claim_deadline") and it["claim_deadline"] < day)]


CARRY_DAYS = 14             # 滑動視窗來源：上一份快照有、這次沒抓到的職缺，最多沿用幾天
CARRY_MAX_TOTAL = 120       # 沿用後的輸出總數上限（超過丟最舊的）


def carry_window(name, fresh, max_days=CARRY_DAYS, max_total=CARRY_MAX_TOTAL, exclude_refs=()):
    """滑動視窗來源（只取排序前 N 筆，例如 yourator、taiwanjobs）：職缺只是排序掉出視窗，不該被當成「消失」。
    上一份快照有、這次沒抓到、而且掉出視窗還沒超過 max_days 天的項目沿用進輸出；輸出總數不超過 max_total
    （超過時先丟掉出視窗最久的、同天再丟較舊的沿用項）。
    天數從「第一次掉出視窗的那天」起算：被沿用的項目在 extra.dropped_on 記下第一次沒抓到的日期（之後沿用時保持原值，
    所以是穩定值，不會每天變）；重新回到視窗（這次又抓到）就把 dropped_on 拿掉。快照裡沒有 dropped_on 的補今天。
    extra.first_fetched 是首次進快照的日期：新項目寫入今天，已在快照裡的沿用舊值，快照裡沒有這個欄位的補今天。
    exclude_refs：這次在回應裡真的看到、但被轉接器篩掉（過期、不夠新鮮、非 AI、略過的平台…）的 ref：
    那不是「掉出視窗」而是「被篩掉」，不沿用（讓它照常消失）。"""
    day = today()
    exclude = {str(r) for r in exclude_refs}
    prev = {item_ref(i): i for i in previous_items(name)}
    for it in fresh:
        old = prev.get(item_ref(it)) or {}
        ex = it.setdefault("extra", {})
        ex["first_fetched"] = (old.get("extra") or {}).get("first_fetched") or day
        ex.pop("dropped_on", None)                                    # 回到視窗：重新計算
    seen = {item_ref(i) for i in fresh}
    t0 = dt.date.fromisoformat(day)
    kept = []
    for ref, old in prev.items():
        if ref in seen or ref in exclude:
            continue
        ex = old.setdefault("extra", {})
        first = to_date(ex.get("first_fetched")) or day
        ex["first_fetched"] = first
        dropped = to_date(ex.get("dropped_on")) or day
        ex["dropped_on"] = dropped
        if (t0 - dt.date.fromisoformat(dropped)).days > max_days:
            continue
        kept.append((dropped, first, ref, old))
    kept.sort(key=lambda x: x[:3], reverse=True)                  # 掉出視窗較晚、較新的在前，超過上限時丟最舊的
    return fresh + [o[3] for o in kept[:max(0, max_total - len(fresh))]]


def get_json(url, **kw):
    return json.loads(http_get(url, **kw))


BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def post_json(url, body, headers=None, timeout=DEFAULT_TIMEOUT, retries=2):
    """POST JSON 並回傳解析後的 JSON；寫入／讀取 .cache（key = url + body），AIINTEL_OFFLINE=1 時只讀快取。
    回應不是 JSON（例如被擋下的 HTML 驗證頁）就丟 RuntimeError，不會把垃圾寫進快取。"""
    CACHE.mkdir(exist_ok=True)
    payload = json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
    key = CACHE / hashlib.sha1(b"POST " + url.encode() + b"\n" + payload).hexdigest()
    if OFFLINE:
        if not key.exists():
            raise RuntimeError(f"離線模式但沒有快取：POST {url}")
        return json.loads(key.read_bytes().decode("utf-8"))
    hdr = {"User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json",
           "Accept-Encoding": "gzip"}
    hdr.update(headers or {})
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=payload, headers=hdr, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            obj = json.loads(raw.decode("utf-8"))      # 不是 JSON 會在這裡丟例外
            cache_write(key, raw)
            return obj
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"POST {url} 失敗：{last}")


def post_form(url, fields, headers=None, timeout=DEFAULT_TIMEOUT, retries=2):
    """POST 表單（application/x-www-form-urlencoded）回傳文字；快取 key = url + 欄位，AIINTEL_OFFLINE=1 時只讀快取。"""
    CACHE.mkdir(exist_ok=True)
    payload = urllib.parse.urlencode(fields, doseq=True).encode("utf-8")
    key = CACHE / hashlib.sha1(b"FORM " + url.encode() + b"\n" + payload).hexdigest()
    if OFFLINE:
        if not key.exists():
            raise RuntimeError(f"離線模式但沒有快取：POST {url}")
        return key.read_bytes().decode("utf-8")
    hdr = {"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded", "Accept-Encoding": "gzip"}
    hdr.update(headers or {})
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=payload, headers=hdr, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            cache_write(key, raw)
            return raw.decode("utf-8")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"POST {url} 失敗：{last}")


# ---- 台灣來源共用：AI 關鍵字、中文／民國日期 ----
# 英文縮寫（AI、A.I.、AIGC、GenAI、LLM、GPT、ML）要區分大小寫、前後不可接英文字母：
# 否則 MAIL、TRAIN 會命中 AI，「5 ml sample kits」會命中 ML。
# 英文詞（generative 等）不分大小寫但要詞界：regenerative、neurodegenerative 不算。
AI_RX = re.compile(
    r"(?<![A-Za-z])(?:AI|A\.I\.|AIGC|GenAI|LLM|GPT|ML)(?![A-Za-z])"
    r"|人工智慧|人工智能|生成式|機器學習|深度學習|大語言模型|大模型|智慧代理|資料科學"
    r"|(?i:(?<![a-z])(?:machine learning|deep learning|artificial intelligence|generative)(?![a-z]))")


def is_ai_related(*texts):
    """標題／摘要是否與 AI 相關（台灣在地來源用來過濾一般活動、一般職缺）。"""
    return any(t and AI_RX.search(t) for t in texts)


_TW_DATE = re.compile(r"(?<!\d)(\d{2,4})\s*[年/.\-]\s*(\d{1,2})\s*[月/.\-]\s*(\d{1,2})\s*日?")


def parse_tw_date(s):
    """「2027/1/6」「2027年1月6日」「116年1月8日」「116.01.08」→ YYYY-MM-DD；民國年（<1911）自動加 1911。
    抓不到或日期不合法回 None。只取字串裡第一個日期。"""
    m = _TW_DATE.search(s or "")
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 1911:
        y += 1911
    try:
        return dt.date(y, mo, d).isoformat()
    except ValueError:
        return None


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


PLACEHOLDER_VALUE = re.compile(
    r"^\W*(not (yet )?(published|available|specified|disclosed)|see (the )?provider(\W.*)?|none specified|"
    r"n/?a|unknown|tbd|tba|varies( by \w+)?|check (the )?(website|site|provider)|-+|—+)\W*$", re.I)


def is_placeholder(s):
    """「Not published」「See provider」這類沒有資訊的佔位文字。"""
    return not s or bool(PLACEHOLDER_VALUE.match(str(s).strip()))


def short_value(s, maxlen=200):
    """長的額度說明 → 卡片用的短句：取第一個分號／括號前的片段（最多 200 字）；佔位文字回 None。"""
    s = clean(s)
    if not s or is_placeholder(s):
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


# ---- extra 裡的自由文字原文（own-summary／link-only 來源不公開）：fetch.strip_extra 與 validate 斷言 4c 共用 ----
EXTRA_TEXT_MAX = 80


def _is_url_text(v):
    return v.startswith(("http://", "https://")) and not any(c.isspace() for c in v)


def has_long_text(v):
    """值裡有沒有超過 EXTRA_TEXT_MAX 字的字串（網址不算）；list、dict 裡的字串也看（遞迴）。"""
    if isinstance(v, str):
        return len(v) > EXTRA_TEXT_MAX and not _is_url_text(v)
    if isinstance(v, (list, tuple)):
        return any(has_long_text(x) for x in v)
    if isinstance(v, dict):
        return any(has_long_text(x) for x in v.values())
    return False


def strip_long_text(v):
    """把值裡超過 EXTRA_TEXT_MAX 字的字串拿掉（網址例外），回傳新的值，保證 has_long_text(結果) 為 False。
    整個值就是長字串回 None；list 濾掉那些元素；dict 濾掉那些鍵；容器濾完什麼都不剩（原本有東西）時，
    上一層把它整個拿掉（list 少一個元素、dict 少一個鍵）。"""
    def gone(x, y):
        return bool(x) and (y is None or y == [] or y == {})

    if isinstance(v, str):
        return None if has_long_text(v) else v
    if isinstance(v, (list, tuple)):
        pairs = [(x, strip_long_text(x)) for x in v]
        return [y for x, y in pairs if not gone(x, y)]
    if isinstance(v, dict):
        pairs = [(k, x, strip_long_text(x)) for k, x in v.items()]
        return {k: y for k, x, y in pairs if not gone(x, y)}
    return v


# ---- 公開文字裡的聯絡資訊（電話、email、聯絡人字句）----
EMAIL_RX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PHONE_ALT = "|".join([
    r"\+886[\s-]*\(?0?\d{1,2}\)?[\s-]*\d{3,4}[\s-]*\d{3,4}",                    # +886-2-2701-9808、+886 912 345 678
    r"[(（]0\d{1,2}[)）][\s-]*\d{3,4}[\s-]*\d{3,4}",                              # (02) 2701-9808
    r"(?<![\d\-.])0\d{1,2}[\s-]\d{3,4}[\s-]\d{3,4}(?!\d)",                       # 02-2701-9808、0912-345-678
    r"(?<!\d)09\d{2}[\s-]\d{3}[\s-]\d{3}(?!\d)",                                  # 0912-345-678
    r"(?<!\d)09\d{8}(?!\d)",                                                    # 0912345678
    r"(?<!\d)0[2-8]\d{7,8}(?!\d)",                                              # 0227019808
    r"(?<![\w+])\+\d{1,3}[\s-]*\(?\d{1,4}\)?(?:[\s-]*\d{2,4}){2,3}(?!\d)",       # 國際格式：+ 國碼 1–3 位再接分組（總位數 8–13 在 _is_phone 檢查）
    r"(?<!\d)\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)",                          # (415) 555-1234
])
_EXT = r"(?:#|＃|分機|分机|ext\.?|Ext\.?|轉)\s*\d{1,6}(?:\s*[（(][^）)]{1,6}[）)])?"
_PHONE_LABEL = r"(?:(?:聯絡|連絡|聯繫|公司|辦公室)?電話|電　話|傳真|手機|Tel\.?|TEL|Phone|Fax|FAX|Mobile)\s*[:：]?\s*"
PHONE_RX = re.compile(rf"(?:{_PHONE_LABEL})?(?P<core>{_PHONE_ALT})(?:\s*{_EXT}(?:\s*[、,，/]\s*{_EXT})*)?")
# 號碼後面緊接貨幣／金額單位（「+10 000 000 CNY」「1 000 000 萬元」）或前面是貨幣符號：是金額，不是電話
_AMOUNT_AFTER = re.compile(
    r"\s*(?:CNY|RMB|USD|EUR|GBP|JPY|KRW|TWD|NTD|NT\$|HKD|SGD|AUD|CAD|INR|THB|VND|元|圓|圆|塊|萬|万|億|亿|千|美元|美金|"
    r"人民幣|人民币|新台幣|新臺幣|日圓|日元|韓元|歐元|英鎊|dollars?|yuan|euros?|pounds?|tokens?|credits?|points?|"
    r"requests?|calls?|million|billion|[kKmMbB](?![A-Za-z]))", re.I)
_AMOUNT_BEFORE = re.compile(r"[$¥￥€£₩]\s*$")
_CONTACT_STRONG = "聯絡人|聯絡電話|聯絡資訊|聯絡方式|聯絡窗口|連絡人|連絡電話|聯繫電話|聯繫窗口|承辦人員|承辦人|諮詢專線"
_CONTACT_WEAK = "洽詢"          # 「詳情請洽詢官網」是一般說明：後面 30 字內真的有電話、email、稱謂才當聯絡句
_CONTACT_WINDOW = 30
CONTACT_RX = re.compile(rf"(?:[一二三四五六七八九十]+[、.]\s*)?(?:歡迎|請)?(?:(?P<strong>{_CONTACT_STRONG})|(?P<weak>{_CONTACT_WEAK}))"
                        rf"[^。！？!?]*(?:[。！？!?]|$)")
_HONORIFIC_RX = re.compile(r"\s*[（(][^()（）]{1,4}(?:小姐|先生|女士)[)）]")
_HONORIFIC_WORD = re.compile(r"小姐|先生|女士")
_EMAIL_LABELED = re.compile(r"(?:(?:e-?mail|電子郵件|信箱)\s*[:：]?\s*)?" + EMAIL_RX.pattern, re.I)


def _is_phone(m):
    """PHONE_RX 命中是不是真的電話：數字 >= 8 位；國際格式（+ 開頭）要 8–13 位；後面緊接貨幣／金額單位、前面是貨幣符號的是金額。"""
    core = m.group("core")
    n = len(re.sub(r"\D", "", core))
    if n < 8 or (core.startswith("+") and n > 13):
        return False
    if _AMOUNT_AFTER.match(m.string, m.end("core")) or _AMOUNT_BEFORE.search(m.string[:m.start("core")]):
        return False
    return True


def has_contact(text):
    """文字是否含電話或 email 樣式（validate 的品質警告用）。"""
    t = text or ""
    return bool(EMAIL_RX.search(t)) or any(_is_phone(m) for m in PHONE_RX.finditer(t))


def _contact_clause(m):
    """CONTACT_RX 命中 → 要不要整句刪：強關鍵字（聯絡人、承辦人…）一律刪；「洽詢」要後面 30 字內有電話、email 或稱謂。"""
    if m.group("strong"):
        return " "
    window = m.string[m.end("weak"): min(m.end(), m.end("weak") + _CONTACT_WINDOW)]      # 只看同一句、關鍵字後 30 字
    return " " if has_contact(window) or _HONORIFIC_WORD.search(window) else m.group(0)


def _drop_email(text):
    """拿掉 email（連同前面的 email／信箱標籤），順手收掉留下的空括號冒號：「(on request: a@b.org)」→「(on request)」。"""
    t = _EMAIL_LABELED.sub(" ", text)
    if t == text:
        return text
    t = re.sub(r"\s*[:：]\s*(?=[)）]|$)", "", t)
    return re.sub(r"\s+([)）])", r"\1", t)


def _tidy(t):
    t = re.sub(r"\s+", " ", t).strip()
    return re.sub(r"[，、；;,\s]+$", "", t)


def scrub_email(text):
    """只拿掉 email（給 value 這類短欄位用，不動電話樣式的金額數字）；清完沒字了回 None；沒有 email 原樣回傳。"""
    if not text:
        return text
    t = _drop_email(text)
    if t == text:
        return text
    return _tidy(t) or None


def scrub_contact(text):
    """公開文字拿掉聯絡資訊：「聯絡人／承辦人／聯絡資訊／聯絡電話」起頭到該句結尾（「洽詢」只有後面 30 字內有電話、email、
    小姐／先生／女士才算）、電話樣式（市話、手機、分機、+886、(02) xxxx-xxxx #123 與括號稱謂；金額不算）、email。
    清完沒字了回 None；沒有聯絡資訊的文字原樣回傳（不改動空白）。"""
    if not text:
        return text
    t = CONTACT_RX.sub(_contact_clause, text)
    t = PHONE_RX.sub(lambda m: " " if _is_phone(m) else m.group(0), t)
    t = _HONORIFIC_RX.sub("", t)
    t = _drop_email(t)
    if t == text:
        return text
    return _tidy(t) or None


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
    r"(?<!不)(僅|仅)?限(學生|学生|教師|教师|老師|老师)", re.I)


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


# 補助：本來就常提到 students（education research、student training），只有「明確限學生申請」才排除
GRANT_STUDENT_ONLY = re.compile(
    r"\bgraduate research fellowship\b|\bdoctoral dissertation\b|"
    r"\b(undergraduate|graduate|doctoral|ph\.?d\.?|high school|k-?12) (research )?(fellowship|scholarship)s?\b|"
    r"\b(for|to) (undergraduate|graduate|doctoral|ph\.?d\.?|high school|k-?12) students\b|"
    r"\bstudents? (only|exclusively)\b|\bstudent (scholarship|fellowship|travel award)s?\b", re.I)


def is_grant_student_only(*texts):
    return any(t and GRANT_STUDENT_ONLY.search(t) for t in texts)


# 標題（title 或 ai.title_zh，不分大小寫）含這些明確「只給學生」的字樣，視同 student_only。
# 共用：fetch.py 的 audience_filter 標旗標（前端「限學生」）、featured.py 排除精選（也看 ai.title_zh）。
# 不放單獨的「學生」：很多比賽有學生組、同時開放社會人士；「大學組」「學生組限定」這類才是明確限定。
# 中文字樣不用裸子字串（「高中」會中「提高中小企業」、「校園」會中「智慧校園」、「高校」會中「提高校正」）：
# 一律要有上下文（高中生、高中職、校園黑客松、大專校院…），見 STUDENT_ONLY_TITLE_PATTERNS。
STUDENT_ONLY_TITLE_MARKERS = (
    "大學生", "大学生", "在校生", "在校學生", "在校学生", "大學組", "大学组",
    "研究生", "學生專屬", "学生专属", "學生組限定", "学生组限定", "僅限學生", "仅限学生",
    "university students only", "college students only", "students only", "student only",
)
STUDENT_ONLY_TITLE_PATTERNS = tuple(re.compile(p) for p in (
    r"(?<![提升加更最])高校(?![準准正驗验對对])",                                   # 高校（Qoder 高校創造力大賽）；不中「提高校正」
    r"高[中職职]生|高[中職职]組|高[中職职]组|高中職|高中职|高職|高职(?!缺)",                   # 高中生、高中職、高職；不中「提高中小企業」
    r"(?<![智數数能])校[園园]\s*(?:ai\s*)?(?:黑客松|賽|赛|競賽|竞赛|盃|杯|挑戰|挑战|徵選|征选|創意|创意|大賽|大赛|營|营)",  # 校園黑客松、校園賽；不中「智慧校園」
    r"大[專专](?:院校|校院|生|組|组|學生|学生|青年|盃|杯|賽|赛)",                     # 大專院校、大專校院、大專生
))


def title_student_only(*texts):
    """任一段文字（通常是 title、ai.title_zh）含限學生字樣（STUDENT_ONLY_TITLE_MARKERS 或 STUDENT_ONLY_TITLE_PATTERNS）。"""
    text = " ".join(str(t) for t in texts if t).lower()
    return any(m in text for m in STUDENT_ONLY_TITLE_MARKERS) or any(r.search(text) for r in STUDENT_ONLY_TITLE_PATTERNS)


# 中文資格說明：開頭（資格段落前 60 字）點名學生為參賽對象，而且整段沒有同時開放社會人士／一般組／專業組。
# 英文資格句另有 STUDENT_ELIG；這裡補中文簡章（數感盃的「國小在學生」、「全國國中／高中職／大專院校學生」）。
CJK_STUDENT_ELIG_HEAD = re.compile(r"學生|在學|研究生")
CJK_ELIG_OPEN_TO_OTHERS = re.compile(
    r"社會人士|社會組|社會青年|一般(?:民眾|大眾|社會|人士|公眾|參賽組|組)|不限(?:身分|身份|年齡|資格|學歷)|公開組|"
    r"專業(?:組|人士)|學生組|在職(?:人士|者)|業界|企業組|公司行號")
# 同一句裡學生與下列對象並列＝開放給其他人（「學生、教師、新創團隊皆可」）。「指導教師」是學生隊伍的帶隊老師，不算；
# 「學生皆可」「個人賽」「不分組別」也不算。
CJK_STUDENT_WORD = re.compile(r"學生|在學|研究生|高中|高職|大專|大學|國中|國小")
CJK_OPEN_SENTENCE = re.compile(
    r"(?<!指導)(?<!指導之)(?<!帶隊)教師|(?<!指導)(?<!帶隊)老師|新創|創業|上班族|社會(?:人士|大眾)|所有人|任何人|"
    r"個人(?!賽|組|或|及|與|、|資料|報名|參賽|名義|隊|帳|身分|身份|證)|"
    r"不分(?!性別|組別|組|國籍|縣市|地區|年級|學制|科系|學院|公私立|學校)|(?<!學生)(?<!在學生)皆可")


def is_cjk_student_eligibility(text):
    """中文資格說明限定學生（只在文字含中文時判斷；混合開放的不算）。
    整段有社會人士、一般組、專業組等開放字樣，或同一句裡學生與教師、新創、個人、上班族、所有人、不分、皆可並列 → 不判限學生。"""
    t = text or ""
    if not re.search(r"[\u4e00-\u9fff]", t):
        return False
    if not CJK_STUDENT_ELIG_HEAD.search(t[:60]) or CJK_ELIG_OPEN_TO_OTHERS.search(t):
        return False
    for sent in re.split(r"[。；;\n！!？?]", t):
        if CJK_STUDENT_WORD.search(sent) and CJK_OPEN_SENTENCE.search(sent):
            return False
    return True


STUDENT_WORD = re.compile(r"\bstudents?\b|學生|学生|\b(undergraduate|graduate|doctoral|ph\.?d\.?)\b", re.I)


def _edu_restricted(it):
    """item 是否只限學生／教師／K-12（舊規則：命中就整筆排除）。"""
    if it.get("category") == "grant":
        return is_grant_student_only(it.get("title"), it.get("eligibility")) or is_student_eligibility(it.get("eligibility"))
    edu = it.get("category") != "hackathon"
    return is_student_only(it.get("title"), it.get("value"), edu=edu) or is_student_eligibility(it.get("eligibility"))


def _restriction_spans(it):
    """觸發受眾限制的那幾段文字：資格句有命中就只看資格句，否則看標題／價值。"""
    el = it.get("eligibility") or ""
    regs = [STUDENT_ELIG] + ([GRANT_STUDENT_ONLY] if it.get("category") == "grant" else [])
    spans = [m.group(0) for r in regs for m in r.finditer(el)]
    if spans:
        return spans
    regs = [GRANT_STUDENT_ONLY] if it.get("category") == "grant" else [STUDENT_CORE, EDU_PLAN]
    return [m.group(0) for r in regs for k in ("title", "value") for m in r.finditer(it.get(k) or "")]


def audience_of(it):
    """受眾判斷（2026-12-01 起）：
    - None：一般項目
    - "student"：限制本身點名學生（「限學生」「for students」「graduate fellowship」）→ 收錄，標 student_only，前端預設隱藏
    - "exclude"：只限教師、K-12、教育機構 → 照舊排除（「教師可帶學生使用」這類句子不算學生方案）"""
    if not _edu_restricted(it):
        return None
    return "student" if any(STUDENT_WORD.search(s) for s in _restriction_spans(it)) else "exclude"


def is_excluded_item(it):
    """轉接器輸出的 item 是否該排除（fetch.py 對所有來源統一套用）。"""
    return audience_of(it) == "exclude"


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
    "europe": "europe", "eu": "europe", "asia": "asia",
    "unknown": "unknown", "other": "other", "multi": "multi",
}
MULTI_THRESHOLD = 5          # 超過這個國家數（但不到 150）就收斂成 multi
GLOBAL_THRESHOLD = 150       # 國家清單 ≥150 視為全球


def normalize_regions(regions):
    """任意 region 清單 → 小而固定的詞彙：global/china/india/us/canada/uk/europe/asia/taiwan/multi/other/unknown。"""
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

_TAG_CACHE = {}


def _tag_tables():
    """讀 tags.yaml：同義詞 → 正規 tag；_drop 清單 = 無意義標籤。"""
    if not _TAG_CACHE:
        import yaml
        p = ROOT / "tags.yaml"
        table = (yaml.safe_load(p.read_text()) if p.exists() else None) or {}
        drop = {str(x).strip().lower() for x in table.get("_drop") or []}
        syn = {}
        for canon, names in table.items():
            if canon == "_drop":
                continue
            canon = str(canon).strip().lower()
            syn[_tag_key(canon)] = canon
            for n in names or []:
                syn[_tag_key(str(n))] = canon
        _TAG_CACHE.update(drop=drop, syn=syn)
    return _TAG_CACHE


def _tag_key(t):
    return re.sub(r"[\s_\-]+", " ", (t or "").strip().lower())


def normalize_tag(t):
    """單一 tag → 正規寫法；無意義標籤回 None。"""
    k = (t or "").strip().lower()
    tab = _tag_tables()
    if not k or k in tab["drop"] or _tag_key(k) in tab["drop"]:
        return None
    canon = tab["syn"].get(_tag_key(k))
    if canon:
        return canon
    return k.replace("_", "-")


def merge_tags(*lists, limit=12):
    """依原順序去重；平台標籤（devpost、unstop、kaggle…）排最前，不會被截掉。"""
    seen, tags = set(), []
    for lst in lists:
        for t in lst or []:
            t = normalize_tag(t)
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
        if not k:
            continue
        if k in IDENTITY_TAGS:
            ident.append(k)
            continue
        k = normalize_tag(k)
        if k:
            keep.append(k)
    return keep, ident


# ---- 網域寫法的供應商名稱 ----
_HOST = re.compile(r"^(?:https?://)?([a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)+)/?$", re.I)
_TLDS = set("""com ai io dev net org app co bot pro tech id gg new space online video bond xyz cloud me us uk de fr eu cn in jp
kr tw hk sg ca au nz br ru it es nl se ch at no fi cc tv so sh to is ly fm ws im page site live studio network systems info
biz edu gov""".split())
_SLD = {"co", "com", "org", "net", "gov", "edu", "ac"}


def parse_domain(name):
    """供應商名稱若是網域寫法（無空白、尾端是常見 TLD）→ (主名, 完整 host 小寫)；否則 None。
    子網域（docs、app、console、platform、www、shop、cloud、api、studio…）一律拆掉，只取註冊網域的主名。"""
    m = _HOST.match((name or "").strip())
    if not m:
        return None
    labels = m.group(1).lower().split(".")
    if labels[-1] not in _TLDS:
        return None
    body = labels[:-2] if len(labels) >= 3 and labels[-2] in _SLD and len(labels[-1]) == 2 else labels[:-1]
    if not body:
        return None
    return body[-1], ".".join(labels)


_BRAND_CACHE = {}


def brand_domains():
    """aliases.yaml 的 _brand_domains：品牌本名就是網域寫法（You.com、Free.ai），不改寫、也不算警告。
    回傳 {小寫: 正式寫法}。"""
    if "v" not in _BRAND_CACHE:
        import yaml
        p = ROOT / "aliases.yaml"
        table = (yaml.safe_load(p.read_text()) if p.exists() else None) or {}
        _BRAND_CACHE["v"] = {str(x).strip().lower(): str(x).strip() for x in table.get("_brand_domains") or []}
    return _BRAND_CACHE["v"]


def is_domain_provider(name):
    """供應商名稱還是網域寫法（docs.cloud.google.com、Fly.io）。_brand_domains 列的品牌本名不算。"""
    n = (name or "").strip()
    return bool(parse_domain(n)) and n.lower() not in brand_domains()


# 測試／內部活動不收
TITLE_BLACKLIST = re.compile(r"\btest\b|debugging|internal hackathon", re.I)


def registrable_domain(url):
    """網址 → 註冊網域（小寫、無 www）；hackathon 平台子網域另計由呼叫端處理。"""
    host = urllib.parse.urlsplit(url or "").netloc.lower().split("@")[-1].split(":")[0]
    host = re.sub(r"^www\.", "", host)
    labels = host.split(".")
    if len(labels) >= 3 and labels[-2] in _SLD and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


def has_tracking(url):
    return bool(url) and clean_url(url) != url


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
            "value": None if is_placeholder(value) else clean(value, 220),
            "verified_at": verified_at,
            "status": src_status,
            "fetched_at": fetched_at,
        }],
    }


# ---------- 執行鎖（避免兩個行程同時寫同一份狀態檔） ----------
def _pid_alive(pid):
    if pid == os.getpid():
        return False                      # 自己不會同時持有鎖：這是舊的殘留
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True                       # 行程存在，只是不是我們的
    except OSError:
        return False
    return True


class run_lock:
    """`with run_lock(path) as got:`。拿到鎖 got=True（檔內存 pid，離開時刪除）。
    鎖檔存在且該 pid 還活著 → got=False（呼叫端印訊息後 exit 0）；殘留的死鎖（pid 已不存在或內容壞掉）自動清掉。"""

    def __init__(self, path):
        self.path = Path(path)
        self.held = False

    def __enter__(self):
        for _ in range(3):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileNotFoundError:
                return True               # 資料夾不存在：沒有狀態檔可護，交給呼叫端回報找不到 data.json
            except FileExistsError:
                try:
                    pid = int(self.path.read_text().strip())
                except (OSError, ValueError):
                    pid = 0
                if pid and _pid_alive(pid):
                    return False
                try:
                    self.path.unlink()
                except FileNotFoundError:
                    pass
                continue
            with os.fdopen(fd, "w") as f:
                f.write(str(os.getpid()))
            self.held = True
            return True
        return False

    def __exit__(self, *a):
        if self.held:
            try:
                if self.path.read_text().strip() == str(os.getpid()):
                    self.path.unlink()
            except OSError:
                pass
        return False
