#!/usr/bin/env python3
"""fetch 層的離線單元檢查（全程 monkeypatch，不連網、不碰 data/，快照用暫存資料夾）。

用法：python3 scripts/check_fetch.py
  1. common.AI_RX：英文縮寫區分大小寫且不接英文字母；generative 要詞界（regenerative 不算）
  2. cn_grants：單一子來源失敗 → 沿用上一份屬於它的項目、ERRORS 記錄、其他來源不受影響；已過期的不沿用；全死才 raise
  3. bhuntr：個別競賽頁失敗 → 沿用上一份同 ref 的項目、ERRORS 記錄；失敗頁超過一半 → raise
  4. kstartup／zindi／nedo：請求額度用完不 raise，剩下的不讀詳情（沿用上一份或只用列表資訊）並記 ERRORS
  5. fetch.py 牆鐘上限：某來源睡 5 秒、預算 1 秒 → 該來源 failed（逾時）並沿用上一份、其他來源正常、整體不卡；
     整體上限用完 → 還沒跑的來源當失敗沿用上一份；http_get／post_json／post_form 預設 timeout 30 秒、modelscope 仍 180 秒
  5b. http_get／post_json／post_form／eu_ft 寫 .cache 原子寫入（暫存檔＋os.replace）
  6. apply_usage：own-summary 公開的 description／eligibility 清空（curated 例外）、extra 只留白名單鍵或短值、
     原文進私有檔、student_only／ai_specific 旗標保留、重讀快照冪等；link-only 照舊
  7. scrub_contact：電話、email、聯絡人字句清掉（含 moda_adi 那筆：電話(02) 2701-9808 #113(趙小姐)）；不誤傷金額（+10 000 000 CNY）
     與一般說明（詳情請洽詢官網。）；scrub_items 也清 sources[].value／value 裡的 email
  6b. strip_extra 與 validate 斷言 4c 共用判斷：list／dict 裡超過 80 字的字串也濾掉
  8. 滑動視窗（yourator、taiwanjobs）：掉出視窗後未滿 14 天的職缺沿用（14 天從 extra.dropped_on＝第一次沒抓到的日期起算，
     不是 first_fetched／published）、dropped_on 穩定（同日重跑位元相同）、回到視窗就拿掉、輸出總數 <= 120
  9. 來源已被移除（不在 SOURCES）的項目：整筆清掉、不算消失、歷史 gone 清單也不含
 10. 審查修正：sourcey 幣別小數位、bhuntr 地區判斷、限學生標記（標題與中文資格）、CompeteHub 非比賽篩選與同場去重、
     merge 同來源同方案去重（分層方案與不確定的不併）、精選的同來源同類型上限與今天截止排除、整批匯入門檻 >=
"""
import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ["AIINTEL_TODAY"] = "2026-12-08"
os.environ.pop("AIINTEL_OFFLINE", None)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fetch import common  # noqa: E402
from fetch.sources import bhuntr, competehub, cn_grants as cg, kstartup, nedo, taiwanjobs, yourator, zindi  # noqa: E402
import importlib.util  # noqa: E402
import inspect  # noqa: E402
import shutil  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402

import merge  # noqa: E402

_spec = importlib.util.spec_from_file_location("_fetch_entry", ROOT / "fetch.py")   # fetch.py 與 fetch/ 同名，用路徑載入
F = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(F)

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


# ---------------------------------------------------------------- 5. 牆鐘上限
def fake_item(src, n, **kw):
    return common.make_item(source=src, ref=str(n), category="credit", title=f"{src} offer {n}", provider=f"{src} corp",
                            url=f"https://{src}.example.invalid/offer/{n}", fetched_at="2026-12-08T00:00:00Z",
                            region=["global"], **kw)


def install_fake(name, fn, errors=()):
    mod = types.ModuleType(f"fetch.sources.{name}")
    mod.fetch = fn
    mod.ERRORS = list(errors)
    sys.modules[f"fetch.sources.{name}"] = mod
    return mod


class MainEnv:
    """把 fetch.py 的 DATA／SOURCES 指到暫存資料夾與假來源，呼叫 F.main()；回傳（status 清單, data）。"""

    def __init__(self, sources):
        self.tmp = Path(tempfile.mkdtemp(prefix="chkmain-"))
        self.saved = (F.DATA, F.SOURCES, F.SOURCE_BUDGET_SEC, F.SOURCE_BUDGETS, F.FETCH_BUDGET_SEC, sys.argv)
        F.DATA, F.SOURCES = self.tmp, list(sources)
        self.saved_priv, common.PRIVATE_TEXT = common.PRIVATE_TEXT, self.tmp / "private_text.json"   # 不碰真的 .cache
        F.ALLOW_EMPTY.update(sources)
        sys.argv = ["fetch.py"]

    def run(self):
        t0 = time.time()
        with quiet():
            try:
                F.main()
                self.exit = 0
            except SystemExit as e:
                self.exit = e.code
        self.secs = time.time() - t0
        self.run_json = json.loads((self.tmp / "run.json").read_text())
        self.data = json.loads((self.tmp / "data.json").read_text())
        self.st = {x["name"]: x for x in self.run_json["sources"]}
        return self

    def close(self):
        F.DATA, F.SOURCES, F.SOURCE_BUDGET_SEC, F.SOURCE_BUDGETS, F.FETCH_BUDGET_SEC, sys.argv = self.saved
        common.PRIVATE_TEXT = self.saved_priv
        for n in list(sys.modules):
            if n.startswith("fetch.sources.fake") or n.startswith("fetch.sources.gone"):
                del sys.modules[n]
        shutil.rmtree(self.tmp, ignore_errors=True)


