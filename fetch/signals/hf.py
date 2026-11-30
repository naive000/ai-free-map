"""Hugging Face 趨勢榜：新模型（14 天內）或今天首次進榜。"""
import datetime as dt
import re

from fetch.common import get_json
from .base import signal, tw_date

URL = "https://huggingface.co/api/models?sort=trendingScore&limit=30"
QUANT = re.compile(r"-GGUF|-AWQ|-GPTQ|-4bit|-8bit|^mlx-community/", re.I)
TOP = 10
NEW_DAYS = 14


def collect(ctx):
    rows = get_json(URL)
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("HF 回傳空清單")
    rows = [r for r in rows if r.get("id") and not QUANT.search(r["id"]) and "gguf" not in (r.get("tags") or [])][:TOP]
    prev = (ctx["load_state"]("hf") or {}).get("board")
    prev = set(prev) if prev is not None else None
    items, created = [], []
    for rank, r in enumerate(rows, 1):
        mid = r["id"]
        c = None
        try:
            c = dt.datetime.fromisoformat((r.get("createdAt") or "").replace("Z", "+00:00"))
        except ValueError:
            pass
        if c:
            created.append(c)
        is_new = bool(c) and ctx["now"] - c <= dt.timedelta(days=NEW_DAYS)
        first_board = prev is not None and mid not in prev
        if not (is_new or first_board):
            continue
        why = "近 14 天新模型" if is_new else "首次進榜"
        meta = "、".join(x for x in (r.get("pipeline_tag"), r.get("library_name")) if x)
        items.append(signal(
            id=f"hf:trending:{mid}", date=ctx["today"], kind="trending", source="hf",
            title=f"Hugging Face 熱門模型 {mid}（趨勢第 {rank}，{r.get('likes', 0)} 讚）", url=f"https://huggingface.co/{mid}",
            score=(65 if is_new else 50) + (TOP - rank), published_at=tw_date(c) if c else None,
            summary=f"{why}；{meta}；下載 {r.get('downloads', 0)}，趨勢分 {r.get('trendingScore', 0)}。",
            tags=["hf", "model", "trending"]))
    return [{"name": "hf", "items": items, "stale": False, "error": None,
             "last_item_at": tw_date(max(created)) if created else None,
             "state": ("hf", {"fetched_at": ctx["now_iso"], "board": [r["id"] for r in rows]})}]
