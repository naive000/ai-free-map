"""precis1onz/tokenation：EVERGREEN.md / LIMIT-TIME.md 的 Markdown 表格 → 依供應商彙整 AA 評分。"""
import re

from ..common import http_get, raw_gh, make_item, to_date

NAME = "tokenation"
FILES = {"EVERGREEN.md": "evergreen", "LIMIT-TIME.md": "limited-time"}


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _plain(s):
    return re.sub(r"[*`]", "", s or "").strip()


def parse(md):
    rows, header = [], None
    for line in md.splitlines():
        if not line.startswith("|"):
            header = None if not line.strip() else header
            continue
        cells = _cells(line)
        if header is None:
            header = [_plain(c).lower() for c in cells]
            continue
        if set(line.replace("|", "").strip()) <= set("-: "):
            continue
        row = dict(zip(header, cells))
        if "provider" in row and "score" in row:
            link = re.search(r"\]\((https?://[^)]+)\)", row.get("link", ""))
            rows.append({
                "provider": _plain(row["provider"]),
                "model": _plain(row.get("model id")),
                "overview": _plain(row.get("overview")),
                "quota": _plain(row.get("free quota")),
                "until": _plain(row.get("free until") or row.get("deadline") or ""),
                "score": float(re.sub(r"[^\d.]", "", row["score"]) or 0) or None,
                "url": link.group(1) if link else None,
            })
    return rows


def fetch(fetched_at):
    groups = {}
    for fname, kind in FILES.items():
        for r in parse(http_get(raw_gh("precis1onz/tokenation", fname))):
            g = groups.setdefault((r["provider"], kind), {"rows": [], "kind": kind})
            g["rows"].append(r)
    out = []
    for (prov, kind), g in groups.items():
        rows = sorted(g["rows"], key=lambda r: r["score"] or 0, reverse=True)
        top = rows[0]
        models = [r["model"] for r in rows if r["model"]]
        until = next((to_date(r["until"]) for r in rows if to_date(r["until"])), None)
        out.append(make_item(
            source=NAME, ref=f"{kind}:{prov}", category="credit",
            title=f"{prov} {'限時免費' if kind == 'limited-time' else '免費層'}", provider=prov,
            url=top["url"] or "https://github.com/precis1onz/tokenation",
            src_url=f"https://github.com/precis1onz/tokenation/blob/main/{'LIMIT-TIME' if kind == 'limited-time' else 'EVERGREEN'}.md",
            value=top["quota"], description=f"最高分模型 {top['model']}：{top['overview']}\n可用模型：{', '.join(models[:15])}",
            claim_deadline=until, score=top["score"],
            tags=[kind, "llm"], extra={"models": models[:15]},
            generic=True, fetched_at=fetched_at,
        ))
    return out
