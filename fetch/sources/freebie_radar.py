"""haiying-ai/ai-freebie-radar：中國 AI 平台每日簽到／新人額度（data/activities.json）。"""
from ..common import get_json, raw_gh, make_item

NAME = "freebie_radar"


def fetch(fetched_at):
    d = get_json(raw_gh("haiying-ai/ai-freebie-radar", "data/activities.json"))
    rows = d if isinstance(d, list) else next((v for v in d.values() if isinstance(v, list)), [])
    out = []
    for a in rows:
        if a.get("status") != "active":
            continue
        out.append(make_item(
            source=NAME, ref=str(a.get("id")), category="checkin",
            title=a.get("title"), provider=a.get("platform"),
            url=a.get("url"), src_url="https://github.com/haiying-ai/ai-freebie-radar",
            value=a.get("credit_value"),
            description="\n\n".join(x for x in [a.get("summary"), a.get("rules") and "規則：" + a["rules"]] if x),
            claim_deadline=a.get("expires_at"), region=["china"],
            tags=[a.get("category") or "", a.get("platform_type") or ""],
            verified_at=(a.get("checked_at") or a.get("last_updated") or "")[:10] or None,
            src_status=a.get("source"),
            fetched_at=fetched_at,
        ))
    return out
