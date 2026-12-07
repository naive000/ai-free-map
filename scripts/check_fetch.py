#!/usr/bin/env python3
"""fetch 層的離線單元檢查（全程 monkeypatch，不連網、不碰 data/，快照用暫存資料夾）。

用法：python3 scripts/check_fetch.py
  1. common.AI_RX：英文縮寫區分大小寫且不接英文字母；generative 要詞界（regenerative 不算）
  2. cn_grants：單一子來源失敗 → 沿用上一份屬於它的項目、ERRORS 記錄、其他來源不受影響；已過期的不沿用；全死才 raise
  3. bhuntr：個別競賽頁失敗 → 沿用上一份同 ref 的項目、ERRORS 記錄；失敗頁超過一半 → raise
  4. kstartup／zindi／nedo：請求額度用完不 raise，剩下的不讀詳情（沿用上一份或只用列表資訊）並記 ERRORS
"""
import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["AIINTEL_TODAY"] = "2026-12-08"
os.environ.pop("AIINTEL_OFFLINE", None)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch import common  # noqa: E402
from fetch.sources import bhuntr, cn_grants as cg, kstartup, nedo, zindi  # noqa: E402

DAY = "2026-12-08"
FAILS = []


def check(name, cond, extra=""):
    print(("  PASS " if cond else "  FAIL ") + name + (("  " + str(extra)) if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def refs(items):
    return sorted(common.item_ref(i) for i in items)


class Snap:
    """把 common.SNAP_DIR 指到暫存資料夾，寫入某來源的『上一份快照』。"""

    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="chkfetch-"))
        self.old = common.SNAP_DIR
        common.SNAP_DIR = self.tmp

    def write(self, name, items):
        (self.tmp / f"{name}.json").write_text(json.dumps(items, ensure_ascii=False))

    def close(self):
        common.SNAP_DIR = self.old


@contextlib.contextmanager
def quiet():
    with contextlib.redirect_stdout(io.StringIO()):
        yield


# ---------------------------------------------------------------- 1. AI_RX
def t_ai_rx():
    print("[1] common.AI_RX 誤判")
    for s in ["Regenerative agriculture innovation fund", "Neurodegenerative disease research", "5 ml sample kits",
              "MAIL", "TRAIN", "Ai tools", "gpt", "email list", "Detroit Lions"]:
        check("False：%s" % s, not common.is_ai_related(s))
    for s in ["AI 黑客松", "Generative AI", "generative models", "machine learning", "生成式應用", "GenAI", "LLM apps",
              "Deep Learning workshop", "A.I. for good", "ML Ops 競賽", "AIGC 創作賽", "GPT-5 hackathon"]:
        check("True：%s" % s, common.is_ai_related(s))
    check("多個文字任一命中", common.is_ai_related(None, "no", "AI hackathon"))


# ---------------------------------------------------------------- 2. cn_grants
def cg_item(tag, n, deadline=None, curated=False):
    ref = f"curated-{n}" if curated else f"auto-{tag}-{n}"
    return common.make_item(source="cn_grants", ref=ref, category="grant", title=f"{tag} 公告 {n}", provider="x",
                            url=f"https://example.invalid/{tag}/{n}", fetched_at="2026-12-07T00:00:00Z",
                            region=["china"], claim_deadline=deadline,
                            extra={"kind": "grant", **({"curated": True} if curated else {})})


