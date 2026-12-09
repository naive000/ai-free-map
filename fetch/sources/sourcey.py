"""sourcey/startup-credits：整包 tarball 解開，每家公司一個 YAML，取 active 的新創方案。"""
import io
import tarfile

import yaml

from ..common import http_get, make_item

NAME = "sourcey"
TARBALL = "https://codeload.github.com/sourcey/startup-credits/tar.gz/refs/heads/main"


# ISO 4217 小數位數：minor_units 是「最小貨幣單位」的整數，換成主單位要除以 10**小數位。
# 預設 2 位（USD、EUR、INR、NGN…）；零小數幣別（KRW、JPY…）不能除以 100，三位小數的（KWD…）除以 1000。
CURRENCY_DECIMALS = {
    "KRW": 0, "JPY": 0, "VND": 0, "CLP": 0, "ISK": 0, "UGX": 0, "PYG": 0, "XAF": 0, "XOF": 0, "XPF": 0,
    "RWF": 0, "KMF": 0, "DJF": 0, "GNF": 0, "BIF": 0, "VUV": 0,
    "BHD": 3, "KWD": 3, "OMR": 3, "JOD": 3, "TND": 3, "LYD": 3, "IQD": 3,
}


def _money(v):
    """回傳 (顯示文字, 美元金額或 None)。prize_usd 只放真正的美元：非美元不換算（沒有可信的匯率來源，
    寫死匯率會過期又誤導排序），value 保留原幣別文字，prize_usd 留 None；精選與前端排序對沒有金額的項目另有處理。"""
    amt = (v or {}).get("amount") or {}
    if "minor_units" not in amt:
        return None
    cur = str(amt.get("currency") or "USD").upper()
    major = amt["minor_units"] / 10 ** CURRENCY_DECIMALS.get(cur, 2)
    pre = "最高 " if v.get("kind") == "up-to" else ""
    return f"{pre}{'$' if cur == 'USD' else cur + ' '}{major:,.0f}", (major if cur == "USD" else None), major, cur


def _statements(rule, out):
    if not isinstance(rule, dict):
        return
    if rule.get("statement"):
        out.append(rule["statement"])
    for r in rule.get("rules") or []:
        _statements(r, out)


def fetch(fetched_at):
    raw = http_get(TARBALL, binary=True, timeout=120)
    out = []
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as t:
        for m in t.getmembers():
            if "/entities/" not in m.name or not m.name.endswith(".yaml"):
                continue
            d = yaml.safe_load(t.extractfile(m)) or {}
            ent = d.get("entity") or {}
            srcs = {s.get("source_id"): s.get("url") for s in d.get("sources") or []}
            site = ((d.get("profile") or {}).get("links") or {}).get("site")
            for o in d.get("offers") or []:
                if (o.get("lifecycle") or {}).get("status") != "active":
                    continue
                benefits = (o.get("economics") or {}).get("benefits") or []
                kinds = {b.get("kind") for b in benefits}
                value, usd, best = None, None, None
                for b in benefits:
                    mv = _money(b.get("value"))
                    # 同一筆有多個金額時取最大的；不同幣別無法互比就只比同幣別，其餘維持先到先得
                    if mv and (best is None or (mv[3] == best[3] and mv[2] > best[2])):
                        best = mv
                        value, usd = f"{mv[0]} {'credits' if b.get('kind') == 'credit' else ''}".strip(), mv[1]
                if not value:
                    value = (benefits[0].get("description") if benefits else None) or o.get("summary")
                elig = []
                _statements((o.get("eligibility") or {}).get("rule"), elig)
                first_src = next((srcs.get(s) for s in o.get("source_ids") or [] if srcs.get(s)), None)
                out.append(make_item(
                    source=NAME, ref=f"{ent.get('slug')}/{o.get('offer_slug') or o.get('offer_id')}", category="startup",
                    title=o.get("title"), provider=ent.get("name"),
                    url=(o.get("access") or {}).get("url") or o.get("terms_url") or first_src or site,
                    src_url=f"https://sourcey.com/startup-credits/{ent.get('slug', '')}",
                    value=value, prize_usd=usd,
                    description="\n".join([o.get("summary") or ""] + ["• " + b["description"] for b in benefits if b.get("description")]),
                    eligibility="；".join(elig[:6]) or None,
                    tags=[ent.get("category") or ""] + sorted(k for k in kinds if k and k != "other"),
                    # effective_from 是方案生效日，不是人工核對日，不能當 verified_at
                    extra={k: v for k, v in {
                        # 非美元：原幣別金額放 extra（prize_usd 只放美元）；featured.py 的 FX 表會自己換算排序，不認識的幣別（NGN、INR…）不算金額
                        "amount": best[2] if best and best[3] != "USD" else None,
                        "currency": best[3] if best and best[3] != "USD" else None,
                        "access": (o.get("access") or {}).get("method"),
                        "effective_from": str((o.get("lifecycle") or {}).get("effective_from") or "")[:10] or None,
                    }.items() if v},
                    fetched_at=fetched_at,
                ))
    return out
