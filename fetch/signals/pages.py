"""大廠新創方案頁變動偵測：金額集合改變（85）或主要文字 hash 改變（50）。第一次跑只建 state。"""
import hashlib
import re
from html.parser import HTMLParser

from fetch.common import http_get
from .base import signal

PAGES = {
    "aws_activate": ("AWS Activate", "https://aws.amazon.com/startups/credits"),
    "ms_founders": ("Microsoft for Startups", "https://www.microsoft.com/en-us/startups"),
    "cloudflare_startups": ("Cloudflare 新創方案", "https://www.cloudflare.com/forstartups/"),
    "nvidia_inception": ("NVIDIA Inception", "https://www.nvidia.com/en-us/startups/"),
    "openai_startups": ("OpenAI 新創方案", "https://openai.com/startups/"),
    "anthropic_startups": ("Anthropic 新創方案", "https://claude.com/programs/startups"),
    "google_startups": ("Google Cloud 新創方案", "https://cloud.google.com/startup"),   # 導向登入頁 → failed
    "hf_zerogpu": ("Hugging Face ZeroGPU", "https://huggingface.co/docs/hub/spaces-zerogpu"),
}
SKIP = {"script", "style", "nav", "footer", "noscript", "svg", "template", "head"}
BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "tr", "td", "th",
         "header", "main", "aside", "table", "dd", "dt", "button"}
VOID = {"br", "img", "meta", "link", "input", "hr", "source", "area", "base", "col", "embed", "wbr"}
AMOUNT = re.compile(r"(?:US|USD)?\s?\$\s?(\d[\d,]*(?:\.\d+)?)\s?(k|m|million|thousand)?\b", re.I)
KEYS = re.compile(r"credit|startup|program|eligib|apply|up to|\$", re.I)
MIN_AMOUNT = 1000
MAX_SENT = 400


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP and tag not in VOID:
            self.skip += 1
        elif tag in BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(html):
    p = _Text()
    p.feed(html)
    p.close()
    lines = (re.sub(r"\s+", " ", ln).strip() for ln in "".join(p.out).split("\n"))
    return "\n".join(ln for ln in lines if ln)


def extract_amounts(text):
    found = set()
    for m in AMOUNT.finditer(text):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        mult = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}.get((m.group(2) or "").lower(), 1)
        n = int(round(v * mult))
        if n >= MIN_AMOUNT:
            found.add(n)
    return sorted(found)


def key_sentences(text):
    sents = set()
    for ln in text.split("\n"):
        for s in re.split(r"(?<=[.!?])\s+", ln):
            s = s.strip()
            if 15 <= len(s) and KEYS.search(s):
                sents.add(s[:MAX_SENT])
    return sorted(sents)


def _h(s):
    return hashlib.sha1(s.encode()).hexdigest()


def _usd(n):
    return f"${n:,}"


def _check(html):
    if re.search(r"accounts\.google\.com/(v3/)?signin|ServiceLogin", html[:20000]):
        raise RuntimeError("導向登入頁")
    text = html_to_text(html)
    if len(text) < 300:
        raise RuntimeError(f"頁面文字過少（{len(text)} 字），疑似被擋或需登入")
    sents = key_sentences(text)
    return {"amounts": extract_amounts(text), "text_hash": _h("\n".join(sents)), "sentences": sents}


def collect(ctx):
    prev_all = (ctx["load_state"]("pages") or {}).get("pages") or {}
    new_all, cands, failed, report = dict(prev_all), [], [], []
    day = ctx["today"]
    for name, (label, url) in PAGES.items():
        try:
            cur = _check(http_get(url, timeout=30, retries=1))
        except Exception as e:  # noqa: BLE001
            failed.append(f"{name}（{str(e)[:60]}）")
            print(f"    pages/{name}: failed {str(e)[:80]}")
            continue
        new_all[name] = {**cur, "url": url, "checked_at": ctx["now_iso"]}
        print(f"    pages/{name}: ok 金額 {cur['amounts']}")
        old = prev_all.get(name)
        if not old:
            continue
        oa, ca = set(old.get("amounts") or []), set(cur["amounts"])
        if oa != ca:
            add, rem = sorted(ca - oa), sorted(oa - ca)
            omax, cmax = max(oa, default=0), max(ca, default=0)
            head = f"最高 {_usd(omax)} → {_usd(cmax)}" if omax != cmax else "金額組合改變"
            summ = "；".join(p for p in (
                "新增 " + "、".join(map(_usd, add)) if add else "", "消失 " + "、".join(map(_usd, rem)) if rem else "") if p)
            cands.append(signal(id=f"pages:{name}:{_h(','.join(map(str, cur['amounts'])))[:8]}", date=day,
                                kind="page_change", source="pages", title=f"{label} 方案頁金額變動：{head}",
                                url=url, score=85, summary=summ, tags=["credits", "page", "startup"]))
        elif old.get("text_hash") != cur["text_hash"]:
            new_s = [s for s in cur["sentences"] if s not in set(old.get("sentences") or [])][:2]
            cands.append(signal(id=f"pages:{name}:{cur['text_hash'][:8]}", date=day, kind="page_change", source="pages",
                                title=f"{label} 方案頁內容更新", url=url, score=50,
                                summary=" ".join(new_s) or "主要文字有變動（無新增句子，僅刪減）。",
                                tags=["page", "startup"]))
    err = None
    if failed:
        err = ("全部失敗：" if len(failed) == len(PAGES) else "部分頁面失敗：") + "；".join(failed)
    if len(failed) == len(PAGES):
        return [{"name": "pages", "items": [], "stale": False, "error": err[:300], "last_item_at": None, "state": None}]
    return [{"name": "pages", "items": cands, "stale": False, "error": None,
             "warn": err, "last_item_at": ctx["today"] if cands else None,
             "state": ("pages", {"fetched_at": ctx["now_iso"], "pages": new_all})}]
