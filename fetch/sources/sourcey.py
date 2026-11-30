"""sourcey/startup-credits：整包 tarball 解開，每家公司一個 YAML，取 active 的新創方案。"""
import io
import tarfile

import yaml

from ..common import http_get, make_item

NAME = "sourcey"
TARBALL = "https://codeload.github.com/sourcey/startup-credits/tar.gz/refs/heads/main"


def _money(v):
    amt = (v or {}).get("amount") or {}
    if "minor_units" not in amt:
        return None
    usd = amt["minor_units"] / 100
    cur = amt.get("currency", "USD")
    pre = "最高 " if v.get("kind") == "up-to" else ""
    return f"{pre}{'$' if cur == 'USD' else cur + ' '}{usd:,.0f}", usd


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
                value, usd = None, None
                for b in benefits:
                    mv = _money(b.get("value"))
                    if mv and (usd is None or mv[1] > usd):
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
                        "access": (o.get("access") or {}).get("method"),
                        "effective_from": str((o.get("lifecycle") or {}).get("effective_from") or "")[:10] or None,
                    }.items() if v},
                    fetched_at=fetched_at,
                ))
    return out
