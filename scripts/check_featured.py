#!/usr/bin/env python3
"""featured.py 的驗收：造小的假資料驗每條規則、多樣性、可重現、除 featured_score 與 meta.featured 外資料不變。
只用暫存資料夾，不碰 data/。

用法：python3 scripts/check_featured.py
"""
import copy
import datetime as dt
import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import featured  # noqa: E402

TODAY = "2026-12-08"
T0 = dt.date.fromisoformat(TODAY)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("  ✓ " if ok else "  ✗ ") + name + ((" ：" + str(detail)) if detail and not ok else ""))


def day(n):
    return (T0 + dt.timedelta(days=n)).isoformat()


_n = [0]


def mk(**kw):
    """假 item；預設：很舊（不算新）、沒截止日、沒金額、沒 ai、分類 credit、各自獨立 provider。"""
    _n[0] += 1
    it = {"id": "x:%03d" % _n[0], "category": "credit", "title": "t%d" % _n[0], "provider": "p", "provider_key": "p%d" % _n[0],
          "url": "https://e.com/%d" % _n[0], "status": "active", "first_seen_at": "2026-01-01", "claim_deadline": None,
          "region": ["global"], "student_only": False, "extra": {}, "prize_usd": None, "score": None}
    extra = kw.pop("extra", None)
    it.update(kw)
    if extra:
        it["extra"] = extra
    return it


def parts(it, bulk=frozenset()):
    return featured.score_parts(it, T0, bulk)


def run_cli(d, extra_env=None):
    env = dict(os.environ, AIINTEL_TODAY=TODAY, **(extra_env or {}))
    return subprocess.run([sys.executable, str(ROOT / "featured.py"), "--data-dir", str(d)], capture_output=True, text=True, env=env, cwd=str(ROOT))


