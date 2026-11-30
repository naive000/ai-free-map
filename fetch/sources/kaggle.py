"""Kaggle 競賽：內部端點 ListCompetitions（可能改版或被擋）；失敗時由 fetch.py 沿用上一份快照。
只收未截止、有現金獎的正式競賽（Getting Started、Playground 無現金獎、InClass 一律排除）。"""
import re

from ..common import post_json, make_item, to_date, today, clean, BROWSER_UA

NAME = "kaggle"
URL = "https://www.kaggle.com/api/i/competitions.CompetitionService/ListCompetitions"
_NO_CASH = re.compile(r"knowledge|kudos|swag|points?|none", re.I)
_USD = re.compile(r"usd|\$|dollar", re.I)


def _names(v):
    """categories 可能是字串清單或物件清單 → 小寫名稱清單。"""
    out = []
    for c in v or []:
        n = c if isinstance(c, str) else (c.get("name") or c.get("displayName") or c.get("title") or c.get("slug") or "")
        n = clean(n)
        if n:
            out.append(n)
    return out


def _slug(c):
    s = c.get("slug") or c.get("competitionName") or c.get("competitionSlug")
    if s:
        return str(s)
    m = re.search(r"/competitions/([^/?#]+)", str(c.get("competitionUrl") or c.get("url") or ""))
    return m.group(1) if m else None


def _num(x):
    try:
        return float(re.sub(r"[^\d.]", "", x)) if isinstance(x, str) else float(x)
    except (TypeError, ValueError):
        return None


def _reward(c):
    """回傳 (類型文字, 現金 USD 或 None)。reward 可能是字串（"$75,000"、"Knowledge"）或物件。"""
    r = c.get("reward")
    rtype = c.get("rewardType") or c.get("rewardTypeName") or c.get("rewardCurrency")
    qty = c.get("rewardQuantity")
    if isinstance(r, dict):
        rtype = rtype or r.get("type") or r.get("currency") or r.get("name")
        qty = qty if qty is not None else r.get("quantity") or r.get("amount")
    elif isinstance(r, str):
        rtype = rtype or r
        qty = qty if qty is not None else r
    elif isinstance(r, (int, float)):
        qty = qty if qty is not None else r
    rtype = clean(rtype) or ""
    if _NO_CASH.search(rtype):
        return rtype, None
    n = _num(qty)
    if n and n > 0 and (not rtype or _USD.search(rtype) or _USD.search(str(r or "")) or str(rtype).replace(",", "").strip().isdigit()):
        return rtype, int(n)
    return rtype, None


def _list(d):
    if isinstance(d, list):
        return d
    for k in ("competitions", "items", "results"):
        if isinstance(d.get(k), list):
            return d[k]
    raise RuntimeError(f"Kaggle 回應格式不認得（欄位：{sorted(d)[:8]}）")


def fetch(fetched_at):
    d = post_json(URL, {"pageSize": 1000},
                  headers={"User-Agent": BROWSER_UA, "Origin": "https://www.kaggle.com",
                           "Referer": "https://www.kaggle.com/competitions"})
    comps = _list(d)
    if not comps:
        return []
    day = today()
    out = []
    for c in comps:
        dl = to_date(c.get("deadline") or c.get("deadlineDate"))
        slug = _slug(c)
        title = clean(c.get("title") or c.get("competitionTitle"), 160)
        if not (dl and dl > day and slug and title):
            continue                                   # 已截止（或沒有截止日／網址）
        cats = _names(c.get("categories"))
        low = " ".join(cats).lower() + " " + " ".join(str(c.get(k) or "") for k in ("type", "competitionType", "format")).lower()
        if c.get("isInClass") or "inclass" in low.replace(" ", "").replace("-", ""):
            continue                                   # 課堂競賽
        rtype, usd = _reward(c)
        if "getting started" in low or "getting-started" in low or (_NO_CASH.search(rtype) and not usd):
            continue                                   # Getting Started／Knowledge／Kudos
        if "playground" in low and not usd:
            continue                                   # Playground 沒有現金獎
        host = clean(c.get("hostName") or c.get("host") or c.get("organizationName"), 120)
        out.append(make_item(
            source=NAME, ref=slug, category="hackathon",
            title=title, provider="Kaggle", url=f"https://www.kaggle.com/competitions/{slug}",
            description=c.get("briefDescription") or c.get("description"),
            value=f"獎金 USD {usd:,}" if usd else None, prize_usd=usd or None,
            claim_deadline=dl, mode="online", region=["global"],
            tags=["kaggle"] + cats,
            extra={k: v for k, v in {"host": host, "teams": c.get("totalTeams")}.items() if v},
            fetched_at=fetched_at,
        ))
    return out
