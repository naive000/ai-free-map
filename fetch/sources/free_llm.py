"""nejib1/Free-LLM：data/providers.json（供應商層級的免費 LLM API）。"""
from ..common import get_json, raw_gh, make_item, is_placeholder, clean

NAME = "free_llm"


def fetch(fetched_at):
    d = get_json(raw_gh("nejib1/Free-LLM", "data/providers.json"))
    rows = d if isinstance(d, list) else d.get("providers", [])
    out = []
    for p in rows:
        # 佔位文字（Not published、See provider…）一律當成沒有，改往下一個欄位找
        value = next((v for v in (p.get("credits"), p.get("daily_limit"), p.get("rate_limit")) if not is_placeholder(v)), None)
        models = [m.get("name") or m.get("id") for m in (p.get("models") or [])][:12]
        # 模板標題「X 免費 API」：有具體額度或模型就改成「X：摘要」，沒有就保留原樣
        brief = clean(value, 60) if value and len(clean(value)) <= 60 else ("、".join(models[:3]) if models else None)
        title = f"{p.get('name')}：{brief}" if brief else f"{p.get('name')} 免費 API"
        desc = "；".join(x for x in [
            f"免費類型：{p.get('free_tier')}" if p.get("free_tier") else None,
            f"速率限制：{p['rate_limit']}" if p.get("rate_limit") else None,
            f"每日上限：{p['daily_limit']}" if p.get("daily_limit") else None,
            f"OpenAI 相容 base URL：{p['openai_base_url']}" if p.get("openai_base_url") else None,
            f"模型：{', '.join(models)}" if models else None,
        ] if x)
        out.append(make_item(
            source=NAME, ref=p["slug"], category="credit",
            title=title, provider=p.get("name"),
            url=p.get("website") or p.get("url"), src_url=p.get("url"),
            value=value, description=desc, validity=p.get("credits_duration"),
            signup=None if not p.get("signup_requirement") else p["signup_requirement"] != "no",
            tags=[p.get("category") or "", p.get("type") or "", "openai-compatible" if p.get("openai_compatible") else ""],
            src_status=f"{p.get('free_tier')}{'/verified' if p.get('verified') else ''}",
            review_status="verified" if p.get("verified") else "pending",
            extra={"models": models} if models else {},
            generic=True, fetched_at=fetched_at,
        ))
    return out
