"""aifree.dev 官方 JSON API（CC BY 4.0，需標出處）。"""
from ..common import get_json, make_item, is_student_only, is_student_eligibility

NAME = "aifree"
API = "https://aifree.dev/api/v1/offers?limit=50&page={}"
SKIP_TYPES = {"student-program"}
EDU_AUDIENCES = {"students", "educators", "teachers"}
UNIT = {"credits": "credits", "tokens": "tokens", "usd": "USD", "requests": "requests", "minutes": "分鐘"}


def _period(x):
    if isinstance(x, dict):
        x = x.get("period") or x.get("interval") or x.get("every") or x.get("unit")
    return x if isinstance(x, str) else ""


def _amount(o):
    a = o.get("amount")
    if not isinstance(a, dict) or a.get("value") is None:
        return o.get("headline")
    v = a["value"]
    unit = a.get("unit") or ""
    num = f"${v:,}" if unit.lower() in ("usd", "$") else f"{v:,} {UNIT.get(unit, unit)}"
    per = {"daily": "/天", "monthly": "/月", "weekly": "/週"}.get(_period(o.get("resets")), "/期" if a.get("recurring") else "")
    return f"{num}{per}"


def fetch(fetched_at):
    out, page, pages = [], 1, 1
    while page <= pages and page <= 20:
        d = get_json(API.format(page))
        pages = d.get("meta", {}).get("pages", 1)
        for o in d.get("data", []):
            aud = set(o.get("audiences") or [])
            if o.get("freeType") in SKIP_TYPES or (aud and aud <= EDU_AUDIENCES):
                continue
            if is_student_only(o.get("name")) or is_student_eligibility((o.get("eligibility") or {}).get("summary")):
                continue
            if o.get("riskStatus") not in (None, "", "ok", "none", "clean"):
                continue
            cat = "startup" if o.get("freeType") == "startup-program" or aud == {"startups"} else "credit"
            el = o.get("eligibility") or {}
            regions = el.get("regions") or []     # 國碼收斂交給 common.normalize_regions（≥150 國 → global）
            desc = "\n\n".join(x for x in [o.get("whatYouGet"), o.get("theCatch") and "注意：" + o["theCatch"],
                                            "; ".join(o.get("limits") or [])] if x)
            out.append(make_item(
                source=NAME, ref=o["slug"], category=cat,
                title=o.get("name"), provider=o.get("provider"),
                url=o.get("vendorUrl") or o.get("url"), src_url=o.get("url"),
                value=_amount(o), description=desc,
                claim_deadline=o.get("expiryDate"),
                validity={"daily": "每日重置", "monthly": "每月重置", "weekly": "每週重置"}.get(_period(o.get("resets"))),
                region=regions, requires_card=o.get("cardRequired"), signup=o.get("signupRequired"),
                tags=[o.get("category") or ""] + (o.get("secondaryCategories") or []) + [o.get("freeType") or ""],
                eligibility=el.get("summary"),
                verified_at=(o.get("verifiedAt") or "")[:10] or None,
                src_status=o.get("status"),
                review_status="verified" if o.get("status") == "verified" else "pending",
                extra={k: v for k, v in {"catch": o.get("theCatch"), "api_base": o.get("apiBaseUrl")}.items() if v},
                fetched_at=fetched_at,
            ))
        page += 1
    return out
