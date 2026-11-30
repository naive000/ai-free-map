"""黑客松：SEPURI-SAI-KRISHNA/Hackathon-Radar（Devpost/Devfolio/Unstop/MLH 彙整）；失敗時改抓 Devpost 官方 JSON。"""
import re

from ..common import get_json, raw_gh, make_item, to_date, clean

NAME = "hackathons"


def _from_radar(fetched_at):
    d = get_json(raw_gh("SEPURI-SAI-KRISHNA/Hackathon-Radar", "public/data/hackathons.json", "master"))
    out = []
    for h in d["hackathons"]:
        if h.get("status") == "ended":
            continue
        prize = h.get("prize") or {}
        usd = prize.get("usd")
        value = f"獎金 {prize['raw']}" if usd else None
        el = h.get("eligibility") or {}
        notes = []
        if el.get("studentOnly"):
            notes.append("限學生")
        if el.get("womenOnly"):
            notes.append("限女性")
        if el.get("countries"):
            notes.append("限 " + "、".join(el["countries"]))
        platforms = [s.get("source") for s in h.get("sources", []) if s.get("source")]
        loc = h.get("location") or ""
        region = ["global"] if h.get("mode") == "online" else []
        if re.search(r"\bindia\b", loc, re.I):
            region.append("india")
        elif re.search(r"taiwan|台灣|臺灣", loc, re.I):
            region.append("taiwan")
        elif loc and h.get("mode") != "online":
            region.append("other")
        out.append(make_item(
            source=NAME, ref=h["id"], category="hackathon",
            title=h.get("title"), provider=(h.get("sources") or [{}])[0].get("sourceName") or "Hackathon",
            url=h.get("url"),
            value=value, prize_usd=usd or None,
            description=re.sub(r"[#*_>`\[\]]", "", h.get("description") or ""),
            claim_deadline=h.get("registrationEndsAt") or h.get("endsAt"),
            starts_at=h.get("startsAt"), ends_at=h.get("endsAt"),
            mode=h.get("mode") if h.get("mode") in ("online", "offline", "hybrid") else None,
            location=loc, region=region,
            tags=(h.get("themes") or []) + (h.get("tags") or []) + platforms,
            eligibility="；".join(notes) or None,
            src_status=h.get("status"),
            extra={k: v for k, v in {"participants": h.get("participants"), "platforms": platforms,
                                      "duration_days": h.get("durationDays"), "image": h.get("imageUrl"),
                                      "hackathon_status": h.get("status")}.items() if v},
            fetched_at=fetched_at,
        ))
    return out


def _from_devpost(fetched_at):
    out = []
    for page in range(1, 9):
        d = get_json(f"https://devpost.com/api/hackathons?status[]=open&status[]=upcoming&page={page}")
        for h in d.get("hackathons", []):
            raw = clean(h.get("prize_amount"))
            digits = re.sub(r"[^\d]", "", raw or "")
            loc = (h.get("displayed_location") or {}).get("location") or ""
            online = loc.lower() == "online"
            out.append(make_item(
                source="devpost", ref=str(h["id"]), category="hackathon",
                title=h.get("title"), provider="Devpost", url=h.get("url"),
                value=f"獎金 {raw}" if digits and digits != "0" else None,
                prize_usd=int(digits) if digits else None,
                claim_deadline=to_date(h.get("submission_period_dates", "")),  # 粗略；Devpost 只給文字區間
                mode="online" if online else "offline", location=loc,
                region=["global"] if online else ["other"],
                tags=[t["name"] for t in h.get("themes", [])] + ["devpost"],
                extra={"participants": h.get("registrations_count"),
                       "period": h.get("submission_period_dates")},
                fetched_at=fetched_at,
            ))
        if len(d.get("hackathons", [])) < 9:
            break
    return out


def fetch(fetched_at):
    try:
        items = _from_radar(fetched_at)
        if len(items) >= 20:
            return items
        raise RuntimeError(f"Hackathon-Radar 只回 {len(items)} 筆")
    except Exception as e:  # noqa: BLE001
        print(f"  ! Hackathon-Radar 失敗（{e}），改用 Devpost 備援")
        return _from_devpost(fetched_at)
