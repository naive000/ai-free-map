"""服務條款明文禁止自動抓取／轉載、但使用者知情後決定收錄的來源（ATTRIBUTION 標 tos_restricted）共用的禮貌層。

邊界（使用者 2026-12-09 決定，全部要守）：
- 只存名稱、日期、官方連結，加公司／主辦名稱與地點這類一行事實；usage 一律 link-only。
- 低頻率：每站每次執行最多 MAX_REQUESTS 個請求（robots.txt 也算）、請求間隔 >= MIN_GAP 秒、輸出最多 MAX_ITEMS 筆。
- 不硬繞：只用專案的 http_get（誠實的 User-Agent，retries=0 不自動重試）；不登入、不帶 cookie、不用瀏覽器 UA、不解驗證碼。
  先讀 robots.txt，要打的路徑被 Disallow 就丟 Blocked；遇到 401／403／429、驗證碼、登入牆、Cloudflare 挑戰也丟 Blocked，
  fetch.py 會把該來源標失敗並沿用上一份快照（沒有快照就是缺口）。
  robots.txt 有 Crawl-delay 就把請求間隔拉到 max(3, Crawl-delay)，超過 30 秒不接（Blocked）。
  不自動跟隨轉址：轉址算一次請求，目的地必須同主機（www 與裸網域互轉可），並重新檢查 robots，否則 Blocked。
- 這類來源的主機（TOS_HOSTS）不做連結檢查：linkcheck.py 一律不碰（state=unchecked）。
AIINTEL_OFFLINE=1 時 http_get 只讀 .cache，不連網也不睡覺。"""
import re
import time
import urllib.parse

from .common import OFFLINE, Redirected, http_get

MAX_REQUESTS = 3
MIN_GAP = 3.0
MAX_ITEMS = 30
MAX_CRAWL_DELAY = 30.0                     # robots.txt 的 Crawl-delay 超過這個秒數就不接
MAX_REDIRECTS = 3
UA_TOKEN = "ai-intel-dashboard"            # common.UA 的產品名，robots.txt 的 User-agent 比對用
# tos_restricted 來源（fetch.py ATTRIBUTION 標的）的站：linkcheck.py 一律不檢查這些主機（含子網域）
TOS_HOSTS = ("competehub.dev", "yangmao.ai")


class Blocked(RuntimeError):
    """站方明示不要自動存取（robots Disallow、401／403／429、驗證碼、登入牆）：不硬繞，該來源列缺口。"""


# ---- tos_restricted 的共用判斷（featured.py、linkcheck.py 共用）----
def restricted_sources(data):
    """data.meta.attribution 裡標 tos_restricted 的來源名稱集合。"""
    return {a.get("source") for a in (data.get("meta") or {}).get("attribution") or [] if a.get("tos_restricted")}


def tos_restricted_item(it, restricted):
    """項目的來源全都是 tos_restricted（同一筆還有別的正常來源就不算）。restricted：來源名稱集合。"""
    names = {s.get("name") for s in it.get("sources") or [] if isinstance(s, dict)}
    return bool(restricted) and bool(names) and names <= set(restricted)