def t_budget():
    print("[5] fetch.py 牆鐘上限")
    sleep_for = [0]
    env = MainEnv(["fakea", "fakeb", "fakec"])
    try:
        install_fake("fakea", lambda at: [fake_item("fakea", 1)])
        install_fake("fakeb", lambda at: (time.sleep(sleep_for[0]), [fake_item("fakeb", 1), fake_item("fakeb", 2)])[1])
        install_fake("fakec", lambda at: [fake_item("fakec", 1)])
        F.SOURCE_BUDGET_SEC, F.SOURCE_BUDGETS, F.FETCH_BUDGET_SEC = 1, {}, 60
        env.run()
        check("基準：3 個來源都 ok、共 4 筆", all(x["status"] == "ok" for x in env.st.values()) and env.data["meta"]["total"] == 4,
              env.run_json["sources"])
        sleep_for[0] = 5
        env.run()
        b = env.st["fakeb"]
        check("fakeb 睡 5 秒、預算 1 秒 → failed、error 寫「逾時 1 秒」", b["status"] == "failed" and "逾時 1 秒" in b["error"], b)
        check("fakeb 沿用上一份（used_snapshot=2）、4 筆都還在、新增／消失 0",
              b.get("used_snapshot") == 2 and env.data["meta"]["total"] == 4 and env.data["meta"]["gone_today"] == 0
              and env.data["meta"]["added_today"] == 0, (b, env.data["meta"]["total"], env.data["meta"]["gone_today"]))
        check("其他來源正常（fakea、fakec ok）", env.st["fakea"]["status"] == "ok" and env.st["fakec"]["status"] == "ok")
        check("整體不卡：只多等約 1 秒（< 3.5 秒，不是 5 秒）", env.secs < 3.5, round(env.secs, 1))
        check("status.json 是 warn（來源失敗沿用上一份）、不是 fail",
              json.loads((env.tmp / "status.json").read_text())["level"] == "warn")
        # SOURCE_BUDGETS 個別放寬：fakeb 預算 8 秒、睡 2 秒 → 成功
        sleep_for[0] = 2
        F.SOURCE_BUDGETS = {"fakeb": 8}
        env.run()
        check("SOURCE_BUDGETS 個別放寬：fakeb 預算 8 秒、睡 2 秒 → ok", env.st["fakeb"]["status"] == "ok", env.st["fakeb"])
        # 整體上限：1 秒；fakea 很快、fakeb 要睡 5 秒被限縮到剩餘時間、fakec 沒機會跑
        F.SOURCE_BUDGETS, F.SOURCE_BUDGET_SEC, F.FETCH_BUDGET_SEC = {}, 30, 1
        sleep_for[0] = 5
        env.run()
        b, c = env.st["fakeb"], env.st["fakec"]
        check("整體上限用完：fakeb 被限縮到剩餘時間而逾時（沿用上一份）", b["status"] == "failed" and "逾時" in b["error"]
              and b.get("used_snapshot") == 2, b)
        check("整體上限用完：fakec 直接當失敗（整體逾時）並沿用上一份", c["status"] == "failed" and "整體逾時" in c["error"]
              and c.get("used_snapshot") == 1, c)
        check("整體上限用完：共 4 筆沒少、消失 0、整體 < 3.5 秒",
              env.data["meta"]["total"] == 4 and env.data["meta"]["gone_today"] == 0 and env.secs < 3.5,
              (env.data["meta"]["total"], round(env.secs, 1)))
    finally:
        env.close()
    # 預設值與環境變數
    out = subprocess.run([sys.executable, "-c", "import importlib.util as u;s=u.spec_from_file_location('f','fetch.py');"
                          "m=u.module_from_spec(s);s.loader.exec_module(m);print(m.SOURCE_BUDGET_SEC,m.FETCH_BUDGET_SEC,m.SOURCE_BUDGETS)"],
                         capture_output=True, text=True, cwd=str(ROOT), env={k: v for k, v in os.environ.items()
                                                                              if k not in ("SOURCE_BUDGET_SEC", "FETCH_BUDGET_SEC")})
    check("預設 150／600 秒、modelscope 與 bhuntr 放寬到 240", out.stdout.startswith("150.0 600.0") and "'modelscope': 240" in out.stdout
          and "'bhuntr': 240" in out.stdout, out.stdout + out.stderr)
    out = subprocess.run([sys.executable, "-c", "import importlib.util as u;s=u.spec_from_file_location('f','fetch.py');"
                          "m=u.module_from_spec(s);s.loader.exec_module(m);print(m.SOURCE_BUDGET_SEC,m.FETCH_BUDGET_SEC)"],
                         capture_output=True, text=True, cwd=str(ROOT), env=dict(os.environ, SOURCE_BUDGET_SEC="7", FETCH_BUDGET_SEC="99"))
    check("環境變數可覆寫兩個上限", out.stdout.split() == ["7.0", "99.0"], out.stdout + out.stderr)
    for fn in (common.http_get, common.post_json, common.post_form):
        sig = inspect.signature(fn).parameters
        check(f"{fn.__name__} 預設 timeout 30、retries 2", sig["timeout"].default == 30 and sig["retries"].default == 2,
              (sig["timeout"].default, sig["retries"].default))
    from fetch.sources import modelscope
    check("modelscope 明確帶 timeout=180（不受預設影響）", "timeout=180" in inspect.getsource(modelscope))


