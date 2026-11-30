"""OpenRouter 模型清單 diff：新模型、降價、:free 上下架、即將下架。"""
import datetime as dt

from fetch.common import TZ, clean, get_json
from .base import signal, tw_date

URL = "https://openrouter.ai/api/v1/models"
SITE = "https://openrouter.ai/"
DROP_MIN = 0.20          # 降幅門檻
NEW_HOURS = 48
EXPIRE_DAYS = 14


def _price(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f >= 0 else None          # -1 代表動態計價，忽略


def _snap(m):
    p = m.get("pricing") or {}
    return {"name": clean(m.get("name")) or m["id"], "prompt": p.get("prompt"), "completion": p.get("completion"),
            "created": m.get("created"), "expiration_date": m.get("expiration_date")}


def _fmt(per_token):
    v = per_token * 1e6
    return f"${v:.2f}" if v >= 0.01 or v == 0 else f"${v:.4f}"


def _name(n):
    n = clean(n) or ""
    return n[:-7].rstrip() if n.lower().endswith("(free)") else n


def collect(ctx):
    models = (get_json(URL) or {}).get("data") or []
    models = [m for m in models if m.get("id")]
    if not models:
        raise RuntimeError("OpenRouter 回傳 0 個模型")
    cur = {m["id"]: _snap(m) for m in models}
    prev = (ctx["load_state"]("openrouter") or {}).get("models")
    if prev and len(cur) < len(prev) * 0.5:
        raise RuntimeError(f"模型數從 {len(prev)} 掉到 {len(cur)}，疑似不完整，不採用")

    day, now = ctx["today"], ctx["now"]
    cands = []

    def add(kind, mid, snap, title, score, tags, summary, published=None, idsuffix=""):
        cands.append(signal(id=f"openrouter:{kind}:{mid}{idsuffix}", date=day, kind=kind, source="openrouter",
                            title=title, url=SITE + mid, score=score, published_at=published,
                            summary=summary, tags=tags))

    created_dates = []
    free_added_ids = set()
    for mid, s in cur.items():
        c = s.get("created")
        if isinstance(c, (int, float)):
            created_dates.append(c)

    if prev is not None:
        for mid, s in cur.items():
            if mid.endswith(":free") and mid not in prev:
                free_added_ids.add(mid)
                add("free_added", mid, s, f"OpenRouter 新增免費模型 {_name(s['name'])}", 90, ["free", "model", "quota"],
                    f"{mid} 上架於 OpenRouter 免費額度（{_name(s['name'])}）。",
                    tw_date(dt.datetime.fromtimestamp(s["created"], dt.timezone.utc)) if s.get("created") else None)
        for mid, s in prev.items():
            if mid.endswith(":free") and mid not in cur:
                add("free_removed", mid, s, f"OpenRouter 免費模型下架 {_name(s['name'])}", 90, ["free", "model", "quota"],
                    f"{mid} 已從 OpenRouter 模型清單消失。")
        for mid, s in cur.items():
            o = prev.get(mid)
            if not o:
                continue
            parts, key = [], []
            for field, label in (("prompt", "輸入價"), ("completion", "輸出價")):
                a, b = _price(o.get(field)), _price(s.get(field))
                if a and b is not None and b <= a * (1 - DROP_MIN):
                    parts.append(f"{label} {_fmt(a)} → {_fmt(b)}（-{round((1 - b / a) * 100)}%）")
                    key.append(f"{field}={s.get(field)}")
            if parts:
                add("price_drop", mid, s, f"{_name(s['name'])} " + "、".join(parts) + " /M tokens", 80, ["price", "model"],
                    f"{mid} 降價：" + "；".join(parts) + "（每百萬 tokens）。", idsuffix=":" + ",".join(key))

    for mid, s in cur.items():
        c = s.get("created")
        if isinstance(c, (int, float)) and now - dt.datetime.fromtimestamp(c, dt.timezone.utc) <= dt.timedelta(hours=NEW_HOURS) \
                and mid not in free_added_ids:
            free = mid.endswith(":free") or (_price(s.get("prompt")) == 0 and _price(s.get("completion")) == 0)
            add("model_new", mid, s, f"OpenRouter 新模型 {_name(s['name'])}", 70, ["model", "new"] + (["free"] if free else []),
                f"{mid} 於 {tw_date(dt.datetime.fromtimestamp(c, dt.timezone.utc))} 上架。"
                f" 輸入 {_fmt(_price(s['prompt']) or 0)}／輸出 {_fmt(_price(s['completion']) or 0)} 每百萬 tokens。",
                tw_date(dt.datetime.fromtimestamp(c, dt.timezone.utc)))
        exp = s.get("expiration_date")
        if exp:
            try:
                d = dt.date.fromisoformat(str(exp)[:10])
            except ValueError:
                continue
            left = (d - dt.date.fromisoformat(day)).days
            if 0 <= left <= EXPIRE_DAYS:
                add("expiring", mid, s, f"OpenRouter 模型 {_name(s['name'])} 將於 {d.isoformat()} 下架（剩 {left} 天）",
                    75 if left <= 7 else 65, ["model", "expiring"],
                    f"{mid} 的 expiration_date 為 {d.isoformat()}，請改用替代模型。", idsuffix=f":{d.isoformat()}")

    last = max(created_dates) if created_dates else None
    return [{"name": "openrouter", "items": cands, "stale": False, "error": None,
             "last_item_at": tw_date(dt.datetime.fromtimestamp(last, dt.timezone.utc)) if last else None,
             "state": ("openrouter", {"fetched_at": ctx["now_iso"], "models": cur})}]
