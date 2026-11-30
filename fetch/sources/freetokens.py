"""luongnv89/freetokens：index.json（額度 offers + 付費折扣 deals）。"""
from ..common import get_json, raw_gh, make_item, is_student_only

NAME = "freetokens"
HOME = "https://freetokens.custats.info/"
CAT = {"startup_program": "startup", "student": None}   # None = 不收；其餘都進 credit
REVIEW = {"verified": "verified"}


def fetch(fetched_at):
    d = get_json(raw_gh("luongnv89/freetokens", "index.json"))
    out = []
    for o in d.get("offers", []):
        if o.get("status") != "active":
            continue
        cat = CAT.get(o.get("category"), "credit")
        if cat is None or is_student_only(o.get("title"), o.get("amount")):
            continue
        out.append(make_item(
            source=NAME, ref=o["slug"], category=cat,
            title=o.get("title"), provider=o.get("provider"),
            url=o.get("source_url"), src_url=f"{HOME}offers/{o['slug']}.html",
            value=o.get("amount"), description=o.get("amount"),
            claim_deadline=o.get("expiry_date"),
            signup=(o.get("signup") == "required") if o.get("signup") else None,
            tags=[o.get("category", "").replace("_", "-")],
            verified_at=o.get("verified_date"),
            src_status=f"{o.get('review_status')}/{o.get('verification')}",
            review_status=REVIEW.get(o.get("review_status"), "pending"),
            extra={"added_date": o.get("added_date")},
            fetched_at=fetched_at,
        ))
    for o in d.get("deals", []):
        price = " → ".join(x for x in [o.get("regular_price"), o.get("deal_price")] if x)
        out.append(make_item(
            source=NAME, ref=f"deal:{o['slug']}", category="deal",
            title=o.get("title"), provider=o.get("provider"),
            url=o.get("source_url"),
            value=o.get("discount"), description=o.get("description"),
            claim_deadline=o.get("expiry_date"),
            validity=o.get("expiry_note"),
            tags=[(o.get("category") or "").replace("_", "-"), o.get("occasion") or ""],
            verified_at=o.get("verified_date"),
            extra={k: v for k, v in {"price": price or None, "promo_code": o.get("promo_code"),
                                      "starts": o.get("start_date")}.items() if v},
            fetched_at=fetched_at,
        ))
    return out