# ---------------------------------------------------------------- 5b. .cache 原子寫入
def t_cache():
    print("[5b] .cache 原子寫入：先寫暫存檔再 os.replace，寫到一半失敗不會留下半截快取")
    old_cache, old_urlopen = common.CACHE, common.urllib.request.urlopen
    tmp = Path(tempfile.mkdtemp(prefix="chkcache-"))
    common.CACHE = tmp

    class Resp:
        headers = {}

        def __init__(self, raw):
            self.raw = raw

        def read(self):
            return self.raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    try:
        common.urllib.request.urlopen = lambda req, timeout=None: Resp(b'{"ok": 1}')
        common.http_get("https://example.invalid/a", retries=0)
        common.post_json("https://example.invalid/b", {"q": 1}, retries=0)
        common.post_form("https://example.invalid/c", {"q": 1}, retries=0)
        names = sorted(p.name for p in tmp.iterdir())
        check("http_get／post_json／post_form 都寫入快取、沒留 .tmp", len(names) == 3 and not any(n.endswith(".tmp") for n in names), names)
        check("快取內容完整", all((tmp / n).read_bytes() == b'{"ok": 1}' for n in names))
        key = tmp / names[0]
        key.write_bytes(b"OLD")
        real_replace = common.os.replace

        def boom(src, dst):
            raise OSError("模擬寫到一半失敗")
        common.os.replace = boom
        try:
            try:
                common.cache_write(key, b"NEW-HALF")
            except OSError:
                pass
        finally:
            common.os.replace = real_replace
        check("os.replace 之前失敗：舊快取原封不動、暫存檔清掉", key.read_bytes() == b"OLD"
              and not any(p.name.endswith(".tmp") for p in tmp.iterdir()), sorted(p.name for p in tmp.iterdir()))
        seen = []
        orig_replace = common.os.replace
        common.os.replace = lambda src, dst: (seen.append(Path(src).name), orig_replace(src, dst))[1]
        try:
            common.cache_write(key, b"NEW")
        finally:
            common.os.replace = orig_replace
        check("寫入走暫存檔＋os.replace（暫存檔名帶 pid、執行緒 id，不同執行緒不互踩）",
              key.read_bytes() == b"NEW" and len(seen) == 1 and seen[0].endswith(".tmp") and str(os.getpid()) in seen[0], seen)
        from fetch.sources import eu_ft
        check("eu_ft 自備的請求函式也用 cache_write", "cache_write(key, raw)" in inspect.getsource(eu_ft) and "write_bytes" not in inspect.getsource(eu_ft))
    finally:
        common.CACHE, common.urllib.request.urlopen = old_cache, old_urlopen
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 6. apply_usage
def t_usage():
    print("[6] apply_usage：own-summary 不公開原文")
    LONG = "This challenge asks teams to predict crop yield from satellite images and weather data. " * 4
    ELIG = "Open to everyone worldwide. Contact organizer: Jane Doe, jane@example.org, +1 415 555 1234."
    ex = {"kind": "contest", "region_raw": "global", "ai_specific": True, "currency": "USD", "amount": 5000,
          "image": "https://cdn.example.invalid/" + "a" * 90 + ".png", "award_text": "short award text",
          "note": "short note", "ai_note": "Note that AI is out of scope", "prose": "x" * 120, "deadline_local": "2027-01-01",
          "organizers": ["某單位"], "participants": 12}
    it = common.make_item(source="zindi", ref="z1", category="hackathon", title="Zindi Student Challenge", provider="Zindi",
                          url="https://zindi.example.invalid/1", fetched_at="2026-12-08T00:00:00Z", value="$5,000",
                          description=LONG, eligibility="Students only. " + ELIG, claim_deadline="2027-01-01",
                          location="Online", extra=dict(ex))
    priv = {}
    out = F.prepare("zindi", [it], priv)[0]
    check("description／eligibility 清成 None", out["description"] is None and out["eligibility"] is None)
    check("title、provider、value、location、日期保留", out["title"] == "Zindi Student Challenge" and out["provider"] == "Zindi"
          and out["value"] and out["location"] == "Online" and out["claim_deadline"] == "2027-01-01")
    check("student_only 在清掉原文之前算好（eligibility 寫 Students only）", out["student_only"] is True)
    e = out["extra"]
    check("extra：自由文字（award_text、note、ai_note、120 字的 prose）拿掉",
          not ({"award_text", "note", "ai_note", "prose"} & set(e)), sorted(e))
    check("extra：結構化欄位保留（kind、ai_specific、amount、currency、organizers、deadline_local）；participants 是每天會變的，照舊拿掉",
          all(k in e for k in ("kind", "ai_specific", "amount", "currency", "organizers", "deadline_local")) and "participants" not in e, sorted(e))
    check("extra：白名單的長網址（image 90+ 字）保留", e.get("image", "").startswith("https://cdn"), e.get("image"))
    key = it["refs"][0]
    check("原文進私有檔：key＝來源:ref，且已拿掉電話與 email（scrub 在前）",
          key == "zindi:z1" and priv[key]["description"].startswith("This challenge") and "Open to everyone" in priv[key]["eligibility"]
          and "jane@" not in priv[key]["eligibility"] and "555" not in priv[key]["eligibility"], priv)
    # 重讀快照（已清掉原文）：冪等、旗標不丟、不覆蓋私有檔
    snap = json.loads(json.dumps(out))
    priv2 = {}
    again = F.prepare("zindi", [snap], priv2)[0]
    check("重讀快照：旗標 student_only／ai_specific 仍在、內容不變、私有檔沒有新寫入",
          again["student_only"] is True and again["extra"] == out["extra"] and again["description"] is None and priv2 == {})
    # curated 例外
    cur = common.make_item(source="cn_grants", ref="curated-1", category="grant", title="人工清單", provider="x",
                           url="https://example.invalid/c", fetched_at="2026-12-08T00:00:00Z", region=["china"],
                           description="我們自己寫的摘要。" * 40, eligibility="我們自己寫的資格", extra={"kind": "grant", "curated": True})
    priv3 = {}
    c = F.prepare("cn_grants", [cur], priv3)[0]
    check("curated：eligibility 保留、description 保留但截 200 字、不進私有檔",
          c["eligibility"] == "我們自己寫的資格" and 0 < len(c["description"]) <= 200 and priv3 == {}, (len(c["description"] or ""), priv3))
    # link-only 照舊；full 完全不動
    lo = common.make_item(source="nstc", ref="n1", category="grant", title="t", provider="p", url="https://example.invalid/n",
                          fetched_at="2026-12-08T00:00:00Z", description="d" * 50, eligibility="e", extra={"kind": "grant", "note": "n" * 100})
    lo = F.prepare("nstc", [lo], {})[0]
    check("link-only：description／eligibility 清空、extra 長文字拿掉", lo["description"] is None and lo["eligibility"] is None
          and "note" not in lo["extra"])
    fu = common.make_item(source="freetokens", ref="f1", category="credit", title="t", provider="p", url="https://example.invalid/f",
                          fetched_at="2026-12-08T00:00:00Z", description="d" * 300, eligibility="e",
                          extra={"catch": "c" * 200})
    fu = F.prepare("freetokens", [fu], {})[0]
    check("full：description 與 extra 不動", len(fu["description"]) == 300 and len(fu["extra"]["catch"]) == 200)
    # validate 硬斷言
    from scripts import validate as V
    att = [{"source": "zindi", "usage": "own-summary"}, {"source": "cn_grants", "usage": "own-summary"}]
    bad_it = {"id": "a", "sources": [{"name": "zindi"}], "description": "原文", "eligibility": None, "extra": {}}
    bad_ex = {"id": "b", "sources": [{"name": "zindi"}], "description": None, "eligibility": None, "extra": {"note": "x" * 81}}
    cur_ok = {"id": "c", "sources": [{"name": "cn_grants"}], "description": "我們寫的", "eligibility": "我們寫的", "extra": {"curated": True}}
    url_ok = {"id": "d", "sources": [{"name": "zindi"}], "description": None, "eligibility": None, "extra": {"image": "https://x.invalid/" + "a" * 90}}
    multi = {"id": "e", "sources": [{"name": "zindi"}, {"name": "freetokens"}], "description": "full 來源的", "eligibility": None, "extra": {}}
    errs = V.hard_assertions([bad_it, bad_ex, cur_ok, url_ok, multi], att)
    msg = " ".join(errs)
    check("validate：own-summary 單一來源有原文 → 斷言4b 擋下（只擋 a）", "斷言4b" in msg and "['a']" in msg, errs)
    check("validate：extra 有 > 80 字字串 → 斷言4c 擋下（只擋 b；網址、curated、多來源不擋）",
          "斷言4c" in msg and "['b']" in msg, errs)
    check("validate：乾淨資料沒有 4b／4c 錯誤", not V.hard_assertions([cur_ok, url_ok, multi], att))
    w = V.quality_warnings([{"id": "t:1", "category": "grant", "status": "active", "title": "t", "provider": "p", "url": "https://x.invalid/1",
                             "description": "洽詢 02-2701-9808", "sources": [{"name": "zindi"}], "student_only": False, "extra": {}}])
    check("validate：active 項目文字含電話 → 品質警告", any("電話或 email" in x for x in w), w)
    w = V.quality_warnings([{"id": "t:1", "category": "grant", "status": "gone", "title": "t", "provider": "p", "url": "https://x.invalid/1",
                             "description": "a@b.com", "sources": [{"name": "zindi"}], "student_only": False, "extra": {}}])
    check("validate：非 active 不警告", not any("電話或 email" in x for x in w), w)


# ---------------------------------------------------------------- 6b. strip_extra 與 validate 共用判斷
def t_strip():
    print("[6b] strip_extra：list／dict 裡超過 80 字的字串也處理，結果一定過 validate 斷言 4c")
    from scripts import validate as V
    LONG = "這是一段很長的主辦單位介紹文字，" * 10
    url = "https://example.invalid/" + "p" * 100
    ex = {"kind": "contest", "organizers": ["短", LONG], "tags": ["a", {"x": LONG, "y": "ok"}], "nested": {"only": LONG},
          "urls": [url, "短"], "empty_after": [LONG], "num": [1, 2], "plain": "x" * 81, "image": url}
    it = common.make_item(source="zindi", ref="z9", category="hackathon", title="t", provider="p", url="https://zindi.example.invalid/9",
                          fetched_at="2026-12-08T00:00:00Z", extra=dict(ex))
    out = F.prepare("zindi", [it], {})[0]
    e = out["extra"]
    check("organizers 只剩短的那個", e.get("organizers") == ["短"], e.get("organizers"))
    check("list 內的 dict：長字串的鍵被濾掉、短的留著", e.get("tags") == ["a", {"y": "ok"}], e.get("tags"))
    check("dict 值只有長字串 → 整個鍵拿掉；濾完變空的 list 也整個拿掉；整個值是長字串也拿掉",
          "nested" not in e and "empty_after" not in e and "plain" not in e, sorted(e))
    check("網址例外（list 內的長網址、image 的長網址）保留；數字 list 不動",
          e.get("urls") == [url, "短"] and e.get("image") == url and e.get("num") == [1, 2], e)
    att = [{"source": "zindi", "usage": "own-summary"}]
    row = {"id": "z", "sources": [{"name": "zindi"}], "description": None, "eligibility": None, "extra": e}
    check("strip 後通過 validate 硬斷言（含 4c）", not V.hard_assertions([row], att), V.hard_assertions([row], att))
    bad = dict(row, extra=ex)
    check("沒 strip 的同一份 extra 會被 4c 擋下（兩邊判斷一致）", any("斷言4c" in x for x in V.hard_assertions([bad], att)))
    check("long_extra_text 與 strip_extra 判斷一致：strip 後清單為空", V.long_extra_text(e) == [] and V.long_extra_text(ex) != [])
    check("兩邊用同一個函式（fetch.common.has_long_text）", F.has_long_text is common.has_long_text and V.has_long_text is common.has_long_text)
    check("重讀快照冪等", F.strip_extra(e) == e)