def t_cn_grants():
    print("[2] cn_grants：子來源失敗沿用上一份")
    snap = Snap()
    saved = (cg.AUTO_SOURCES, cg._curated)
    try:
        prev = [cg_item("ncsti", 1, "2027-01-01"), cg_item("ncsti", 2), cg_item("ncsti", 3, "2026-11-01"),   # 3 已過期
                cg_item("kfqgw", 1), cg_item("curated", 9, curated=True)]
        snap.write("cn_grants", prev)

        def ok(tag):
            return lambda at: [cg_item(tag, 7)]

        def boom(at):
            raise RuntimeError("GET 逾時")

        cg._curated = lambda at: [cg_item("curated", 9, curated=True)]
        cg.AUTO_SOURCES = [("ncsti", boom), ("kfqgw", ok("kfqgw"))]
        with quiet():
            out = cg.fetch("2026-12-08T00:00:00Z")
        r = refs(out)
        print("   ", r)
        check("ncsti 失敗：上一份的 ncsti-1、ncsti-2 還在", "auto-ncsti-1" in r and "auto-ncsti-2" in r)
        check("已過期的 ncsti-3 不沿用", "auto-ncsti-3" not in r)
        check("成功的 kfqgw 用新資料（有 -7、沒有舊的 -1）", "auto-kfqgw-7" in r and "auto-kfqgw-1" not in r)
        check("人工清單照常", "curated-9" in r)
        check("ERRORS 記 ncsti", len(cg.ERRORS) == 1 and cg.ERRORS[0].startswith("ncsti："), cg.ERRORS)

        cg.AUTO_SOURCES = [("ncsti", ok("ncsti")), ("kfqgw", ok("kfqgw"))]
        with quiet():
            cg.fetch("2026-12-08T00:00:00Z")
        check("全部成功：ERRORS 重置為空", cg.ERRORS == [], cg.ERRORS)

        def bad_curated(at):
            raise RuntimeError("yaml 壞了")

        cg._curated = bad_curated
        with quiet():
            out = cg.fetch("2026-12-08T00:00:00Z")
        check("人工清單失敗：沿用上一份 curated 項目並記 ERRORS",
              "curated-9" in refs(out) and cg.ERRORS and cg.ERRORS[0].startswith("curated："), (refs(out), cg.ERRORS))

        cg.AUTO_SOURCES = [("ncsti", boom), ("kfqgw", boom)]
        try:
            with quiet():
                cg.fetch("2026-12-08T00:00:00Z")
            check("自動來源全死且人工清單讀不到：raise", False)
        except RuntimeError:
            check("自動來源全死且人工清單讀不到：raise", True)
    finally:
        cg.AUTO_SOURCES, cg._curated = saved
        snap.close()


# ---------------------------------------------------------------- 3. bhuntr
def bh_sitemap(ids):
    blocks = "".join(
        f"<url><loc>https://bhuntr.com/tw/competitions/{i}</loc><lastmod>2026-12-05</lastmod>"
        f"<news:news><news:publication_date>2026-12-01</news:publication_date>"
        f"<news:title>AI 競賽 {i}</news:title></news:news></url>" for i in ids)
    return f'<urlset xmlns:news="x">{blocks}</urlset>'


def bh_page(i):
    ld = {"@type": "Event", "name": f"AI 競賽 {i}", "datePublished": "2026-12-01T00:00:00",
          "organizer": {"name": "某某單位"}, "endDate": "2027-03-01T00:00:00",
          "subEvents": [{"name": "報名", "startDate": "2026-12-01T00:00:00", "endDate": "2027-02-01T00:00:00"}]}
    return ('<html><head><script type="application/ld+json">%s</script>'
            '<meta id="description" name="description" content="AI 競賽簡章 %s 報名截止 2027-02-01"></head></html>'
            % (json.dumps(ld), i))


def t_bhuntr():
    print("[3] bhuntr：個別頁失敗沿用上一份")
    snap = Snap()
    saved = (bhuntr.http_get, bhuntr.SLEEP)
    ids = ["c1", "c2", "c3", "c4"]
    broken = set()

    def fake_get(url, headers=None):
        if "sitemap" in url:
            if "2026" in url:
                return bh_sitemap(ids)
            raise RuntimeError("明年的檔案不存在")
        i = url.rsplit("/", 1)[-1]
        if i in broken:
            raise RuntimeError("GET 逾時")
        return bh_page(i)

    bhuntr.http_get, bhuntr.SLEEP = fake_get, 0
    try:
        with quiet():
            full = bhuntr.fetch("2026-12-07T00:00:00Z")
        check("基準：4 頁都成功，ERRORS 空", refs(full) == [i for i in ids] and bhuntr.ERRORS == [],
              (refs(full), bhuntr.ERRORS))
        snap.write("bhuntr", full)
        broken.add("c2")
        with quiet():
            out = bhuntr.fetch("2026-12-08T00:00:00Z")
        check("c2 頁失敗：上一份的 c2 仍在輸出", refs(out) == refs(full), refs(out))
        check("ERRORS 記 1/4 頁失敗", len(bhuntr.ERRORS) == 1 and "1/4" in bhuntr.ERRORS[0] and "c2" in bhuntr.ERRORS[0],
              bhuntr.ERRORS)
        broken.update({"c1", "c3"})            # 3/4 失敗 > 一半
        try:
            with quiet():
                bhuntr.fetch("2026-12-08T00:00:00Z")
            check("失敗頁超過一半：raise", False)
        except RuntimeError as e:
            check("失敗頁超過一半：raise", "3/4" in str(e), e)
        broken.clear()
        with quiet():
            bhuntr.fetch("2026-12-08T00:00:00Z")
        check("下次成功：ERRORS 重置", bhuntr.ERRORS == [], bhuntr.ERRORS)
    finally:
        bhuntr.http_get, bhuntr.SLEEP = saved
        snap.close()


