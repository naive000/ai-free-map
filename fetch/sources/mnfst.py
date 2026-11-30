"""mnfst/awesome-free-llm-apis：data.json（只收永久免費的 LLM API）。"""
from ..common import get_json, raw_gh, make_item

NAME = "mnfst"


def fetch(fetched_at):
    d = get_json(raw_gh("mnfst/awesome-free-llm-apis", "data.json"))
    out = []
    for p in d.get("providers", []):
        desc = p.get("description") or ""
        models = [m.get("id") or m.get("name") for m in (p.get("models") or [])][:12]
        out.append(make_item(
            source=NAME, ref=p.get("name"), category="credit",
            title=f"{p.get('name')} 永久免費 API", provider=p.get("name"),
            url=p.get("url"), src_url="https://github.com/mnfst/awesome-free-llm-apis",
            value=desc.split(". ")[1] if desc.count(". ") >= 1 and len(desc.split(". ")[0]) < 30 else desc,
            description=desc + (f"\n\n模型：{', '.join(models)}" if models else ""),
            requires_card=True if "card" in desc.lower() and "no card" not in desc.lower() else None,
            tags=[(p.get("category") or "").replace("_", "-"), "permanent"],
            verified_at=d.get("lastUpdated"),
            extra={"api_base": p.get("baseUrl"), "country": p.get("country")},
            generic=True, fetched_at=fetched_at,
        ))
    return out