# ---------------------------------------------------------------- 7. 聯絡資訊
def t_scrub():
    print("[7] scrub_contact：電話、email、聯絡人字句")
    s = common.scrub_contact
    moda = ("四、聯絡資訊 (一) 資服業者申請相關，請聯繫台北市電腦商業同業公會，電話(02) 2701-9808 #113(趙小姐)、#116(陳小姐) "
            "(二) 大專校院…")
    for label, text in (("moda_adi 原句", moda),
                        ("moda_adi 電話片段單獨出現", "請聯繫台北市電腦商業同業公會，電話(02) 2701-9808 #113(趙小姐)、#116(陳小姐) (二) 大專校院…")):
        r = s(text) or ""
        check(f"{label}：不留電話、分機、姓氏稱謂", not any(x in r for x in ("2701", "9808", "#113", "趙", "陳", "小姐", "電話")), r)
    r = s("申請辦法如下。聯絡人：王先生 0912-345-678，信箱 a.b@c-d.com.tw。其他說明。")
    check("聯絡人句整句拿掉、其餘保留", r == "申請辦法如下。 其他說明。" or (r and "王先生" not in r and "0912" not in r and "其他說明" in r and "申請辦法如下" in r), r)
    for t in ("洽詢專線 02-2345-6789 分機 12", "承辦人 李小姐", "聯絡電話：+886-2-2701-9808", "手機 0912345678", "TEL (03) 123-4567 ext. 88"):
        check("清掉：" + t, not common.has_contact(s(t) or "") and not any(c.isdigit() for c in (s(t) or "")), s(t))
    check("email 與前面的標籤一起拿掉", s("email sealion@aisingapore.org to ask") == "to ask", s("email sealion@aisingapore.org to ask"))
    check("整段都是聯絡資訊 → None", s("聯絡人：王先生 02-2701-9808") is None)
    for t in ("Prize pool $1 000 000 USD, deadline 2026-12-08 12:00", "報名 2027/01/31 截止，獎金 100 萬元", "npm i @deveco/deveco-code@stable",
              "Hack@Brown 2027 @ UVA", "model 5 000 000 tokens per month", "第 116 年度 計畫編號 1160108-0003"):
        check("不誤傷：" + t, s(t) == t and not common.has_contact(t), s(t))
    # 誤傷修正
    for t in ("Prize pool +10 000 000 CNY", "獎金 +10 000 000 元", "Pool: +1 000 000 000 USD", "Credits +10 000 000 tokens",
              "詳情請洽詢官網。", "請洽詢各校承辦單位的公告頁面。", "洽詢方式請見報名頁。", "報名截止後請洽詢主辦單位網站。"):
        check("不誤傷：" + t, s(t) == t and not common.has_contact(t), s(t))
    for t, want in (("詳情請洽詢官網。聯絡人：王先生 0912-345-678", "詳情請洽詢官網。"),
                    ("詳情請洽詢官網。其他 0912-345-678", "詳情請洽詢官網。其他")):
        check("同一段裡：一般說明留、聯絡資訊清 → " + want, s(t) == want, s(t))
    for t in ("洽詢 02-2345-6789", "請洽詢王小姐", "歡迎洽詢 hello@example.org", "洽詢專線：+886-2-2701-9808",
              "洽詢 (02) 2701-9808 #113(趙小姐)"):
        r = s(t)
        check("洽詢後 30 字內有電話／email／稱謂 → 刪：" + t, r is None or not (common.has_contact(r) or any(x in r for x in ("小姐", "洽詢"))), r)
    far = "請洽詢" + "官網說明" * 10 + "。電話 02-2345-6789"
    check("洽詢後超過 30 字才出現電話：洽詢句留著、電話仍清掉", s(far) == "請洽詢" + "官網說明" * 10 + "。", s(far))
    for t in ("+886-2-2701-9808", "+1 415 555 1234", "+44 20 7946 0958", "Tel +86 10 8888 6666"):
        check("國際電話要清：" + t, s(t) is None and common.has_contact(t), s(t))
    for t in ("+12 345", "+123456789012345 total"):
        check("國際格式位數不符不當電話：" + t, s(t) == t, s(t))
    check("scrub_email：只拿掉 email、不動數字與金額",
          common.scrub_email("10 requests/minute per user (increase on request: sealion@aisingapore.org)")
          == "10 requests/minute per user (increase on request)"
          and common.scrub_email("+10 000 000 CNY") == "+10 000 000 CNY" and common.scrub_email("a@b.co") is None
          and common.scrub_email("$5/month") == "$5/month")
    its = [common.make_item(source="free_llm", ref="v1", category="credit", title="SEA-LION", provider="AI Singapore",
                            url="https://example.invalid/sealion", fetched_at="2026-12-08T00:00:00Z",
                            value="10 requests/minute per user (increase on request: sealion@aisingapore.org)"),
           common.make_item(source="free_llm", ref="v2", category="credit", title="T2", provider="P2",
                            url="https://example.invalid/t2", fetched_at="2026-12-08T00:00:00Z", value="mail me: x@y.org")]
    its[0]["value"] = "10 requests/minute per user (increase on request: sealion@aisingapore.org)"   # make_item 會截短 value，這裡直接指定
    its[1]["value"] = its[1]["sources"][0]["value"] = "mail me: x@y.org"
    out = F.scrub_items(its)
    check("scrub_items：item value 與 sources[].value 的 email 清掉",
          "@" not in json.dumps(out, ensure_ascii=False) and out[0]["value"] == "10 requests/minute per user (increase on request)"
          and out[0]["sources"][0]["value"] == out[0]["value"] and out[1]["value"] == "mail me" == out[1]["sources"][0]["value"],
          [(i["value"], i["sources"][0].get("value")) for i in out])
    check("scrub_items：value 沒有 email 的原樣、金額不動", F.scrub_items([{"value": "$1 000 000 USD", "sources": [{"value": "+10 000 000 CNY"}]}])
          == [{"value": "$1 000 000 USD", "sources": [{"value": "+10 000 000 CNY"}]}])
    check("沒有聯絡資訊的文字原樣回傳", s("  兩個  空白 ") == "  兩個  空白 ")
    check("None／空字串原樣", s(None) is None and s("") == "")


# ---------------------------------------------------------------- 8. 滑動視窗
def job(src, n, first, published=None, deadline=None):
    ex = {"kind": "job"}
    if first:
        ex["first_fetched"] = first
    if published:
        ex["published"] = published
    return common.make_item(source=src, ref=str(n), category="grant", title=f"AI 工程師 {n}", provider="某公司",
                            url=f"https://{src}.example.invalid/{n}", fetched_at="2026-12-07T00:00:00Z", region=["taiwan"],
                            claim_deadline=deadline, extra=ex)


