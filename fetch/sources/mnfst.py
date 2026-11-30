"""mnfst/awesome-free-llm-apis：data.json（只收永久免費的 LLM API）。"""
from ..common import get_json, raw_gh, make_item, card_required, clean

NAME = "mnfst"


def fetch(fetched_at):
    d = get_json(raw_gh("mnfst/awesome-free-llm-apis", "data.json"))
    out = []
    for p in d.get("providers", []):
        desc = p.get("description") or ""
        models = [m.get("id") or m.get("name") for m in (p.get("models") or [])][:12]
        # 模板標題「X 永久免費 API」：有模型清單就改成「X：模型…」，沒有就保留原樣
        title = f"{p.get('name')}：{'、'.join(models[:3])}" if models else f"{p.get('name')} 永久免費 API"
        out.append(make_item(
            source=NAME, ref=p.get("name"), category="credit",
            title=title, provider=p.get("name"),
            url=p.get("url"), src_url="https://github.com/mnfst/awesome-free-llm-apis",
            value=desc.split(". ")[1] if desc.count(". ") >= 1 and len(desc.split(". ")[0]) < 30 else desc,
            description=desc + (f"\n\n模型：{', '.join(models)}" if models else ""),
            requires_card=card_required(desc),
            tags=[(p.get("category") or "").replace("_", "-"), "permanent"],
            verified_at=d.get("lastUpdated"),
            extra={"api_base": p.get("baseUrl"), "country": p.get("country")},
            generic=True, fetched_at=fetched_at,
        ))
    return out
