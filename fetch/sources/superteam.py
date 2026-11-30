"""Superteam Earn（Solana 生態賞金）：公開 listings API；只收開放中、未截止、標題帶 AI 關鍵字的。0 筆是正常結果。"""
import re

from ..common import get_json, make_item, to_date, today, clean

NAME = "superteam"
URL = "https://earn.superteam.fun/api/listings/"
AI_RE = re.compile(r"\b(ai|llm|agents?|gpt|models?|ml|machine learning|data)\b", re.I)


def fetch(fetched_at):
    d = get_json(URL)
    if not isinstance(d, list):
        d = d.get("listings") or d.get("data") if isinstance(d, dict) else None
    if not isinstance(d, list):
        raise RuntimeError("Superteam 回應格式不認得")
    day, out = today(), []
    for x in d:
        title = clean(x.get("title"), 160)
        dl = to_date(x.get("deadline"))
        text = f"{title or ''} {x.get('description') or ''}"
        if str(x.get("status") or "").upper() != "OPEN" or not (dl and dl >= day) or not title or not AI_RE.search(text):
            continue
        amt, token = x.get("rewardAmount"), clean(x.get("token")) or ""
        usd = int(amt) if amt and token.upper() in ("USDC", "USDT") else None
        value = f"獎金 {int(amt):,} {token}".strip() if amt else None
        sp = x.get("sponsor") or {}
        out.append(make_item(
            source=NAME, ref=x.get("id") or x["slug"], category="hackathon",
            title=title, provider="Superteam Earn", url=f"https://superteam.fun/earn/listing/{x['slug']}",
            value=value, prize_usd=usd, claim_deadline=dl, mode="online", region=["global"],
            tags=["bounty", "superteam", "web3"],
            extra={k: v for k, v in {"sponsor": clean(sp.get("name"), 80), "kind": x.get("type"),
                                      "token": token or None,
                                      "submissions": (x.get("_count") or {}).get("Submission")}.items() if v},
            fetched_at=fetched_at,
        ))
    return out