def t_carry():
    print("[8] 滑動視窗：掉出前 N 名但未滿 14 天的職缺沿用")
    snap = Snap()
    saved = (yourator.get_json, yourator._pause)
    state = {"ids": []}

    def fake_get(url, headers=None):
        page = int(url.split("page=")[1].split("&")[0])
        chunk = state["ids"][(page - 1) * 20: page * 20]
        jobs = [{"id": i, "name": f"AI 工程師 {i}", "path": f"/companies/x/jobs/{i}", "salary": None,
                 "company": {"brand": "某公司"}, "location": "台北市", "lastActiveAt": "x"} for i in chunk]
        return {"payload": {"jobs": jobs, "hasMore": page * 20 < len(state["ids"]) and page < yourator.MAX_PAGES}}

    yourator.get_json, yourator._pause = fake_get, lambda: None
    try:
        snap.write("yourator", [job("yourator", 1, "2026-12-01"), job("yourator", 2, "2026-11-20"),
                                job("yourator", 3, "2026-12-05"), job("yourator", 9, None)])
        state["ids"] = [1, 4]                          # 1 還在、4 是新的；2、3、9 掉出視窗
        out = yourator.fetch("2026-12-08T00:00:00Z")
        r = {common.item_ref(i): i for i in out}
        check("掉出視窗的 2、3、9 都沿用（天數從掉出那天起算，first_fetched 多舊都不影響）", set(r) == {"1", "4", "3", "9", "2"}, sorted(r))
        check("first_fetched：舊項目沿用舊值、新項目＝今天、快照沒有這欄位的補今天",
              r["1"]["extra"]["first_fetched"] == "2026-12-01" and r["4"]["extra"]["first_fetched"] == DAY
              and r["9"]["extra"]["first_fetched"] == DAY, {k: v["extra"].get("first_fetched") for k, v in r.items()})
        check("dropped_on：沒抓到的 2、3、9 ＝今天；抓到的 1、4 沒有",
              all(r[k]["extra"].get("dropped_on") == DAY for k in "239") and not any("dropped_on" in r[k]["extra"] for k in "14"),
              {k: v["extra"].get("dropped_on") for k, v in r.items()})
        # 冪等：寫成快照後再跑一次，輸出完全相同（first_fetched、dropped_on 不會每天變）
        snap.write("yourator", out)
        out2 = yourator.fetch("2026-12-08T00:00:00Z")
        check("同樣輸入再跑一次：輸出完全相同（穩定、不產生假差異）",
              json.dumps(out2, sort_keys=True) == json.dumps(out, sort_keys=True))
        # 上限 120：新抓 60 筆＋快照 100 筆（first_fetched 12-01…12-08 輪流）→ 只留 120，丟最舊的
        prev = [job("yourator", 1000 + n, f"2026-12-0{1 + n % 8}") for n in range(100)]
        snap.write("yourator", prev)
        state["ids"] = list(range(1, 61))
        out4 = yourator.fetch("2026-12-08T00:00:00Z")
        carried = [i for i in out4 if int(common.item_ref(i)) >= 1000]
        check("輸出總數 <= 120（60 新＋60 沿用）", len(out4) == 120 and len(carried) == 60, (len(out4), len(carried)))
        oldest_kept = min(i["extra"]["first_fetched"] for i in carried)
        dropped = [p for p in prev if common.item_ref(p) not in {common.item_ref(i) for i in carried}]
        check("超過上限時丟最舊的（被丟的都不比留下的新）",
              all(p["extra"]["first_fetched"] <= oldest_kept for p in dropped) and len(dropped) == 40, (oldest_kept, len(dropped)))
        # 已過截止日的快照項目不沿用
        snap.write("yourator", [job("yourator", 7, "2026-12-07", deadline="2026-12-01")])
        state["ids"] = [4]
        out5 = yourator.fetch("2026-12-08T00:00:00Z")
        check("已過截止日的不沿用", {common.item_ref(i) for i in out5} == {"4"})
        # taiwanjobs：從 dropped_on 起算，extra.published 不影響
        fresh_ = [job("taiwanjobs", 1, None)]
        snap.write("taiwanjobs", [job("taiwanjobs", 2, "2026-11-01", published="2026-11-10"),     # 沒 dropped_on → 今天起算：沿用
                                  job("taiwanjobs", 3, "2026-11-01"),
                                  job("taiwanjobs", 4, None, published="2026-11-10")])
        snap_items = json.loads((snap.tmp / "taiwanjobs.json").read_text())
        snap_items[1]["extra"]["dropped_on"] = "2026-11-20"                                        # 18 天前掉出：過期
        snap_items[2]["extra"]["dropped_on"] = "2026-12-03"                                        # 5 天前掉出：沿用
        snap.write("taiwanjobs", snap_items)
        out6 = common.carry_window("taiwanjobs", fresh_)
        check("carry_window：從 dropped_on 起算（18 天前的 3 丟、5 天前的 4 與沒記錄的 2 沿用，published 不影響）",
              {common.item_ref(i) for i in out6} == {"1", "2", "4"}, sorted(common.item_ref(i) for i in out6))
        check("兩個轉接器都有呼叫 carry_window", "carry_window(NAME" in inspect.getsource(yourator)
              and "carry_window(NAME" in inspect.getsource(taiwanjobs))
    finally:
        yourator.get_json, yourator._pause = saved
        snap.close()


def t_carry_dropped_on():
    print("[8b] dropped_on：14 天從第一次掉出視窗的那天起算（職缺在前 60 名待超過 14 天後掉出，不能當天就消失）")
    snap = Snap()
    old_today = os.environ.get("AIINTEL_TODAY")

    def at(day):
        os.environ["AIINTEL_TODAY"] = day

    def dump(x):
        return json.dumps(x, sort_keys=True, ensure_ascii=False)
    try:
        # 快照 a、b 的 first_fetched 都是 12-08（已經待了 17 天）
        snap.write("taiwanjobs", [job("taiwanjobs", "a", "2026-12-08"), job("taiwanjobs", "b", "2026-12-08")])
        at("2026-12-25")
        o1 = common.carry_window("taiwanjobs", [job("taiwanjobs", "b", None)])
        r1 = {common.item_ref(i): i for i in o1}
        check("12-25 只抓到 b：a 仍被沿用（不是當天就標消失），dropped_on＝12-25；b 沒有 dropped_on",
              set(r1) == {"a", "b"} and r1["a"]["extra"].get("dropped_on") == "2026-12-25" and "dropped_on" not in r1["b"]["extra"],
              {k: v["extra"] for k, v in r1.items()})
        check("a 的 first_fetched 沒被動（12-08）", r1["a"]["extra"]["first_fetched"] == "2026-12-08")
        snap.write("taiwanjobs", o1)
        o2 = common.carry_window("taiwanjobs", [job("taiwanjobs", "b", None)])
        check("同一天再跑一次：輸出位元相同（dropped_on 是穩定值）", dump(o2) == dump(o1))
        # 往後每天：dropped_on 保持 12-25，到第 14 天（01-08）還在、第 15 天（01-09）不沿用
        at("2027-01-08")
        o3 = common.carry_window("taiwanjobs", [job("taiwanjobs", "b", None)])
        r3 = {common.item_ref(i): i for i in o3}
        check("第 14 天（2027-01-08）：a 還沿用、dropped_on 仍是 12-25（沿用時保持原值）",
              "a" in r3 and r3["a"]["extra"]["dropped_on"] == "2026-12-25", {k: v["extra"] for k, v in r3.items()})
        at("2027-01-09")
        o4 = common.carry_window("taiwanjobs", [job("taiwanjobs", "b", None)])
        check("第 15 天（2027-01-09）：a 不再沿用", {common.item_ref(i) for i in o4} == {"b"}, sorted(common.item_ref(i) for i in o4))
        # a 回到視窗：dropped_on 拿掉；之後再掉出視窗重新從那天起算
        at("2026-12-30")
        o5 = common.carry_window("taiwanjobs", [job("taiwanjobs", "a", None, ), job("taiwanjobs", "b", None)])
        r5 = {common.item_ref(i): i for i in o5}
        # 模擬抓回來的 a 帶著舊的 dropped_on（轉接器不會帶，但 carry_window 要保證不留）
        check("a 回到視窗：dropped_on 消失、first_fetched 沿用舊值",
              not any("dropped_on" in r5[k]["extra"] for k in r5) and r5["a"]["extra"]["first_fetched"] == "2026-12-08",
              {k: v["extra"] for k, v in r5.items()})
        stale = job("taiwanjobs", "a", None)
        stale["extra"]["dropped_on"] = "2026-12-01"
        o5b = common.carry_window("taiwanjobs", [stale])
        check("抓到的項目就算自帶 dropped_on 也會被拿掉", "dropped_on" not in o5b[0]["extra"], o5b[0]["extra"])
        snap.write("taiwanjobs", o5)
        at("2027-01-20")
        o6 = common.carry_window("taiwanjobs", [job("taiwanjobs", "b", None)])
        r6 = {common.item_ref(i): i for i in o6}
        check("回到視窗後再次掉出：從新的那天重新起算（a 沿用、dropped_on＝2027-01-20）",
              "a" in r6 and r6["a"]["extra"].get("dropped_on") == "2027-01-20", {k: v["extra"] for k, v in r6.items()})
        # dropped_on 在 fetch.py 的 extra 白名單裡（own-summary／link-only 不會把它洗掉）
        check("dropped_on 在 fetch.EXTRA_KEEP；yourator（link-only）prepare 後還留著",
              "dropped_on" in F.EXTRA_KEEP and F.prepare("yourator", [json.loads(json.dumps(r1["a"]))])[0]["extra"].get("dropped_on") == "2026-12-25")
    finally:
        if old_today is None:
            os.environ.pop("AIINTEL_TODAY", None)
        else:
            os.environ["AIINTEL_TODAY"] = old_today
        snap.close()