# ---------------------------------------------------------------- 4. 請求額度
def ks_list(rows):
    li = "".join(
        f'<li class="notice"><a href="javascript:go_view({sn})">x</a><p class="tit">{title}</p>'
        f'<span>마감일자 {dl}</span><span>시작일자 2026-12-01</span></li>' for sn, title, dl in rows)
    return f'<html><form name="schStr"></form><div>bizpbanc-ongoing</div><input name="schStr"><ul>{li}</ul></html>'


def ks_detail(sn):
    return ("<html><dl><dt>지원분야</dt><dd>사업화</dd><dt>접수기간</dt><dd>2026-12-01 ~ 2027-01-31</dd>"
            f"<dt>주관기관명</dt><dd>기관</dd><dt>연락처</dt><dd>02</dd></dl><p>AI 지원 상세 {sn}</p></html>")


def t_kstartup():
    print("[4a] kstartup：請求額度用完不 raise")
    snap = Snap()
    saved = (kstartup.http_get, kstartup.MAX_REQUESTS, kstartup.KEYWORDS, kstartup.OFFLINE)
    rows = {kw: [(f"{k}{n:02d}", f"AI 사업 {k}{n:02d}", f"2027-01-{n + 1:02d}") for n in range(10)]
            for k, kw in enumerate(["AI", "LLM"])}   # 20 筆候選（sn 0000…）
    calls = []

    def fake_get(url, headers=None):
        calls.append(url)
        if "schM=view" in url:
            return ks_detail(url.rsplit("=", 1)[-1])
        kw = "AI" if "schStr=AI" in url else "LLM"
        return ks_list(rows[kw])

    kstartup.http_get, kstartup.MAX_REQUESTS, kstartup.KEYWORDS, kstartup.OFFLINE = fake_get, 8, ["AI", "LLM"], True
    try:
        # 先用大額度建完整快照，再縮小額度重跑
        kstartup.MAX_REQUESTS = 99
        calls.clear()
        with quiet():
            full = kstartup.fetch("2026-12-07T00:00:00Z")
        check("基準：額度足夠時 20 筆都讀詳情、沒有 ERRORS", len(full) == 20 and kstartup.ERRORS == [], (len(full), kstartup.ERRORS))
        for it in full:
            it["description"] = "PREV " + it["description"]
        snap.write("kstartup", full[:15])          # 上一份只有前 15 筆；後 5 筆沒有
        kstartup.MAX_REQUESTS = 8                  # 2 次列表 + 6 次詳情
        calls.clear()
        with quiet():
            out = kstartup.fetch("2026-12-08T00:00:00Z")
        detail_calls = [u for u in calls if "schM=view" in u]
        check("不 raise、總請求數 <= 上限", len(calls) <= 8, len(calls))
        check("詳情頁只讀到 6 筆", len(detail_calls) == 6, len(detail_calls))
        check("候選全數保留（20 筆）", len(out) == 20, len(out))
        prev_used = sum(1 for i in out if (i["description"] or "").startswith("PREV "))
        list_only = [i for i in out if i["extra"].get("list_only")]
        check("沒讀詳情的 14 筆：9 筆沿用上一份、5 筆只用列表資訊", prev_used == 9 and len(list_only) == 5, (prev_used, len(list_only)))
        check("ERRORS 記一筆", len(kstartup.ERRORS) == 1 and "14" in kstartup.ERRORS[0], kstartup.ERRORS)
    finally:
        kstartup.http_get, kstartup.MAX_REQUESTS, kstartup.KEYWORDS, kstartup.OFFLINE = saved
        snap.close()


