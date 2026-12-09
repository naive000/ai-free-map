"""服務條款明文禁止自動抓取／轉載、但使用者知情後決定收錄的來源（ATTRIBUTION 標 tos_restricted）共用的禮貌層。

邊界（使用者 2026-12-09 決定，全部要守）：
- 只存名稱、日期、官方連結，加公司／主辦名稱與地點這類一行事實；usage 一律 link-only。
- 低頻率：每站每次執行最多 MAX_REQUESTS 個請求（robots.txt 也算）、請求間隔 >= MIN_GAP 秒、輸出最多 MAX_ITEMS 筆。
- 不硬繞：只用專案的 http_get（誠實的 User-Agent，retries=0 不自動重試）；不登入、不帶 cookie、不用瀏覽器 UA、不解驗證碼。
  先讀 robots.txt，要打的路徑被 Disallow 就丟 Blocked；遇到 401／403／429、驗證碼、登入牆、Cloudflare 挑戰也丟 Blocked，
  fetch.py 會把該來源標失敗並沿用上一份快照（沒有快照就是缺口）。
AIINTEL_OFFLINE=1 時 http_get 只讀 .cache，不連網也不睡覺。"""
import re
import time
import urllib.parse

from .common import OFFLINE, http_get

MAX_REQUESTS = 3
MIN_GAP = 3.0
MAX_ITEMS = 30
UA_TOKEN = "ai-intel-dashboard"            # common.UA 的產品名，robots.txt 的 User-agent 比對用


class Blocked(RuntimeError):
    """站方明示不要自動存取（robots Disallow、401／403／429、驗證碼、登入牆）：不硬繞，該來源列缺口。"""


# 被擋下的頁面通常很短；正常頁面（例如列表頁）裡可能有「登入」按鈕，所以只對短回應（< CHALLENGE_MAX_LEN）判斷
CHALLENGE_MAX_LEN = 30000
CHALLENGE_RX = re.compile(r"just a moment|cf-chl|cf_chl|captcha|verify you are human|attention required|"
                          r"access denied|請登入|请登录|登入後|sign in to continue|authwall", re.I)


def looks_blocked(text):
    """200 回應其實是挑戰頁／登入牆（短文字，含挑戰字樣）。"""
    return len(text) < CHALLENGE_MAX_LEN and bool(CHALLENGE_RX.search(text))


# ---- robots.txt（Google 的語意：agent 比對 → 多組合併 → 最長規則勝出、同長 Allow 勝出；支援 * 與 $）----
def _rx(pattern):
    body = re.escape(pattern).replace(r"\*", ".*")
    return re.compile(body[:-2] + "$" if body.endswith(r"\$") else body)


def robots_groups(text):
    """robots.txt 文字 → [(agents(小寫), [(allow?, pattern)])]。"""
    groups, agents, rules, last_rule = [], [], [], False
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        k, v = (x.strip() for x in line.split(":", 1))
        k = k.lower()
        if k == "user-agent":
            if last_rule:
                groups.append((agents, rules))
                agents, rules, last_rule = [], [], False
            agents.append(v.lower())
        elif k in ("allow", "disallow"):
            last_rule = True
            if v:
                rules.append((k == "allow", v))
    if agents:
        groups.append((agents, rules))
    return groups


def robots_allows(text, path, agent=UA_TOKEN):
    """robots.txt 文字允許 agent 抓 path（含 query）嗎？有 User-agent 點名我們的組就只看那些組，否則看所有 * 組。"""
    groups = robots_groups(text)
    named = [g for g in groups if any(a != "*" and a in agent.lower() for a in g[0])]
    use = named or [g for g in groups if "*" in g[0]]
    best, allow = -1, True
    for _, rules in use:
        for ok, pat in rules:
            if _rx(pat).match(path) and (len(pat) > best or (len(pat) == best and ok)):
                best, allow = len(pat), ok
    return allow


class Site:
    """一個站一次執行的請求預算：計數、間隔、robots、擋頁判斷。"""

    def __init__(self, base, max_requests=MAX_REQUESTS, min_gap=MIN_GAP):
        self.base, self.max_requests, self.min_gap = base.rstrip("/"), max_requests, min_gap
        self.requests, self._last, self._robots = 0, None, None

    def get(self, url, **kw):
        """一個請求（http_get，retries=0）。超過預算 raise RuntimeError；擋頁／401／403／429 raise Blocked。"""
        if self.requests >= self.max_requests:
            raise RuntimeError(f"{self.base} 超過每次執行 {self.max_requests} 個請求的上限")
        if self._last is not None and not OFFLINE:
            wait = self.min_gap - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
        self.requests += 1
        try:
            text = http_get(url, retries=0, **kw)
        except RuntimeError as e:
            m = re.search(r"HTTP Error (401|403|429)", str(e))
            if m:
                raise Blocked(f"{url} 回 {m.group(1)}：站方擋下自動請求，不硬繞") from None
            raise
        finally:
            self._last = time.monotonic()
        if looks_blocked(text):
            raise Blocked(f"{url} 回的是挑戰頁／登入牆，不硬繞")
        return text

    def check_robots(self, *paths):
        """抓 /robots.txt（算 1 個請求）並確認 paths（含 query）都沒被 Disallow；否則 Blocked。404 當作沒有限制。"""
        try:
            text = self.get(self.base + "/robots.txt")
        except Blocked:
            raise Blocked(f"{self.base}/robots.txt 本身被擋下（401／403／429）：不硬繞") from None
        except RuntimeError as e:
            if "HTTP Error 404" in str(e):
                return
            raise
        for p in paths:
            if not robots_allows(text, p):
                raise Blocked(f"robots.txt 對 {p} 設了 Disallow：不接")


def abs_url(base, href):
    return urllib.parse.urljoin(base + "/", href)