# ---------------------------------------------------------------- 9. 已移除來源
def t_removed():
    print("[9] 來源已被移除（不在 SOURCES）的項目：整筆清掉、不算消失")
    prev = [{"id": "a", "sources": [{"name": "kept"}], "refs": ["kept:1"]},
            {"id": "b", "sources": [{"name": "old"}], "refs": ["old:1"]},
            {"id": "c", "sources": [{"name": "kept"}, {"name": "old"}], "refs": ["kept:2", "old:2"], "description": "x"},
            {"id": "d", "refs": []}]
    kept, dropped = merge.drop_removed_sources(prev, ["kept"])
    ids = [p["id"] for p in kept]
    check("所有來源都已移除 → 整筆丟（b）；部分移除 → 保留（c）；沒有 sources 的原樣（d）",
          ids == ["a", "c", "d"] and dropped == {"b"}, (ids, dropped))
    c = next(p for p in kept if p["id"] == "c")
    check("部分移除：sources、refs 只留還在的來源", [s["name"] for s in c["sources"]] == ["kept"] and c["refs"] == ["kept:2"], c)
    check("不改動傳入的資料", len(prev[2]["sources"]) == 2)
    kept, _ = merge.drop_removed_sources([{"id": "e", "sources": [{"name": "kept"}], "refs": ["kept:1", "old:9"]}], ["kept"])
    check("sources 都還在、但 refs 殘留已移除來源的 → 也清掉 refs", kept[0]["refs"] == ["kept:1"], kept)

    env = MainEnv(["fakea", "goneb"])
    try:
        shared = lambda src: common.make_item(source=src, ref="s", category="credit", title="Shared offer", provider="Shared Corp",  # noqa: E731
                                              url="https://shared.example.invalid/offer", fetched_at="2026-12-08T00:00:00Z",
                                              region=["global"])
        goneb = {"rows": [fake_item("goneb", 1), fake_item("goneb", 2), shared("goneb")]}
        install_fake("fakea", lambda at: [fake_item("fakea", 1), shared("fakea")])
        install_fake("goneb", lambda at: list(goneb["rows"]))
        F.SOURCE_BUDGET_SEC, F.FETCH_BUDGET_SEC = 60, 600
        env.run()                                      # 第 1 次：兩個來源都在
        both = [i for i in env.data["items"] if len(i["sources"]) == 2]
        check("基準：共 4 筆，其中 1 筆是兩個來源合併", env.data["meta"]["total"] == 4 and len(both) == 1, env.data["meta"]["total"])
        goneb["rows"] = []                             # 第 2 次：goneb 還在 SOURCES 但沒資料 → 它獨有的 2 筆標「消失」
        env.run()
        check("goneb 還在清單時：它獨有的 2 筆算今日消失", env.data["meta"]["gone_today"] == 2, env.data["meta"]["gone_today"])
        hist = json.loads((env.tmp / "history" / f"{DAY}.json").read_text())
        check("歷史 gone 清單有那 2 筆", len(hist["gone"]) == 2, hist["gone"])
        F.SOURCES = ["fakea"]                          # 第 3 次：goneb 從 SOURCES 移除
        env.run()
        names = {s["name"] for i in env.data["items"] for s in i["sources"]}
        check("移除後：goneb 獨有的 2 筆整筆清掉（共 2 筆）、不再有 goneb 來源", env.data["meta"]["total"] == 2 and "goneb" not in names,
              (env.data["meta"]["total"], names))
        check("移除後：今日消失 0、歷史 gone 清單清空", env.data["meta"]["gone_today"] == 0
              and json.loads((env.tmp / "history" / f"{DAY}.json").read_text())["gone"] == [], env.data["meta"]["gone_today"])
        check("移除後：合併過的項目留著、refs 不含 goneb", any(len(i["sources"]) == 1 and i["title"] == "Shared offer" for i in env.data["items"])
              and not any(r.startswith("goneb:") for i in env.data["items"] for r in i["refs"]))
    finally:
        env.close()