def t_zindi():
    print("[4b] zindi：請求額度用完不 raise")
    snap = Snap()
    saved = (zindi.get_json, zindi.MAX_REQUESTS, zindi.OFFLINE)
    comps = [{"id": f"c{n:02d}", "title": f"Challenge {n}", "open": True, "kind": "competition", "reward_type": "prize",
              "reward": "$1 000 USD", "entries_close_at": f"2027-01-{n + 1:02d}T00:00:00.000Z",
              "end_time": f"2027-01-{n + 1:02d}T00:00:00.000Z", "start_time": "2026-12-01T00:00:00.000Z"} for n in range(12)]
    calls = []

    def fake(url, headers=None):
        calls.append(url)
        if url.startswith(zindi.LIST_URL):
            return {"data": comps, "meta": {"open_count": len(comps)}}
        return {"data": {"subtitle": "detail " + url.rsplit("/", 1)[-1], "pages": [], "industry": ["ai"], "rules": {}}}

    zindi.get_json, zindi.MAX_REQUESTS, zindi.OFFLINE = fake, 99, True
    try:
        with quiet():
            full = zindi.fetch("2026-12-07T00:00:00Z")
        check("基準：12 場都讀詳細頁、沒有 ERRORS", len(full) == 12 and zindi.ERRORS == [], (len(full), zindi.ERRORS))
        for it in full:
            it["description"] = "PREV " + (it["description"] or "")
        snap.write("zindi", full[:8])
        zindi.MAX_REQUESTS = 5                     # 1 次列表 + 4 次詳細
        calls.clear()
        with quiet():
            out = zindi.fetch("2026-12-08T00:00:00Z")
        check("不 raise、總請求數 <= 上限", len(calls) <= 5, len(calls))
        check("12 場全數保留", len(out) == 12, len(out))
        prev_used = sum(1 for i in out if (i["description"] or "").startswith("PREV "))
        list_only = [i for i in out if i["extra"].get("list_only")]
        check("沒讀詳細頁的 8 場：4 場沿用上一份、4 場只用列表資訊", prev_used == 4 and len(list_only) == 4, (prev_used, len(list_only)))
        check("ERRORS 記一筆", len(zindi.ERRORS) == 1 and "8" in zindi.ERRORS[0], zindi.ERRORS)
    finally:
        zindi.get_json, zindi.MAX_REQUESTS, zindi.OFFLINE = saved
        snap.close()


def nedo_list(n):
    trs = "".join(
        f'<tr><td>2026年12月1日</td><td>AI</td><td><a href="/koubo/ID{k:02d}_x.html">公募 {k}</a></td><td>公募</td>'
        f'<td>2027年1月{k + 1}日</td><td>委託</td></tr>' for k in range(n))
    return f'<html><table id="koubo_result_table"><tbody>{trs}</tbody></table></html>'


def nedo_detail():
    return "<html><h1>t</h1><p>公募期間</p><p>2026年12月1日～2027年1月31日</p></html>"


def t_nedo():
    print("[4c] nedo：請求額度用完不 raise")
    snap = Snap()
    saved = (nedo.http_get, nedo.MAX_REQUESTS, nedo.LIST_PLAN, nedo.OFFLINE)
    calls = []

    def fake(url, headers=None):
        calls.append(url)
        return nedo_detail() if "/koubo/" in url and "event.php" not in url else nedo_list(9)

    nedo.http_get, nedo.MAX_REQUESTS, nedo.OFFLINE = fake, 99, True
    nedo.LIST_PLAN = [(nedo.STATE_OPEN, nedo.CAT_AI, 1)]
    try:
        with quiet():
            full = nedo.fetch("2026-12-07T00:00:00Z")
        check("基準：9 筆都讀個別頁、沒有 ERRORS", len(full) == 9 and nedo.ERRORS == [], (len(full), nedo.ERRORS))
        for it in full:
            it["description"] = "PREV " + (it["description"] or "")
        snap.write("nedo", full[:5])
        nedo.MAX_REQUESTS = 4                      # 1 次列表 + 3 次個別頁
        calls.clear()
        with quiet():
            out = nedo.fetch("2026-12-08T00:00:00Z")
        check("不 raise、總請求數 <= 上限", len(calls) <= 4, len(calls))
        check("9 筆全數保留", len(out) == 9, len(out))
        prev_used = sum(1 for i in out if (i["description"] or "").startswith("PREV "))
        list_only = [i for i in out if i["extra"].get("list_only")]
        check("沒讀個別頁的 6 筆：2 筆沿用上一份、4 筆只用列表資訊", prev_used == 2 and len(list_only) == 4, (prev_used, len(list_only)))
        check("ERRORS 記一筆", len(nedo.ERRORS) == 1 and "6" in nedo.ERRORS[0], nedo.ERRORS)
    finally:
        nedo.http_get, nedo.MAX_REQUESTS, nedo.LIST_PLAN, nedo.OFFLINE = saved
        snap.close()


def main():
    for t in (t_ai_rx, t_cn_grants, t_bhuntr, t_kstartup, t_zindi, t_nedo):
        t()
    print("\n%s" % ("全部通過" if not FAILS else "失敗 %d 項：%s" % (len(FAILS), FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
