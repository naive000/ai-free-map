"""黑客松：SEPURI-SAI-KRISHNA/Hackathon-Radar（Devpost/Devfolio/Unstop/MLH 彙整）；失敗時改抓 Devpost 官方 JSON。"""
import re

from ..common import get_json, raw_gh, make_item, to_date, clean, is_student_only, TITLE_BLACKLIST

NAME = "hackathons"
_LOC_REGION = [
    ("india", re.compile(r"\bindia\b|\b(mumbai|delhi|bengaluru|bangalore|chennai|hyderabad|pune|kolkata)\b", re.I)),
    ("us", re.compile(r"\busa\b|\bunited states\b|\bu\.s\.a?\b", re.I)),
    ("canada", re.compile(r"\bcanada\b", re.I)),
    ("uk", re.compile(r"\b(uk|united kingdom|england|scotland)\b", re.I)),
    ("taiwan", re.compile(r"taiwan|台灣|臺灣", re.I)),
]


def _loc_region(loc):
    """地點文字 → 國家；認不出來回 other。"""
    for name, rx in _LOC_REGION:
        if rx.search(loc):
            return name
    return "other"


def _skip_title(title):
    return bool(TITLE_BLACKLIST.search(title or "")) or is_student_only(title, edu=False)


def _from_radar(fetched_at):
    d = get_json(raw_gh("SEPURI-SAI-KRISHNA/Hackathon-Radar", "public/data/hackathons.json", "master"))
    out = []
    for h in d["hackathons"]:
        if h.get("status") == "ended" or _skip_title(h.get("title")):
            continue
        if (h.get("eligibility") or {}).get("studentOnly"):
            continue                      # 限學生的活動直接排除（SPEC：V2 不收學生）
        prize = h.get("prize") or {}
        usd = prize.get("usd")
        value = f"獎金 {prize['raw']}" if usd else None
        el = h.get("eligibility") or {}
        notes = []
        if el.get("womenOnly"):
            notes.append("限女性")
        if el.get("countries"):
            notes.append("限 " + "、".join(el["countries"]))
        platforms = [s.get("source") for s in h.get("sources", []) if s.get("source")]
        loc = h.get("location") or ""
        if platforms and set(platforms) == {"unstop"}:
            region = ["india"]            # Unstop 是印度平台，活動預設印度
        elif el.get("countries"):
            region = list(el["countries"])      # common.normalize_regions 會統一寫法
        elif h.get("mode") == "online":
            region = ["global"]
        elif loc.strip():
            region = [_loc_region(loc)]
        else:
            region = ["unknown"]          # 線下但沒給地點（MLH 等）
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
                                      "hackathon_status": h.get("status"),
                                      "organizer": clean(h.get("organizer"), 120)}.items() if v},
            fetched_at=fetched_at,
        ))
    return out


def _from_devpost(fetched_at):
    out = []
    for page in range(1, 9):
        d = get_json(f"https://devpost.com/api/hackathons?status[]=open&status[]=upcoming&page={page}")
        for h in d.get("hackathons", []):
            if _skip_title(h.get("title")):
                continue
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
                region=["global"] if online else [_loc_region(loc)],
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