# ---------------------------------------------------------------- 10. 審查修正（sourcey 幣別、bhuntr 地區、限學生、CompeteHub、同網址去重）
def t_review_fixes():
    print("[10] sourcey 幣別換算、bhuntr 地區、限學生標記、CompeteHub 篩選與去重、同來源同方案去重")
    from fetch.sources import sourcey
    krw = sourcey._money({"kind": "up-to", "amount": {"minor_units": 54_000_000, "currency": "KRW"}})
    check("sourcey：KRW 是零小數幣別，54,000,000 不除以 100，prize_usd 不放韓元", krw[0] == "最高 KRW 54,000,000" and krw[1] is None, krw)
    ngn = sourcey._money({"kind": "up-to", "amount": {"minor_units": 500_000_000, "currency": "NGN"}})
    check("sourcey：NGN 兩位小數 → 5,000,000，prize_usd 為 None（精選拿不到金額滿分）", ngn[0] == "最高 NGN 5,000,000" and ngn[1] is None, ngn)
    usd = sourcey._money({"kind": "up-to", "amount": {"minor_units": 10_000_000, "currency": "USD"}})
    check("sourcey：USD 照舊 $100,000、prize_usd 100000", usd[0] == "最高 $100,000" and usd[1] == 100_000, usd)
    jpy = sourcey._money({"amount": {"minor_units": 300_000, "currency": "JPY"}})
    kwd = sourcey._money({"amount": {"minor_units": 5_000, "currency": "KWD"}})
    check("sourcey：JPY 零小數、KWD 三位小數", jpy[2] == 300_000 and kwd[2] == 5, (jpy, kwd))
    import featured
    it = {"prize_usd": None, "extra": {"amount": 5_000_000.0, "currency": "NGN"}, "score": None}
    check("featured：NGN 不在匯率表 → 沒有金額分", featured.amount_points(it) == 0)
    it = {"prize_usd": None, "extra": {"amount": 54_000_000.0, "currency": "KRW"}, "score": None}
    check("featured：KRW 5,400 萬 ≈ US$36,700 → 17 分", featured.amount_points(it) == 17, featured.amount_points(it))

    cart = "CartesianForms：AI 建築國際競賽"
    check("bhuntr：標題有「國際」→ 全球", bhuntr._region(cart, "") == ["global"])
    check("bhuntr：簡章寫「全球開放」→ 全球", bhuntr._region("某某競賽", "三、參賽資格 全球開放，年滿18歲") == ["global"])
    check("bhuntr：只提到「全球頂尖」「在全球人工智慧崛起」→ 不算開放，台灣",
          bhuntr._region("某某營", "全球頂尖半導體設備商與台灣頂尖大學聯手；在全球人工智慧迅速崛起") == ["taiwan"])
    check("bhuntr：限中華民國國籍優先 → 台灣", bhuntr._region("國際 AI 盃", "參賽者須具備中華民國（臺灣）國籍。全球開放") == ["taiwan"])
    check("bhuntr：判不出來 → 台灣", bhuntr._region("某某 AI 競賽", "一般簡章文字") == ["taiwan"])

    ts = common.title_student_only
    check("限學生標題：校園黑客松、大專、高中、大學組、研究生、學生專屬",
          all(ts(t) for t in ("2027 台積電校園黑客松", "大專院校 AI 競賽", "高中職 AI 營", "AI 競賽（大學組）", "研究生專題", "學生專屬方案")))
    check("限學生標題：單獨「學生」或一般比賽不算；ai.title_zh 也檢查",
          not ts("學生組與社會組皆可") and not ts("AI 黑客松") and ts("Some Hack", "校園 AI 黑客松"))
    check("限學生資格：中文簡章只開放在學生 → 是", common.is_cjk_student_eligibility("A組:國小4-5年級在學生 / 同等學力自學生"))
    check("限學生資格：同時開放專業組／社會組 → 否",
          not common.is_cjk_student_eligibility("全球開放，分為專業組、學生組") and
          not common.is_cjk_student_eligibility("高中職組國內公私立高中、高職學生；社會組教師、一般社會人士"))
    check("限學生標題：不誤中「提高中小企業」「智慧校園」「提高校正」「校園」裸字樣",
          not any(ts(t) for t in ("提高中小企業 AI 轉型競賽", "智慧校園 AI 應用提案", "提高校正精度競賽", "數位校園導覽平台", "高中小學堂")))
    check("限學生標題：有上下文的仍判限學生（台積電校園黑客松、Qoder 高校、高中生、大專校院學生、校園賽）",
          all(ts(t) for t in ("2027 TSMC IT CareerHack 第8屆 台積電校園黑客松", "2026 Qoder 高校创造力大赛", "高中生 AI 營", "大專校院學生 AI 競賽",
                              "校園 AI 黑客松", "校園賽 AI 挑戰", "高中職 AI 營", "大學生 AI 創作")))
    check("限學生資格：同句並列教師／新創／個人／上班族／所有人／不分／皆可 → 否",
          not any(common.is_cjk_student_eligibility(t) for t in ("學生、教師、新創團隊皆可報名", "大專校院學生及一般上班族", "學生及不分身分之所有人", "在學學生與個人創作者均可",
                                                                "高中職學生與社會大眾皆可參加", "學生或新創團隊")))
    check("限學生資格：指導教師、個人賽、學生皆可、不分組別不算開放 → 仍判限學生（數感盃、全國創意與智慧科技競賽）",
          all(common.is_cjk_student_eligibility(t) for t in ("A組:國小4-5年級在學生 / 同等學力自學生", "全國國中、高中職、大專校院學生；每隊可有指導教師1-2名",
                                                              "高中職、大專校院學生皆可參加，不分組別", "全國大專校院學生；個人賽或團體賽")))
    rows = F.audience_filter([
        common.make_item(source="bhuntr", ref="s1", category="hackathon", title="2027 台積電校園黑客松", provider="X", url="https://e.example/1", fetched_at="t"),
        common.make_item(source="bhuntr", ref="s2", category="hackathon", title="數感盃", provider="X", url="https://e.example/2", fetched_at="t",
                         eligibility="A組:國小4-5年級在學生"),
        common.make_item(source="bhuntr", ref="s3", category="hackathon", title="AI 黑客松", provider="X", url="https://e.example/3", fetched_at="t",
                         eligibility="不限身分，歡迎所有人")])
    check("audience_filter：標題／中文資格限學生 → student_only True，一般的維持 False",
          [r["student_only"] for r in rows] == [True, True, False], [r["student_only"] for r in rows])

    check("CompeteHub：聚會、晚餐、之夜不是比賽",
          all(competehub.is_not_contest(t) for t in ("晚餐与演示之夜——物理AI", "黑AI：氛围编码DJ之夜", "AI Founders Meetup", "Demo Night", "Networking Happy Hour")))
    check("CompeteHub：有比賽字樣的不誤殺", not competehub.is_not_contest("AI Hackathon Demo Night") and not competehub.is_not_contest("开普敦黑客松"))

    def ch(ref, title, dl="2026-12-13", city=None):
        return common.make_item(source="competehub", ref=ref, category="hackathon", title=title, provider="Luma", url="https://c.example/" + ref,
                                fetched_at="t", claim_deadline=dl, mode="offline" if city else "online", location=city,
                                extra={"kind": "contest", "platform": "luma"})
    rows = [ch("lumaB", "《恶意AI：早期预警与归因黑客松》"), ch("lumaA", "流氓AI：早期预警与归因黑客松"), ch("lumaC", "叛逃AI：早期预警与归因黑客松"),
            ch("lumaL", "《2026伦敦——恶意AI：早期预警与归因黑客松》", city="伦敦"), ch("lumaE", "教育AI黑客松", "2026-12-12", "波士顿")]
    keep, dups = competehub.dedupe_series(rows)
    check("CompeteHub：同一場的線上多版本只留 ref 最前一筆；倫敦實體場與其他活動不動",
          sorted(i["refs"][0] for i in keep) == ["competehub:lumaA", "competehub:lumaE", "competehub:lumaL"] and dups == {"lumaB", "lumaC"},
          ([i["refs"][0] for i in keep], dups))
    check("CompeteHub：順序不影響結果（穩定）", sorted(i["refs"][0] for i in competehub.dedupe_series(rows[::-1])[0]) == sorted(i["refs"][0] for i in keep))

    carried = [ch("lumaB", "《恶意AI：早期预警与归因黑客松》"), ch("lumaC", "叛逃AI：早期预警与归因黑客松"), ch("lumaL", "《2026伦敦——恶意AI：早期预警与归因黑客松》", city="伦敦")]
    for c in carried:
        c["extra"]["dropped_on"] = "2026-12-09"
    keep2, _ = competehub.dedupe_series(carried + [ch("lumaZ", "流氓AI：早期预警与归因黑客松")])
    check("CompeteHub：沿用進來的舊項目也去重；同一場優先留這次真的抓到的（ref 較後也留），倫敦場不動",
          sorted(i["refs"][0] for i in keep2) == ["competehub:lumaL", "competehub:lumaZ"], [i["refs"][0] for i in keep2])
    keep3, _ = competehub.dedupe_series(carried)
    check("CompeteHub：沿用項目之間同一場只留 ref 最前一筆", sorted(i["refs"][0] for i in keep3) == ["competehub:lumaB", "competehub:lumaL"], [i["refs"][0] for i in keep3])

    def st(ref, title, value, usd, prov="Redis", url="https://redis.io/startups/"):
        return common.make_item(source="sourcey", ref=ref, category="startup", title=title, provider=prov, url=url, value=value,
                                prize_usd=usd, fetched_at="t", region=["global"])
    al = merge.load_aliases()
    out = merge.dedupe([st("a", "Free Redis for Qualifying Startups", "Free Redis for 6 months", None),
                        st("b", "Redis Startup Program", "Free Redis for 6 months", None)], al)
    check("merge：同來源同網址、價值相同、標題相近 → 併成一筆（Redis）", len(out) == 1 and len(out[0]["refs"]) == 2, [o["refs"] for o in out])
    out = merge.dedupe([st("a", "Databricks for Startups Program", "最高 $200,000 credits", 200000.0, "Databricks", "https://d.example/s"),
                        st("b", "Databricks for Startups Program Credits", "Up to $200,000 in credits", None, "Databricks", "https://d.example/s")], al)
    check("merge：價值文字不同但 $ 金額相同 → 併（Databricks）", len(out) == 1, [o["refs"] for o in out])
    out = merge.dedupe([st("a", "Cloudflare for Startups", "Up to $250,000", 250000.0, "Cloudflare", "https://cf.example/s"),
                        st("b", "Cloudflare for Startups - Tier 2", "Up to $250,000", 250000.0, "Cloudflare", "https://cf.example/s")], al)
    check("merge：分層方案（Tier）金額相同也不併", len(out) == 2, [o["refs"] for o in out])
    out = merge.dedupe([st("a", "Auth0 for Startups", "One year free", None, "Auth0", "https://a.example/s"),
                        st("b", "Auth0 for Startups Plan", "One year of B2B Professional", None, "Auth0", "https://a.example/s")], al)
    check("merge：沒有金額、價值文字不同（Auth0）→ 不確定，不併", len(out) == 2, [o["refs"] for o in out])
    out = merge.dedupe([st("a", "CleverTap Essentials Mid Year Sale", "90% off CleverTap Essentials for 6 months", None, "CleverTap", "https://clevertap.com/pricing/"),
                        st("b", "Mid-Year Sale - 90% off Essentials for 6 months", "90% off CleverTap Essentials for 6 months", None, "CleverTap", "https://clevertap.com/pricing/")], al)
    check("merge：標題差異只有描述贅字（CleverTap）仍併", len(out) == 1, [o["refs"] for o in out])

    def tt(ref, title, uuid, dl, prov="華梵大學"):
        return common.make_item(source="ttms", ref=ref, category="grant", title=title, provider=prov, fetched_at="t", region=["taiwan"],
                                url="https://ttms.etraining.gov.tw/eYVTR/YipClassApply/Detail?UUID=" + uuid, value="政府補助職訓", claim_deadline=dl)
    out = merge.dedupe([tt("a", "企業數位轉型AI自動化數據應用人才培訓第01期", "AAA", "2026-12-20"),
                        tt("b", "企業數位轉型AI自動化數據應用人才培訓第01期", "BBB", "2026-12-26")], al)
    check("merge：TTMS 同名不同期（UUID 不同、截止日不同）不併", len(out) == 2, [o["refs"] for o in out])
    out = merge.dedupe([tt("a", "企業數位轉型AI自動化數據應用人才培訓第01期", "AAA", "2026-12-20"),
                        tt("b", "企業數位轉型AI自動化數據應用人才培訓第01期", "BBB", "2026-12-20")], al)
    check("merge：TTMS 同截止日但網址 UUID 不同也不併（完整網址比對）", len(out) == 2, [o["refs"] for o in out])
    out = merge.dedupe([tt("a", "企業數位轉型AI自動化數據應用人才培訓第01期", "AAA", "2026-12-20"),
                        tt("b", "企業數位轉型AI自動化數據應用人才培訓第01期", "AAA", "2026-12-26")], al)
    check("merge：完整網址相同但截止日不同也不併", len(out) == 2, [o["refs"] for o in out])

    def ws(ref, title, dl=None, value="Free workshop seat"):
        return common.make_item(source="sourcey", ref=ref, category="startup", title=title, provider="Acme", url="https://acme.example/workshop",
                                value=value, fetched_at="t", region=["global"], claim_deadline=dl)
    out = merge.dedupe([ws("a", "AI Workshop 2026 Spring"), ws("b", "AI Workshop 2026 Fall")], al)
    check("merge：AI Workshop 2026 Spring vs Fall（同網址同價值）不併", len(out) == 2, [o["refs"] for o in out])
    out = merge.dedupe([ws("a", "AI Workshop 2026"), ws("b", "AI Workshop 2027")], al)
    check("merge：只差年份不併", len(out) == 2, [o["refs"] for o in out])
    out = merge.dedupe([ws("a", "AI Workshop London"), ws("b", "AI Workshop Tokyo")], al)
    check("merge：只差地名不併", len(out) == 2, [o["refs"] for o in out])
    out = merge.dedupe([ws("a", "AI Workshop 2026"), ws("b", "AI Workshop")], al)
    check("merge：只多一個年份也不併", len(out) == 2, [o["refs"] for o in out])

    # 精選：同來源同類型最多 1 筆、今天截止不進精選、整批匯入門檻 >=
    day0 = dt.date.fromisoformat(DAY)
    def fi(i, **kw):
        base = {"id": "x:%d" % i, "category": "grant", "provider_key": "p%d" % i, "title": "t%d" % i, "status": "active", "region": ["taiwan"],
                "student_only": False, "extra": {"kind": "training"}, "prize_usd": None, "score": None, "claim_deadline": "2026-12-20",
                "first_seen_at": "2026-01-01", "sources": [{"name": "ttms"}], "featured_score": 50}
        base.update(kw)
        return base
    picked = featured.select([fi(i) for i in range(5)])
    check("精選：同來源（ttms）同類型（training）最多 1 筆，即使 provider 不同", len(picked) == 1, [p["id"] for p in picked])
    picked = featured.select([fi(1), fi(2, extra={"kind": "contest"}, sources=[{"name": "bhuntr"}]), fi(3, extra={}, sources=[{"name": "ttms"}])])
    check("精選：不同來源或沒有 kind 的不受限", len(picked) == 3, [p["id"] for p in picked])
    check("精選：截止日是今天 → 不進精選（due_too_soon）；明天可以",
          featured.due_too_soon(fi(1, claim_deadline=DAY), day0) and not featured.due_too_soon(fi(1, claim_deadline="2026-12-09"), day0))
    bulk = featured.bulk_days([{"first_seen_at": "2026-12-01"}] * featured.BULK_DAY_MIN + [{"first_seen_at": "2026-12-02"}] * (featured.BULK_DAY_MIN - 1))
    check("精選：整批匯入門檻 >=（剛好 BULK_DAY_MIN 筆算整批）", bulk == {"2026-12-01"}, bulk)


def main():
    for t in (t_ai_rx, t_cn_grants, t_bhuntr, t_kstartup, t_zindi, t_nedo, t_budget, t_cache, t_usage, t_strip, t_scrub, t_carry, t_carry_dropped_on, t_removed, t_review_fixes):
        t()
    print("\n%s" % ("全部通過" if not FAILS else "失敗 %d 項：%s" % (len(FAILS), FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