def is_tos_host(url):
    """網址的主機是 TOS_HOSTS 其中一個站（或其子網域）嗎？"""
    try:
        host = (urllib.parse.urlsplit(str(url).strip()).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return any(host == h or host.endswith("." + h) for h in TOS_HOSTS)


# 被擋下的頁面通常很短；正常頁面（例如列表頁）裡可能有「登入」按鈕，所以只對短回應（< CHALLENGE_MAX_LEN）判斷
CHALLENGE_MAX_LEN = 30000
CHALLENGE_HEAD = 3072                      # 只看 <title> 與前 3KB（正常頁面後段的「登入」按鈕不算）
CHALLENGE_RX = re.compile(r"just a moment|cf-chl|cf_chl|captcha|verify you are human|attention required|"
                          r"access denied|請登入|请登录|登入後|sign in to continue|authwall", re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def _is_html(text):
    t = text.lstrip("\ufeff \t\r\n")
    head = t[:1024].lower()
    return t.startswith("<") and any(k in head for k in ("<html", "<!doctype html", "<head", "<title", "<body"))


def looks_blocked(text):
    """200 回應其實是挑戰頁／登入牆：只對 HTML 判斷（robots.txt、JSON 不判），只看 <title> 與前 3KB，且是短頁面。"""
    if len(text) >= CHALLENGE_MAX_LEN or not _is_html(text):
        return False
    m = _TITLE.search(text)
    return bool(CHALLENGE_RX.search((m.group(1) if m else "") + "\n" + text[:CHALLENGE_HEAD]))


# ---- robots.txt（Google 的語意：agent 比對 → 多組合併 → 最長規則勝出、同長 Allow 勝出；支援 * 與 $）----
def _rx(pattern):
    body = re.escape(pattern).replace(r"\*", ".*")
    return re.compile(body[:-2] + "$" if body.endswith(r"\$") else body)


def robots_groups(text):
    """robots.txt 文字 → [(agents(小寫), [(allow?, pattern)], crawl_delay 或 None)]。"""
    groups, agents, rules, delay, last_rule = [], [], [], None, False
    for line in text.lstrip("\ufeff").splitlines():
        line = line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        k, v = (x.strip() for x in line.split(":", 1))
        k = k.lower()
        if k == "user-agent":
            if last_rule:
                groups.append((agents, rules, delay))
                agents, rules, delay, last_rule = [], [], None, False
            agents.append(v.lower())
        elif k in ("allow", "disallow"):
            last_rule = True
            if v:
                rules.append((k == "allow", v))
        elif k == "crawl-delay":
            last_rule = True
            try:
                d = float(v)
                if d >= 0:
                    delay = d if delay is None else max(delay, d)
            except ValueError:
                pass
    if agents:
        groups.append((agents, rules, delay))
    return groups


def _agent_named(token, agent=UA_TOKEN):
    """robots 的 User-agent 記號是在點名我們嗎？記號取到 / 為止、去空白轉小寫、空字串不算；
    與我們的產品記號相等，或記號是產品記號的前綴（長度 >= 3）。"""
    t = token.split("/", 1)[0].strip().lower()
    a = agent.lower()
    return bool(t) and t != "*" and (t == a or (len(t) >= 3 and a.startswith(t)))


def _used_groups(groups, agent):
    """有 User-agent 點名我們的組就只看那些組，否則看所有 * 組。"""
    named = [g for g in groups if any(_agent_named(a, agent) for a in g[0])]
    return named or [g for g in groups if any(a.strip() == "*" for a in g[0])]


def robots_allows(text, path, agent=UA_TOKEN):
    """robots.txt 文字允許 agent 抓 path（含 query）嗎？"""
    best, allow = -1, True
    for _, rules, _d in _used_groups(robots_groups(text), agent):
        for ok, pat in rules:
            if _rx(pat).match(path) and (len(pat) > best or (len(pat) == best and ok)):
                best, allow = len(pat), ok
    return allow


def robots_crawl_delay(text, agent=UA_TOKEN):
    """robots.txt 對 agent 的 Crawl-delay（秒，多組取最大）；沒有回 0.0。"""
    return max([g[2] for g in _used_groups(robots_groups(text), agent) if g[2] is not None], default=0.0)


def _host(url):
    return (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")


def same_site(a, b):
    """兩個網址同主機（www 與裸網域視為同一站）、且都是 http(s)。"""
    ua, ub = urllib.parse.urlsplit(a), urllib.parse.urlsplit(b)
    strip = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
    return ua.scheme in ("http", "https") and ub.scheme in ("http", "https") and bool(_host(a)) \
        and strip(_host(a)) == strip(_host(b))


def _path_query(url):
    p = urllib.parse.urlsplit(url)
    return (p.path or "/") + ("?" + p.query if p.query else "")


class Site:
    """一個站一次執行的請求預算：計數（轉址也算）、間隔（>= max(min_gap, Crawl-delay)）、robots、擋頁判斷、轉址限制。"""

    def __init__(self, base, max_requests=MAX_REQUESTS, min_gap=MIN_GAP):
        self.base, self.max_requests, self.min_gap = base.rstrip("/"), max_requests, min_gap
        self.requests, self._last = 0, None
        self.robots = {}                      # 主機 → robots.txt 文字（"" = 沒有限制）

    def _once(self, url, **kw):
        """一個請求（不跟轉址）。超過預算 raise RuntimeError；擋頁／401／403／429 raise Blocked；3xx raise Redirected。"""
        if self.requests >= self.max_requests:
            raise RuntimeError(f"{self.base} 超過每次執行 {self.max_requests} 個請求的上限")
        if self._last is not None and not OFFLINE:
            wait = self.min_gap - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
        self.requests += 1
        try:
            text = http_get(url, retries=0, follow_redirects=False, **kw)
        except Redirected:
            raise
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

    def _follow(self, url, check_robots=True, **kw):
        """跟轉址（每跳都是一個請求）：目的地要同站（www 與裸網域可），並對目的地重新檢查 robots；否則 Blocked。"""
        cur = url
        for _ in range(MAX_REDIRECTS + 1):
            try:
                return self._once(cur, **kw)
            except Redirected as r:
                nxt = urllib.parse.urljoin(cur, r.location) if r.location else ""
                if not nxt or not same_site(nxt, self.base):
                    raise Blocked(f"{cur} 轉址到 {nxt or '（沒有 Location）'}：不是同一個站，不跟") from None
                if check_robots:
                    self._robots_for(nxt, _path_query(nxt))
                cur = nxt
        raise Blocked(f"{url} 轉址超過 {MAX_REDIRECTS} 次，不跟")

    def get(self, url, **kw):
        """一個請求（http_get，retries=0、不自動跟轉址；轉址自己跟並算請求）。"""
        return self._follow(url, **kw)

    def _robots_for(self, url, path):
        """確認 url 的主機的 robots.txt 允許 path（抓過的主機不重抓）；順便套用 Crawl-delay。否則 Blocked。"""
        host = _host(url)
        if host not in self.robots:
            robots_url = f"{urllib.parse.urlsplit(url).scheme}://{host}/robots.txt"
            try:
                text = self._follow(robots_url, check_robots=False)
            except Blocked:
                raise Blocked(f"{robots_url} 本身被擋下（401／403／429／轉址到別站）：不硬繞") from None
            except RuntimeError as e:
                if "HTTP Error 404" not in str(e):
                    raise
                text = ""
            text = text.lstrip("\ufeff")
            delay = robots_crawl_delay(text)
            if delay > MAX_CRAWL_DELAY:
                raise Blocked(f"{robots_url} 的 Crawl-delay {delay:g} 秒超過 {MAX_CRAWL_DELAY:g} 秒：不接")
            self.min_gap = max(self.min_gap, delay)
            self.robots[host] = text
        if not robots_allows(self.robots[host], path):
            raise Blocked(f"robots.txt 對 {path} 設了 Disallow：不接")

    def check_robots(self, *paths):
        """抓 /robots.txt（算 1 個請求）並確認 paths（含 query）都沒被 Disallow；否則 Blocked。404 當作沒有限制。
        Crawl-delay 超過 30 秒 Blocked，否則請求間隔改用 max(3, Crawl-delay)。"""
        for p in paths or ("/",):
            self._robots_for(self.base + "/", p)


def abs_url(base, href):
    return urllib.parse.urljoin(base + "/", href)