def main():
    print("排除")
    cases = {"student_only": mk(student_only=True), "link.dead": mk(link={"state": "broken", "dead": True}),
             "ai.tw=no": mk(ai={"tw": "no"}), "kind=job": mk(extra={"kind": "job"}),
             "status=予告": mk(extra={"status": "予告"}), "deal 無截止日": mk(category="deal"),
             "非 active 不打分": mk(status="expired")}
    for name, it in cases.items():
        if name == "非 active 不打分":
            d = {"meta": {}, "items": [it]}
            featured.run(d, T0)
            check(name, "featured_score" not in it and d["meta"]["featured"] == [])
        else:
            check(name + " → 無分數", parts(it) is None)
            d = {"meta": {}, "items": [copy.deepcopy(it)]}
            featured.run(d, T0)
            check(name + " → featured_score None、不進精選", d["items"][0]["featured_score"] is None and d["meta"]["featured"] == [])
    check("deal 有截止日可打分", parts(mk(category="deal", claim_deadline=day(5))) is not None)
    # tos_restricted 來源（meta.attribution 標的）：單一來源項目不進精選；同一筆還有別的正常來源就照算
    res = {"meta": {"attribution": [{"source": "restr", "tos_restricted": True}, {"source": "fine"}]}, "items": []}
    solo = mk(sources=[{"name": "restr"}], prize_usd=1e6, first_seen_at=day(0), claim_deadline=day(1), ai={"tw": "yes"})
    shared = mk(sources=[{"name": "restr"}, {"name": "fine"}])
    normal = mk(sources=[{"name": "fine"}])
    res["items"] = [solo, shared, normal] + [mk(provider_key="o%d" % i, category=["credit", "startup", "hackathon", "grant"][i % 4])
                                             for i in range(14)]
    chosen, _ = featured.run(res, T0)
    check("tos_restricted 單一來源項目：featured_score None、不進精選（即使滿分條件）",
          solo["featured_score"] is None and solo["id"] not in res["meta"]["featured"])
    check("tos_restricted 與正常來源合併的項目照算", shared["featured_score"] is not None)
    check("沒有 attribution 標記時不排除（舊資料相容）", parts(mk(sources=[{"name": "restr"}])) is not None)
    check("excluded() 回傳原因 tos_restricted", featured.excluded(solo, {"restr"}) == "tos_restricted")
    # deal（付費折扣）：分數照算，但不進 meta.featured，也不佔精選名額
    deal = mk(category="deal", claim_deadline=day(1), prize_usd=1e6, first_seen_at=day(0), ai={"tw": "yes"})
    others = [mk(provider_key="o%d" % i, category=["credit", "startup", "hackathon", "grant"][i % 4]) for i in range(14)]
    d = {"meta": {}, "items": [deal] + others}
    chosen, _ = featured.run(d, T0)
    check("deal 滿分也不進精選", deal["id"] not in d["meta"]["featured"] and all(it["category"] != "deal" for it in chosen))
    check("deal 的 featured_score 仍照算（100）", deal["featured_score"] == 100, deal["featured_score"])
    check("deal 不佔名額：其他項目補滿 12 筆", len(chosen) == 12, len(chosen))
    check("link.dead=false、ai.tw=yes 不排除", parts(mk(link={"dead": False}, ai={"tw": "yes"})) is not None)
    # 標題明確限學生（資料沒標 student_only）：視同 student_only；單獨「學生」不算
    for label, kw in [("title 含「高校」", {"title": "2026 Qoder 高校创造力大赛"}),
                      ("ai.title_zh 含「高校」", {"title": "Qoder contest", "ai": {"title_zh": "2026 Qoder 高校創造力大賽"}}),
                      ("含「大學生」", {"title": "大學生 AI 黑客松"}), ("含「大学生」", {"title": "大学生 AI 挑战赛"}),
                      ("含「在校生」", {"title": "在校生創新賽"}), ("含「學生組限定」", {"title": "AI 賽 學生組限定"}),
                      ("含 University Students Only（不分大小寫）", {"title": "Hack for University Students Only"}),
                      ("含 students only", {"title": "Open to students only"})]:
        it = mk(**kw)
        check("標題限學生：%s → 排除（student_only_title）" % label, featured.excluded(it) == "student_only_title" and parts(it) is None, featured.excluded(it))
    for label, kw in [("單獨「學生」", {"title": "AI 黑客松（開放學生組與社會組）"}), ("student 學生組別", {"title": "Open to students and professionals"}),
                      ("學生優惠", {"title": "GitHub 學生方案"})]:
        check("標題不夠明確、不排除：%s" % label, featured.excluded(mk(**kw)) is None)
    qoder = mk(title="2026 Qoder 高校创造力大赛", category="hackathon", first_seen_at=day(0), claim_deadline=day(2), prize_usd=1e6, ai={"tw": "yes"})
    d = {"meta": {}, "items": [qoder] + [mk(provider_key="o%d" % i, category=["credit", "startup", "hackathon", "grant"][i % 4]) for i in range(14)]}
    featured.run(d, T0)
    check("student_only=False 的「高校」比賽：featured_score None、不進精選（即使滿分條件）", qoder["featured_score"] is None and qoder["id"] not in d["meta"]["featured"])

    print("新（<=2 天 25、<=7 天 12）")
    for age, want in [(0, 25), (2, 25), (3, 12), (7, 12), (8, 0), (-1, 0)]:
        check("first_seen %d 天前 → %d" % (age, want), parts(mk(first_seen_at=day(-age)))["new"] == want)
    bulk = featured.bulk_days([mk(first_seen_at=day(-1)) for _ in range(150)] + [mk(first_seen_at=day(0)) for _ in range(149)])
    check("同一天 150 筆（>= 門檻，與 build_site.py、ledger.js 一致）= 整批匯入，不算新；149 筆算", bulk == {day(-1)}, bulk)
    check("整批匯入那天的項目新 = 0", parts(mk(first_seen_at=day(-1)), bulk)["new"] == 0)
    check("另一天的項目照算", parts(mk(first_seen_at=day(0)), bulk)["new"] == 25)

    print("今天截止不進精選、同來源同類型最多 1 筆")
    t_today = mk(first_seen_at=day(0), claim_deadline=day(0), prize_usd=1e6, ai={"tw": "yes"})
    t_tmr = mk(first_seen_at=day(0), claim_deadline=day(1), prize_usd=1e6, ai={"tw": "yes"}, provider_key="tomorrow")
    d = {"meta": {}, "items": [t_today, t_tmr]}
    featured.run(d, T0)
    check("截止日是今天：分數照算但不進精選；明天截止可以", t_today["featured_score"] is not None and t_today["id"] not in d["meta"]["featured"]
          and t_tmr["id"] in d["meta"]["featured"], d["meta"]["featured"])
    tt = [mk(provider_key="school%d" % i, category="grant", prize_usd=1e6 - i, extra={"kind": "training"}, sources=[{"name": "ttms"}]) for i in range(4)]
    tt.append(mk(provider_key="other", category="grant", prize_usd=1, extra={"kind": "contest"}, sources=[{"name": "bhuntr"}]))
    d = {"meta": {}, "items": tt}
    featured.run(d, T0)
    n_tt = sum(1 for i in tt if i["id"] in d["meta"]["featured"] and i["extra"]["kind"] == "training")
    check("同來源（ttms）同類型（training）掛不同學校，精選最多 1 筆；其他來源照放", n_tt == 1 and len(d["meta"]["featured"]) == 2, d["meta"]["featured"])
    pool = [mk(provider_key="b%d" % i, category=("hackathon", "grant", "credit", "startup")[i % 4], prize_usd=1e6 - i, extra={"kind": "contest"}, sources=[{"name": "bhuntr"}]) for i in range(8)]
    d = {"meta": {}, "items": pool}
    featured.run(d, T0)
    check("非職訓班類（contest）同來源不受「同來源同類型 1 筆」限制，只受 provider／分類上限", len(d["meta"]["featured"]) == 8, d["meta"]["featured"])
    cr = [mk(provider_key="c%d" % i, category="course", prize_usd=1e6 - i, extra={"kind": "course"}, sources=[{"name": "xsrc"}]) for i in range(3)]
    d = {"meta": {}, "items": cr}
    featured.run(d, T0)
    check("extra.kind 為 course 也算職訓班類：同來源最多 1 筆", len(d["meta"]["featured"]) == 1, d["meta"]["featured"])
    check("標題限學生字樣（校園、大專、高中、研究生…）排除", all(featured.excluded(mk(title=t)) == "student_only_title"
          for t in ("2027 台積電校園黑客松", "全國大專院校 AI 競賽", "高中職 AI 營", "研究生 AI 論文獎")))

    print("快截止")
    for left, want in [(0, 25), (3, 25), (4, 20), (7, 20), (8, 12), (14, 12), (15, 6), (30, 6), (31, 0), (-1, 0)]:
        check("截止日 %+d 天 → %d" % (left, want), parts(mk(claim_deadline=day(left)))["deadline"] == want)
    check("沒有截止日 → 0", parts(mk())["deadline"] == 0)

    print("金額（換美元等值再分級）")
    amt = lambda **kw: parts(mk(**kw))["amount"]  # noqa: E731
    for usd, want in [(500, 5), (999, 5), (1000, 10), (9999, 10), (10000, 17), (99999, 17), (100000, 25)]:
        check("prize_usd %d → %d" % (usd, want), amt(prize_usd=usd) == want)
    check("extra.prize_twd 3,300,000 ×0.031 = 10.2 萬美元 → 25", amt(extra={"prize_twd": 3_300_000}) == 25)
    check("extra.grant_twd 330,000 ×0.031 = 1 萬美元 → 17", amt(extra={"grant_twd": 330_000}) == 17)
    check("extra.prize_cny 72,000 ×0.14 = 1 萬美元 → 17", amt(extra={"prize_cny": 72_000}) == 17)
    check("extra.amount_cny 7,000 ×0.14 < 1000 → 5", amt(extra={"amount_cny": 7_000}) == 5)
    check("EUR 90,000 ×1.17 = 10.5 萬美元 → 25", amt(extra={"amount": 90_000, "currency": "EUR"}) == 25)
    check("GBP 8,000 ×1.34 = 10,720 → 17", amt(extra={"amount": 8_000, "currency": "GBP"}) == 17)
    check("JPY 16,000,000 ×0.0064 = 10.2 萬美元 → 25", amt(extra={"amount": 16_000_000, "currency": "JPY"}) == 25)
    check("KRW 15,000,000 ×0.00068 = 10,200 → 17", amt(extra={"amount": 15_000_000, "currency": "KRW"}) == 17)
    check("INR 1,000,000 ×0.011 = 11,000 → 17", amt(extra={"amount": 1_000_000, "currency": "INR"}) == 17)
    check("USD 500 → 5", amt(extra={"amount": 500, "currency": "USD"}) == 5)
    check("不認得的幣別、沒有 score → 0", amt(extra={"amount": 500_000, "currency": "XYZ"}) == 0)
    check("prize_usd 優先於 extra", amt(prize_usd=500, extra={"prize_twd": 3_300_000}) == 5)
    # 總預算不給金額分（與前端 amountOf 一致）；有「每案」單案金額的照算
    check("eu_ft 總預算（value 只有「總預算 €14M」）→ 不給金額分", amt(value="總預算 €14M", extra={"amount": 14_000_000, "currency": "EUR"}) == 0)
    check("value 寫 total budget → 不給金額分", amt(value="Total budget EUR 3M", extra={"amount": 3_000_000, "currency": "EUR"}) == 0)
    check("「每案 €3M–€5M，總預算 €15M」→ 單案金額照算（25）", amt(value="每案 €3M–€5M，總預算 €15M", extra={"amount": 5_000_000, "currency": "EUR"}) == 25)
    check("總預算類但有 score → 改走 score 分級", amt(value="總預算 €14M", score=85, extra={"amount": 14_000_000, "currency": "EUR"}) == 17)
    check("總預算類但有 prize_usd 仍用 prize_usd（前端也是 prize_usd 優先）", amt(value="總預算 €14M", prize_usd=500) == 5)
    # 匯率表與前端 web/ledger.js 的 FX 常數一致
    import re as _re
    js = (ROOT / "web" / "ledger.js").read_text()
    m = _re.search(r"const FX = \{([^}]*)\}", js)
    js_fx = {k: float(v) for k, v in _re.findall(r"(\w+):\s*([\d.]+)", m.group(1))} if m else {}
    check("匯率表與 web/ledger.js 的 FX 常數完全一致（幣別與數字）", bool(js_fx) and js_fx == {k: float(v) for k, v in featured.FX.items()}, (js_fx, featured.FX))
    check("featured 固定換算欄位（prize_twd／cny）用的就是 FX 表", all(c in featured.FX for _, c in featured.FIXED_FX_FIELDS))
    for sc, want in [(96, 17), (80, 17), (67.6, 10), (41, 5), (30, 0)]:
        check("沒有金額、score %s → %d" % (sc, want), amt(score=sc) == want)
    check("沒有金額也沒有 score → 0", amt() == 0)

    print("台灣能拿")
    check("ai.tw=yes → 25", parts(mk(ai={"tw": "yes"}))["taiwan"] == 25)
    check("region 含 taiwan、還沒有 ai → 20", parts(mk(region=["taiwan"]))["taiwan"] == 20)
    check("ai.tw=unknown → 5", parts(mk(ai={"tw": "unknown"}))["taiwan"] == 5)
    check("沒有 ai、不是台灣 → 5", parts(mk())["taiwan"] == 5)

    print("總分範圍")
    top = mk(first_seen_at=day(0), claim_deadline=day(1), prize_usd=1e6, ai={"tw": "yes"})
    check("滿分 100", parts(top) == {"new": 25, "deadline": 25, "amount": 25, "taiwan": 25} and sum(parts(top).values()) == 100)

    print("多樣性與排序")
    # 同 provider 最多 1 筆
    cats = ["credit", "startup", "hackathon", "grant", "checkin"]
    a = [mk(provider_key="same", prize_usd=1e6 - i, category="credit") for i in range(3)] + [
        mk(provider_key="o%d" % i, category=cats[i % 5]) for i in range(20)]
    d = {"meta": {}, "items": a}
    chosen, _ = featured.run(d, T0)
    check("同 provider 最多 1 筆", sum(1 for it in chosen if it["provider_key"] == "same") == 1)
    check("精選 12 筆", len(chosen) == 12 and len(d["meta"]["featured"]) == 12)
    # 同分類最多 4 筆
    b = [mk(category="credit", prize_usd=1e6) for _ in range(10)] + [mk(category=c, prize_usd=50_000) for c in cats[1:] for _ in range(4)]
    d = {"meta": {}, "items": b}
    chosen, _ = featured.run(d, T0)
    n_credit = sum(1 for it in chosen if it["category"] == "credit")
    check("同分類最多 4 筆", max(sum(1 for it in chosen if it["category"] == c) for c in cats) == 4 and n_credit == 4, n_credit)
    check("高分在前", [it["featured_score"] for it in chosen] == sorted((it["featured_score"] for it in chosen), reverse=True))
    # 台灣至少 3 筆
    c = [mk(category=cats[i % 5], provider_key="g%d" % i, prize_usd=1e6, ai={"tw": "yes"}) for i in range(15)]
    tw = [mk(category="grant", region=["taiwan"], provider_key="tw%d" % i, ai={"tw": "unknown"}) for i in range(5)]
    d = {"meta": {}, "items": c + tw}
    chosen, _ = featured.run(d, T0)
    n_tw = sum(1 for it in chosen if "taiwan" in it["region"])
    check("有台灣項目時至少放 3 筆（它們分數低也要補）", n_tw >= 3, n_tw)
    check("台灣項目從高分補", {it["id"] for it in chosen if "taiwan" in it["region"]} <= {it["id"] for it in tw})
    d2 = {"meta": {}, "items": [mk(provider_key="a%d" % i, category=cats[i % 5], prize_usd=1e6) for i in range(15)]}
    chosen, _ = featured.run(d2, T0)
    check("沒有台灣項目時照常選 12 筆", len(chosen) == 12)
    d3 = {"meta": {}, "items": [mk(category="grant", region=["taiwan"], provider_key="t%d" % i) for i in range(2)]}
    check("台灣項目不足 3 筆時全放、不報錯", len(featured.run(d3, T0)[0]) == 2)
    # 同分：截止日近的在前、再來 id 字典序
    t1 = mk(id="z:1", provider_key="k1", claim_deadline=day(50))
    t2 = mk(id="a:2", provider_key="k2", claim_deadline=day(50))
    t3 = mk(id="m:3", provider_key="k3", claim_deadline=day(40))
    t4 = mk(id="b:4", provider_key="k4")
    d = {"meta": {}, "items": [t1, t2, t3, t4]}
    featured.run(d, T0)
    check("同分：截止日近 → 遠 → 沒有；同截止日 id 字典序", d["meta"]["featured"] == ["m:3", "a:2", "z:1", "b:4"], d["meta"]["featured"])

    print("可重現、資料其餘不變（CLI，真的跑兩次）")
    data = json.loads((ROOT / "data" / "data.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        d1, d2_ = Path(tmp) / "a", Path(tmp) / "b"
        d1.mkdir()
        d2_.mkdir()
        (d1 / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
        shuffled = copy.deepcopy(data)
        random.Random(7).shuffle(shuffled["items"])
        (d2_ / "data.json").write_text(json.dumps(shuffled, ensure_ascii=False, indent=1) + "\n")
        p1 = run_cli(d1)
        check("CLI exit 0", p1.returncode == 0, p1.stderr[-300:])
        first = (d1 / "data.json").read_bytes()
        run_cli(d1)
        check("同一份資料跑兩次，data.json 位元相同", (d1 / "data.json").read_bytes() == first)
        run_cli(d2_)
        s2 = json.loads((d2_ / "data.json").read_text())
        s1 = json.loads(first)
        check("項目順序打亂後，meta.featured 相同", s1["meta"]["featured"] == s2["meta"]["featured"])
        check("精選 12 筆、無重複、都是 active", len(s1["meta"]["featured"]) == 12 and len(set(s1["meta"]["featured"])) == 12
              and all(next(i for i in s1["items"] if i["id"] == x)["status"] == "active" for x in s1["meta"]["featured"]))
        orig, new = copy.deepcopy(data), copy.deepcopy(s1)
        for it in new["items"]:
            it.pop("featured_score", None)
        new["meta"].pop("featured", None)
        for it in orig["items"]:
            it.pop("featured_score", None)
        orig["meta"].pop("featured", None)
        check("除 featured_score 與 meta.featured 外，data.json 完全不變", orig == new)
        check("每筆 active 的 featured_score 是數字或 None", all(
            (it["status"] != "active") or it["featured_score"] is None or 0 <= it["featured_score"] <= 100 for it in s1["items"]))
        check("非 active 沒有 featured_score", all("featured_score" not in it for it in s1["items"] if it["status"] != "active"))
        miss = run_cli(Path(tmp) / "none")
        check("讀不到 data.json → exit 1", miss.returncode == 1)

    bad = results.count(False)
    print("\n%s：%d 項，%d 項失敗" % ("✗ 失敗" if bad else "✓ 全部通過", len(results), bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
