#!/usr/bin/env python3
"""scripts/guides.py 的離線測試：不連網、不呼叫 AI（假 fetch、假模型回應）。全部寫在暫存資料夾，不碰真的 guides/ 與 .cache/。
用法：python3 scripts/test_guides.py"""
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guides as g  # noqa: E402

REAL_CALL = g.call_model
REAL_FETCH = g.fetch_official       # setUp 會把 g.fetch_official 換成「一被呼叫就 raise」，抓頁層的測試要用真的

PAGE = ("申請資格：設籍臺灣之中小企業。\n補助金額：每案最高補助新臺幣150萬元整。\n"
        "申請期間：自民國115年12月1日起至116年1月15日止。\n申請方式：線上填寫申請書並上傳公司登記證明文件。\n"
        "審查方式：書面審查後辦理簡報面談。\n") * 4
QUOTE_AMT = "每案最高補助新臺幣150萬元整"
QUOTE_DATE = "自民國115年12月1日起至116年1月15日止"
QUOTE_WHO = "申請資格：設籍臺灣之中小企業"
QUOTE_HOW = "線上填寫申請書並上傳公司登記證明文件"
QUOTE_REVIEW = "書面審查後辦理簡報面談"


def guide_json(**over):
    d = {"title_zh": "中小企業補助", "one_liner": "設籍臺灣中小企業可申請最高 150 萬元補助", "who": "設籍臺灣之中小企業",
         "value": "每案最高補助新臺幣 150 萬元", "deadline": "自民國 115 年 12 月 1 日起至 116 年 1 月 15 日止",
         "steps": ["線上填寫申請書", "上傳公司登記證明文件", "書面審查後辦理簡報面談"], "documents": ["公司登記證明文件"], "pitfalls": [],
         "claims": [{"text": "每案最高補助新臺幣 150 萬元", "quote": QUOTE_AMT},
                    {"text": "申請期間自民國 115 年 12 月 1 日至 116 年 1 月 15 日", "quote": QUOTE_DATE},
                    {"text": "限設籍臺灣之中小企業", "quote": QUOTE_WHO},
                    {"text": "線上填寫申請書並上傳公司登記證明文件", "quote": QUOTE_HOW},
                    {"text": "書面審查後辦理簡報面談", "quote": QUOTE_REVIEW}]}
    d.update(over)
    return d


def all_supported(n=5, **over):
    d = {"claims": [{"i": i, "verdict": "supported", "reason": "ok"} for i in range(n)], "body_issues": []}
    d.update(over)
    return d


class Boom(AssertionError):
    pass


def must_not_call(*a, **k):
    raise Boom("不該被呼叫")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.saved = (g.GUIDES_DIR, g.CACHE_DIR, g.DATA_PATH, g.SLEEP, g.fetch_official, g.call_model, dict(os.environ),
                      g.list_deepseek_models, g.http_get, g.urllib.request.urlopen)
        g.GUIDES_DIR, g.CACHE_DIR, g.DATA_PATH = self.dir / "guides", self.dir / "cache", self.dir / "data.json"
        g.SLEEP = lambda s: None
        for k in ("GUIDE_WRITER", "GUIDE_CHECKER", "GUIDE_RUN_USD", "GUIDE_WRITER_PRICE", "GUIDE_CHECKER_PRICE",
                  "DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY"):
            os.environ.pop(k, None)
        g.fetch_official, g.call_model = must_not_call, must_not_call
        g.list_deepseek_models, g.http_get, g.urllib.request.urlopen = must_not_call, must_not_call, must_not_call   # 不連網：沒被測試明確換掉就 raise
        g.DATA_PATH.write_text(json.dumps({"meta": {}, "items": [
            {"id": "grant:x:one", "url": "https://example.gov.tw/a", "status": "active", "title": "T", "ai": {"tw": "yes"}}]}))

    def tearDown(self):
        g.GUIDES_DIR, g.CACHE_DIR, g.DATA_PATH, g.SLEEP, g.fetch_official, g.call_model = self.saved[:6]
        os.environ.clear()
        os.environ.update(self.saved[6])
        g.list_deepseek_models, g.http_get, g.urllib.request.urlopen = self.saved[7:]
        self.tmp.cleanup()

    def build(self, fetch=None, writer=None, checker=None, url="https://example.gov.tw/a"):
        return g.build_record("grant:x:one", url, fetch=fetch or (lambda u: PAGE), writer=writer or (lambda p, u: guide_json()),
                              checker=checker or (lambda p, gd: all_supported()), writer_model="deepseek:deepseek-flash",
                              checker_model="deepseek:deepseek-v4-pro", cache_dir=self.dir / "cache")

    def record(self, slug):
        """本機完整紀錄（.cache/guides/records/<slug>.json）；run／finalize／revise 的狀態都在這裡。"""
        return json.loads((g.records_dir() / (slug + ".json")).read_text())

    def public_file(self, slug):
        return g.GUIDES_DIR / (slug + ".json")

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = g.main(argv)
        return code, out.getvalue(), err.getvalue()


class TestPipeline(Base):
    def test_all_pass_published(self):
        rec = self.build()
        self.assertEqual(rec["status"], "published")
        self.assertEqual(rec["check"]["verdict"], "pass")
        self.assertEqual(rec["check"]["stage"], "done")
        self.assertEqual(rec["disclaimer"], "AI 整理，以官方公告為準")
        self.assertEqual(rec["slug"], g.slug_of("grant:x:one"))
        self.assertRegex(rec["slug"], r"^[0-9a-f]{12}$")
        self.assertEqual(len(rec["check"]["page_sha256"]), 64)
        self.assertTrue((self.dir / "cache" / (rec["slug"] + ".txt")).exists())
        g.save_record(rec)
        saved = json.loads((g.GUIDES_DIR / (rec["slug"] + ".json")).read_text())
        self.assertEqual(saved["status"], "published")
        self.assertEqual(set(saved["check"]), {"verdict", "checked_at", "writer_model", "checker_model", "official_url", "page_sha256"})
        self.assertEqual(self.record(rec["slug"])["check"]["ai"], rec["check"]["ai"])     # 完整紀錄（含核對者理由）留在 .cache

    def test_quote_not_in_page_fails_without_calling_checker(self):
        bad = guide_json()
        bad["claims"][0]["quote"] = "每案最高補助新臺幣200萬元整"
        rec = self.build(writer=lambda p, u: bad, checker=must_not_call)
        self.assertEqual(rec["status"], "failed")
        self.assertEqual(rec["check"]["stage"], "mechanical")
        self.assertTrue(any("quote 不在官方頁原文" in r for r in rec["check"]["reasons"]))

    def test_quote_matching_ignores_whitespace_and_width(self):
        page = PAGE.replace("新臺幣150萬元整", "新臺幣 150\n萬元整")
        q = "每案最高補助新臺幣１５０萬元整"       # 全形數字
        gd = guide_json()
        gd["claims"][0]["quote"] = q
        rec = self.build(fetch=lambda u: page, writer=lambda p, u: gd)
        self.assertEqual(rec["status"], "published", rec["check"]["reasons"])

    def test_short_quote_fails(self):
        gd = guide_json()
        gd["claims"][0] = {"text": "最高 150 萬元", "quote": "150萬元"}
        rec = self.build(writer=lambda p, u: gd, checker=must_not_call)
        self.assertEqual(rec["check"]["stage"], "mechanical")
        self.assertTrue(any("太短" in r for r in rec["check"]["reasons"]))

    def test_claim_number_not_in_quote_fails(self):
        gd = guide_json()
        gd["claims"][0]["text"] = "每案最高補助新臺幣 300 萬元"
        rec = self.build(writer=lambda p, u: gd, checker=must_not_call)
        self.assertEqual(rec["check"]["stage"], "mechanical")

    def test_body_number_not_in_page_fails(self):
        rec = self.build(writer=lambda p, u: guide_json(steps=["線上填寫申請書", "約 3 週後收到通知 99", "書面審查後辦理簡報面談"]), checker=must_not_call)
        self.assertEqual(rec["check"]["stage"], "mechanical")
        self.assertTrue(any("99" in r for r in rec["check"]["reasons"]))

    def test_contact_info_fails(self):
        gd = guide_json(pitfalls=["有問題請洽 service@example.gov.tw"])
        rec = self.build(writer=lambda p, u: gd, checker=must_not_call)
        self.assertEqual(rec["check"]["stage"], "mechanical")
        self.assertTrue(any("電話或 email" in r for r in rec["check"]["reasons"]))

    def test_empty_claims_is_write_failure(self):
        rec = self.build(writer=lambda p, u: guide_json(claims=[]), checker=must_not_call)
        self.assertEqual(rec["status"], "failed")
        self.assertEqual(rec["check"]["stage"], "write")

    def test_checker_unsupported_fails(self):
        resp = all_supported()
        resp["claims"][1] = {"i": 1, "verdict": "unsupported", "reason": "官方頁沒寫"}
        rec = self.build(checker=lambda p, gd: resp)
        self.assertEqual(rec["status"], "failed")
        self.assertEqual(rec["check"]["verdict"], "fail")
        self.assertEqual(rec["check"]["stage"], "ai")
        self.assertTrue(any("unsupported" in r for r in rec["check"]["reasons"]))
        self.assertIsNotNone(rec["guide"])        # failed 也留著正文方便看原因

    def test_checker_contradicted_fails(self):
        resp = all_supported()
        resp["claims"][0]["verdict"] = "contradicted"
        self.assertEqual(self.build(checker=lambda p, gd: resp)["status"], "failed")

    def test_checker_body_issue_fails(self):
        resp = all_supported(body_issues=[{"field": "steps", "text": "需於三日內繳交", "reason": "官方頁沒寫"}])
        rec = self.build(checker=lambda p, gd: resp)
        self.assertEqual(rec["status"], "failed")
        self.assertTrue(any("正文有無根據" in r for r in rec["check"]["reasons"]))

    def test_checker_malformed_fails_closed(self):
        for resp in ({"claims": [{"i": 0, "verdict": "supported"}], "body_issues": []},               # 少條
                     all_supported(**{"claims": [{"i": i, "verdict": "ok"} for i in range(3)]}),      # verdict 不合法
                     {"claims": all_supported()["claims"]},                                           # 沒 body_issues
                     all_supported(**{"claims": [{"i": 0, "verdict": "supported"}] * 3})):            # 索引重複
            rec = self.build(checker=lambda p, gd, r=resp: r)
            self.assertEqual(rec["status"], "failed", resp)

    def test_checker_call_error_failed(self):
        def boom(p, gd):
            raise g.ModelError("HTTP 500")
        rec = self.build(checker=boom)
        self.assertEqual((rec["status"], rec["check"]["stage"]), ("failed", "ai"))

    def test_fetch_failure_failed_with_reason(self):
        def nope(u):
            raise g.PageError("抓不到官方頁：HTTP Error 404")
        rec = self.build(fetch=nope, writer=must_not_call, checker=must_not_call)
        self.assertEqual(rec["status"], "failed")
        self.assertEqual(rec["check"]["stage"], "fetch")
        self.assertIsNone(rec["guide"])
        self.assertIsNone(rec["check"]["page_sha256"])
        self.assertTrue(any("404" in r for r in rec["check"]["reasons"]))


class TestFetchLayer(Base):
    def test_extract_text_drops_script_style_nav(self):
        html = ("<html><head><title>公告</title><style>.a{}</style></head><body><nav>首頁 選單</nav>"
                "<script>var x=1;</script><h1>標題</h1><p>內文<br>第二行</p><ul><li>甲</li><li>乙</li></ul></body></html>")
        t = g.extract_text(html)
        self.assertIn("標題", t)
        self.assertIn("內文", t)
        self.assertIn("甲", t)
        for bad in ("var x", ".a{}", "選單"):
            self.assertNotIn(bad, t)

    def test_short_page_rejected(self):
        orig = g.http_get
        g.http_get = lambda *a, **k: "<html><body><p>很短</p></body></html>".encode()
        try:
            with self.assertRaises(g.PageError) as cm:
                REAL_FETCH("https://example.gov.tw/a")
            self.assertIn("< 300", str(cm.exception))
        finally:
            g.http_get = orig

    def test_non_2xx_and_tos_host_and_pdf(self):
        orig = g.http_get

        def http404(*a, **k):
            raise RuntimeError("GET x 失敗：HTTP Error 404: Not Found")
        g.http_get = http404
        try:
            with self.assertRaises(g.PageError) as cm:
                REAL_FETCH("https://example.gov.tw/a")
            self.assertIn("404", str(cm.exception))
            g.http_get = lambda *a, **k: b"%PDF-1.7 ..."
            with self.assertRaises(g.PageError):
                REAL_FETCH("https://example.gov.tw/a.pdf")
            g.http_get = must_not_call               # 條款限制站根本不該發請求
            with self.assertRaises(g.PageError):
                REAL_FETCH("https://competehub.dev/x")
            with self.assertRaises(g.PageError):
                REAL_FETCH("ftp://example.gov.tw/a")
        finally:
            g.http_get = orig

    def test_big5_decoding(self):
        body = ("<html><head><meta charset=\"big5\"></head><body><p>" + "申請資格為設籍臺灣之中小企業。" * 30 + "</p></body></html>")
        orig = g.http_get
        g.http_get = lambda *a, **k: body.encode("big5")
        try:
            self.assertIn("設籍臺灣", REAL_FETCH("https://example.gov.tw/a"))
        finally:
            g.http_get = orig


class TestCli(Base):
    def test_same_model_refused_before_anything(self):
        os.environ.update({"DEEPSEEK_API_KEY": "sk-test-secret", "GUIDE_WRITER": "deepseek:deepseek-flash",
                           "GUIDE_CHECKER": "DeepSeek:deepseek-flash"})
        code, out, err = self.run_main(["run", "--ids", "grant:x:one"])
        self.assertEqual(code, 2)
        self.assertIn("同一個模型", err)
        self.assertFalse(g.GUIDES_DIR.exists())
        code, _, err = self.run_main(["run", "--dry-run", "--ids", "grant:x:one"])    # dry-run 也拒絕
        self.assertEqual(code, 2)

    def test_no_key_exits_nonzero_and_writes_nothing(self):
        code, out, err = self.run_main(["run", "--ids", "grant:x:one"])
        self.assertEqual(code, 2)
        self.assertIn("DEEPSEEK_API_KEY", err)
        self.assertFalse(g.GUIDES_DIR.exists())

    def test_anthropic_checker_needs_its_own_key(self):
        os.environ.update({"DEEPSEEK_API_KEY": "sk-test-secret", "GUIDE_CHECKER": "anthropic:some-model"})
        code, out, err = self.run_main(["run", "--ids", "grant:x:one"])
        self.assertEqual(code, 2)
        self.assertIn("ANTHROPIC_API_KEY", err)
        self.assertNotIn("sk-test-secret", out + err)

    def test_bad_provider_and_missing_model(self):
        os.environ.update({"DEEPSEEK_API_KEY": "sk-test-key", "GUIDE_CHECKER": "openai:gpt"})
        self.assertEqual(self.run_main(["run", "--ids", "grant:x:one"])[0], 2)
        os.environ["GUIDE_CHECKER"] = "deepseek:deepseek-v4-pro"
        g.list_deepseek_models = lambda key: {"deepseek-flash"}
        code, out, err = self.run_main(["run", "--ids", "grant:x:one"])
        self.assertEqual(code, 2)
        self.assertIn("deepseek-v4-pro", err)
        self.assertFalse(g.GUIDES_DIR.exists())

    def test_dry_run_calls_no_model_and_writes_no_guides(self):
        g.fetch_official = lambda url: PAGE
        code, out, err = self.run_main(["run", "--dry-run", "--ids", "grant:x:one"])    # call_model 已被換成 must_not_call
        self.assertEqual(code, 0, err)
        self.assertIn("[dry-run]", out)
        self.assertIn("token", out)
        self.assertFalse(g.GUIDES_DIR.exists())          # 沒有 guides/<slug>.json（usage.json 在 .cache/guides/，不在 guides/）

    def test_dry_run_reports_fetch_failure(self):
        def nope(u):
            raise g.PageError("抓不到官方頁：HTTP Error 404")
        g.fetch_official = nope
        code, out, err = self.run_main(["run", "--dry-run", "--ids", "grant:x:one"])
        self.assertEqual(code, 1)
        self.assertIn("404", err)

    def test_full_run_with_fake_model_records_usage_and_hides_key(self):
        os.environ.update({"DEEPSEEK_API_KEY": "sk-test-secret"})
        g.list_deepseek_models = lambda key: {"deepseek-flash", "deepseek-v4-pro"}
        g.fetch_official = lambda url: PAGE
        calls = []

        def fake_call(spec, messages, max_tokens, timeout=0):
            calls.append(spec)
            if spec.endswith("flash"):
                return json.dumps(guide_json()), 3000, 800
            return json.dumps(all_supported()), 3500, 200
        g.call_model = fake_call
        code, out, err = self.run_main(["run", "--ids", "grant:x:one"])
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, ["deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"])
        rec = json.loads((g.GUIDES_DIR / (g.slug_of("grant:x:one") + ".json")).read_text())
        self.assertEqual(rec["status"], "published")
        self.assertEqual((rec["check"]["writer_model"], rec["check"]["checker_model"]), ("deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"))
        u = json.loads((g.CACHE_DIR / "usage.json").read_text())
        day = u["days"][g.today()]
        self.assertEqual(day["deepseek:deepseek-flash"]["prompt_tokens"], 3000)
        self.assertEqual(day["deepseek:deepseek-v4-pro"]["completion_tokens"], 200)
        for f in list(g.GUIDES_DIR.glob("*.json")) + list(g.records_dir().glob("*.json")):
            self.assertNotIn("sk-test-secret", f.read_text())
        self.assertNotIn("sk-test-secret", out + err)

    def test_retry_once_then_fail_and_usage_recorded(self):
        os.environ.update({"DEEPSEEK_API_KEY": "sk-test-key"})
        n = []

        def flaky(spec, messages, max_tokens, timeout=0):
            n.append(1)
            if len(n) == 1:
                raise g.ModelError("HTTP 500")
            return "不是 JSON", 100, 10
        g.call_model = flaky
        usage = g.Usage(1.0, {"deepseek:deepseek-flash": (0.3, 1.2)})
        with self.assertRaises(g.ModelError):
            g.ask_json("deepseek:deepseek-flash", [{"role": "user", "content": "x"}], 100, usage, 50)
        self.assertEqual(len(n), 2)                       # 最多重試 1 次
        self.assertEqual(usage.calls, 1)                  # 付費的那次有記帳
        self.assertTrue((g.CACHE_DIR / "usage.json").exists())

    def test_budget_stop(self):
        os.environ.update({"DEEPSEEK_API_KEY": "sk-test-key"})
        g.call_model = must_not_call
        usage = g.Usage(0.0001, {"deepseek:deepseek-flash": (0.3, 1.2)})
        with self.assertRaises(g.BudgetStop):
            g.ask_json("deepseek:deepseek-flash", [{"role": "user", "content": "x" * 5000}], 4000, usage, 2500)

    def test_max_limits_count(self):
        g.fetch_official = lambda url: PAGE
        data = json.loads(g.DATA_PATH.read_text())
        data["items"] += [dict(data["items"][0], id="grant:x:two"), dict(data["items"][0], id="grant:x:three")]
        g.DATA_PATH.write_text(json.dumps(data))
        code, out, err = self.run_main(["run", "--dry-run", "--max", "1", "--ids", "grant:x:one,grant:x:two,grant:x:three"])
        self.assertEqual(out.count("官方頁 http"), 1)
        self.assertIn("另外 2 筆這次不處理", out)

    def test_queue_official_url_override_and_select(self):
        (self.dir / "q.json").write_text(json.dumps({"items": [{"id": "grant:x:one", "official_url": "https://real.gov.tw/p"}, "grant:x:two"]}))
        self.assertEqual(g.load_queue(self.dir / "q.json"),
                         [{"id": "grant:x:one", "official_url": "https://real.gov.tw/p"}, {"id": "grant:x:two", "official_url": None}])
        seen = []
        g.fetch_official = lambda url: seen.append(url) or PAGE
        self.run_main(["run", "--dry-run", "--queue", str(self.dir / "q.json")])
        self.assertEqual(seen, ["https://real.gov.tw/p"])        # grant:x:two 不在 data.json → 略過
        seen.clear()
        self.run_main(["run", "--dry-run", "--queue", str(self.dir / "q.json"), "--ids", "grant:x:one"])
        self.assertEqual(seen, ["https://real.gov.tw/p"])        # --ids 也吃 queue.json 的 official_url 覆寫

    def test_select_filters(self):
        base = {"status": "active", "ai": {"tw": "yes"}, "url": "https://a.tw", "title": "t", "featured_score": 10}
        items = [dict(base, id="a", featured_score=30), dict(base, id="b", featured_score=50),
                 dict(base, id="c", status="expired"), dict(base, id="d", ai={"tw": "unknown"}),
                 dict(base, id="e", claim_deadline="2026-12-20"), dict(base, id="f", claim_deadline="2027-01-05", featured_score=40),
                 dict(base, id="g", claim_deadline="2026-12-10")]
        cands, _ = g.candidates({"items": items, "meta": {}}, today_s="2026-12-10")
        self.assertEqual([c["id"] for c in cands], ["b", "f", "a"])        # 20 天內截止（e、g）與非 active／非 tw 都排除，依分數排序


class TestAgentMode(Base):
    SLUG = g.slug_of("grant:x:one")

    def make_req(self):
        rec = g.build_record("grant:x:one", "https://example.gov.tw/a", fetch=lambda u: PAGE, writer=lambda p, u: guide_json(),
                             checker=must_not_call, writer_model="deepseek:deepseek-flash", checker_model="agent",
                             cache_dir=g.CACHE_DIR, agent_check=True)
        g.save_record(rec)
        return rec, json.loads((g.CACHE_DIR / (self.SLUG + ".checkreq.json")).read_text())

    def finalize(self, req, **over):
        ans = {"page_sha256": req["page_sha256"], "guide_sha256": req["guide_sha256"],
               "claims": [{"i": c["index"], "verdict": "supported", "reason": "ok"} for c in req["claims"]], "body_issues": []}
        ans.update(over)
        p = self.dir / "ans.json"
        p.write_text(json.dumps(ans))
        name = "Claude Code 子代理 claude-sonnet-5-5（effort high）"
        code, out, err = self.run_main(["finalize", "--slug", self.SLUG, "--verdict", str(p), "--checker-name", name])
        return code, self.record(self.SLUG)

    def test_agent_mode_writes_request_and_awaits(self):
        rec, req = self.make_req()                       # checker=must_not_call：呼叫就炸
        self.assertEqual(rec["status"], "awaiting_check")
        pub = self.record(self.SLUG)
        self.assertFalse(self.public_file(self.SLUG).exists())           # 還沒核對的不進 guides/
        self.assertEqual(pub["status"], "awaiting_check")
        self.assertEqual(req["slug"], self.SLUG)
        self.assertEqual(req["official_url"], "https://example.gov.tw/a")
        self.assertEqual(req["page_sha256"], pub["check"]["page_sha256"])
        self.assertEqual(req["guide_sha256"], g.guide_sha256(req["guide"]))
        self.assertEqual(Path(req["page_text_path"]).read_text(), PAGE)
        self.assertEqual([(c["index"], c["quote"]) for c in req["claims"]][0], (0, QUOTE_AMT))
        self.assertIn("claims", req["answer_format"]["範例"])
        self.assertIn("supported", req["instructions"])
        self.assertIn("quote", json.dumps(pub["guide"]["claims"]))      # 完整紀錄（只在 .cache）帶 quote；公開檔要到 published 才會有、而且沒有 quote

    def test_run_checker_agent_cli_needs_no_checker_key(self):
        os.environ["DEEPSEEK_API_KEY"] = "sk-test-secret"
        g.list_deepseek_models = lambda key: {"deepseek-flash", "deepseek-v4-pro"}
        g.fetch_official = lambda url: PAGE
        g.call_model = lambda spec, messages, max_tokens, timeout=0: (json.dumps(guide_json()), 10, 10)   # 只有寫手會被呼叫
        code, out, err = self.run_main(["run", "--checker", "agent", "--ids", "grant:x:one"])
        self.assertEqual(code, 0, err)
        self.assertIn("awaiting_check", out)
        self.assertTrue((g.CACHE_DIR / (self.SLUG + ".checkreq.json")).exists())
        self.assertEqual(self.record(self.SLUG)["status"], "awaiting_check")
        self.assertFalse(self.public_file(self.SLUG).exists())

    def test_default_checker_is_v4_pro(self):
        self.assertEqual(g.DEFAULT_CHECKER, "deepseek:deepseek-v4-pro")

    def test_finalize_all_supported_published_without_quotes(self):
        _, req = self.make_req()
        code, pub = self.finalize(req)
        self.assertEqual(code, 0)
        self.assertEqual(pub["status"], "published")
        self.assertEqual(pub["check"]["verdict"], "pass")
        self.assertEqual(pub["check"]["checker_model"], "Claude Code 子代理 claude-sonnet-5-5（effort high）")
        self.assertEqual(pub["check"]["checked_at"], g.today())
        self.assertEqual(pub["check"]["writer_model"], "deepseek:deepseek-flash")
        self.assertEqual(pub["guide"]["claims"][0]["text"], "每案最高補助新臺幣 150 萬元")      # 完整紀錄（.cache）留核對者說明
        text = self.public_file(self.SLUG).read_text()          # 收卷 published 後才有公開檔
        for q in (QUOTE_AMT, QUOTE_DATE, QUOTE_WHO):
            self.assertNotIn(q, text)
        self.assertNotIn('"quote":', text)
        self.assertEqual(json.loads(text)["guide"]["claims"][0], {"text": "每案最高補助新臺幣 150 萬元", "verdict": "supported"})

    def test_finalize_missing_claim_fails(self):
        _, req = self.make_req()
        code, pub = self.finalize(req, claims=[{"i": 0, "verdict": "supported", "reason": "ok"}, {"i": 1, "verdict": "supported", "reason": "ok"}])
        self.assertEqual((code, pub["status"]), (1, "failed"))
        self.assertTrue(any("只回了 2 條" in r for r in pub["check"]["reasons"]))

    def test_finalize_duplicate_claim_fails(self):
        _, req = self.make_req()
        code, pub = self.finalize(req, claims=[{"i": i, "verdict": "supported", "reason": "ok"} for i in (0, 1, 1)])
        self.assertEqual(pub["status"], "failed")

    def test_finalize_hash_mismatch_fails(self):
        _, req = self.make_req()
        code, pub = self.finalize(req, page_sha256="0" * 64)
        self.assertEqual((code, pub["status"]), (1, "failed"))
        self.assertTrue(any("page_sha256" in r for r in pub["check"]["reasons"]))
        _, pub = self.finalize(req, guide_sha256="f" * 64)
        self.assertEqual(pub["status"], "failed")
        self.assertTrue(any("guide_sha256" in r for r in pub["check"]["reasons"]))

    def test_finalize_unsupported_or_body_issue_fails(self):
        _, req = self.make_req()
        rows = [{"i": 0, "verdict": "supported", "reason": "ok"}, {"i": 1, "verdict": "unsupported", "reason": "找不到"},
                {"i": 2, "verdict": "supported", "reason": "ok"}, {"i": 3, "verdict": "supported", "reason": "ok"},
                {"i": 4, "verdict": "supported", "reason": "ok"}]
        code, pub = self.finalize(req, claims=rows)
        self.assertEqual((code, pub["status"]), (1, "failed"))
        self.assertEqual(pub["check"]["ai"][1]["verdict"], "unsupported")
        self.assertFalse(self.public_file(self.SLUG).exists())
        _, req = self.make_req()                       # 重新出題（上面真的判不過的收卷不能重交）
        _, pub = self.finalize(req, body_issues=[{"field": "steps", "text": "x", "reason": "y"}])
        self.assertEqual(pub["status"], "failed")

    def test_finalize_garbage_answer_fails_closed(self):
        _, req = self.make_req()
        p = self.dir / "ans.json"
        p.write_text("not json at all")
        code, out, err = self.run_main(["finalize", "--slug", self.SLUG, "--verdict", str(p), "--checker-name", "x"])
        self.assertEqual(code, 1)
        self.assertEqual(self.record(self.SLUG)["status"], "failed")
        self.assertFalse(self.public_file(self.SLUG).exists())

    def test_finalize_tampered_request_fails_and_published_not_overwritten(self):
        _, req = self.make_req()
        code, pub = self.finalize(req)
        self.assertEqual(pub["status"], "published")
        p = self.dir / "ans.json"
        code, out, err = self.run_main(["finalize", "--slug", self.SLUG, "--verdict", str(p), "--checker-name", "x"])
        self.assertEqual(code, 2)                          # 已 published，不覆寫
        _, req2 = self.make_req()                          # 重新出題
        req2["guide"]["steps"][0] = "改過的步驟"
        (g.CACHE_DIR / (self.SLUG + ".checkreq.json")).write_text(json.dumps(req2))
        code, pub = self.finalize(req2)
        self.assertEqual(pub["status"], "failed")


    def retamper(self, mutate_req_guide, also_record=False):
        """重新出題，改題目檔的 guide（並讓 guide_sha256 與之相符，模擬有心竄改）；also_record：連 .cache 的紀錄也一起改。"""
        _, req = self.make_req()
        mutate_req_guide(req["guide"])
        req["guide_sha256"] = g.guide_sha256(req["guide"])
        (g.CACHE_DIR / (self.SLUG + ".checkreq.json")).write_text(json.dumps(req))
        if also_record:
            rec = self.record(self.SLUG)
            mutate_req_guide(rec["guide"])
            g.atomic_write(g.records_dir() / (self.SLUG + ".json"), rec)
        return req

    def test_finalize_page_cache_missing_fails_closed(self):
        _, req = self.make_req()
        Path(req["page_text_path"]).unlink()
        code, pub = self.finalize(req)
        self.assertEqual((code, pub["status"]), (1, "failed"))
        self.assertTrue(any("讀不到" in r for r in pub["check"]["reasons"]), pub["check"]["reasons"])
        self.assertFalse(self.public_file(self.SLUG).exists())

    def test_finalize_page_cache_changed_fails(self):
        _, req = self.make_req()
        Path(req["page_text_path"]).write_text(PAGE + "多一句")
        code, pub = self.finalize(req)
        self.assertEqual((code, pub["status"]), (1, "failed"))
        self.assertTrue(any("page_sha256" in r for r in pub["check"]["reasons"]))

    def test_finalize_request_guide_differs_from_record_fails(self):
        """題目檔的 guide 連同它的 guide_sha256 一起被改成另一份（答卷照新 hash 填）→ 與紀錄的 guide 不同，failed。"""
        req = self.retamper(lambda gd: gd["steps"].__setitem__(0, "改過的步驟"))
        orig_guide = self.record(self.SLUG)["guide"]
        code, pub = self.finalize(req)
        self.assertEqual((code, pub["status"]), (1, "failed"))
        self.assertTrue(any("紀錄" in r for r in pub["check"]["reasons"]), pub["check"]["reasons"])
        self.assertFalse(self.public_file(self.SLUG).exists())
        self.assertEqual(pub["guide"], orig_guide)                    # 失敗的 finalize 不能把題目檔改過的 guide 寫進紀錄
        code, pub = self.finalize(req)                                # 再交一次（failed＋答卷壞掉允許重交）：還是 failed，不能靠第一次失敗繞過綁定
        self.assertEqual((code, pub["status"]), (1, "failed"))
        self.assertEqual(pub["guide"], orig_guide)
        self.assertFalse(self.public_file(self.SLUG).exists())

    def test_finalize_request_official_url_or_page_hash_not_bound_to_record_fails(self):
        _, req = self.make_req()
        req["official_url"] = "https://evil.example/phish"
        (g.CACHE_DIR / (self.SLUG + ".checkreq.json")).write_text(json.dumps(req))
        code, pub = self.finalize(req)
        self.assertEqual((code, pub["status"]), (1, "failed"))
        self.assertTrue(any("official_url" in r for r in pub["check"]["reasons"]), pub["check"]["reasons"])
        self.assertEqual(pub["check"]["official_url"], "https://example.gov.tw/a")      # 紀錄的網址不被題目檔蓋掉
        self.assertFalse(self.public_file(self.SLUG).exists())
        _, req = self.make_req()                                       # 官方頁快取與題目檔的 page_sha256 一起換成另一份
        newpage = PAGE + "\n另一份官方頁"
        Path(req["page_text_path"]).write_text(newpage)
        req["page_sha256"] = hashlib.sha256(newpage.encode("utf-8")).hexdigest()
        (g.CACHE_DIR / (self.SLUG + ".checkreq.json")).write_text(json.dumps(req))
        code, pub = self.finalize(req)
        self.assertEqual((code, pub["status"]), (1, "failed"))
        self.assertTrue(any("page_sha256" in r for r in pub["check"]["reasons"]), pub["check"]["reasons"])

    def test_finalize_reruns_mechanical_quote_on_tampered_guide(self):
        """連紀錄與題目檔一起改（hash 全部一致），但 quote 不在官方頁 → finalize 重跑機械核對，failed。"""
        def bad_quote(gd):
            gd["claims"][0]["quote"] = "每案最高補助新臺幣200萬元整"
        req = self.retamper(bad_quote, also_record=True)
        code, pub = self.finalize(req)
        self.assertEqual((code, pub["status"], pub["check"]["stage"]), (1, "failed", "mechanical"))
        self.assertTrue(any("quote" in r for r in pub["check"]["reasons"]), pub["check"]["reasons"])
        self.assertFalse(self.public_file(self.SLUG).exists())

    def test_finalize_reruns_body_numbers_and_contact_checks(self):
        req = self.retamper(lambda gd: gd.update(who="任何人都能申請，名額 98765 名"), also_record=True)
        code, pub = self.finalize(req)
        self.assertEqual((code, pub["status"], pub["check"]["stage"]), (1, "failed", "mechanical"))
        self.assertTrue(any("數字" in r for r in pub["check"]["reasons"]), pub["check"]["reasons"])
        req = self.retamper(lambda gd: gd.update(pitfalls=gd["pitfalls"] + ["洽詢 test@example.com"]), also_record=True)
        code, pub = self.finalize(req)
        self.assertEqual((code, pub["status"], pub["check"]["stage"]), (1, "failed", "mechanical"))
        self.assertTrue(any("email" in r for r in pub["check"]["reasons"]), pub["check"]["reasons"])

    def test_finalize_reruns_thin_gate_on_tampered_guide(self):
        req = self.retamper(lambda gd: gd.update(steps=gd["steps"][:1]), also_record=True)
        code, pub = self.finalize(req)
        self.assertEqual((code, pub["status"], pub["check"]["stage"]), (1, "failed", "thin"))


class TestFixRound(Base):
    def bad_guide(self):
        bad = guide_json()
        bad["claims"][0]["quote"] = "每案最高補助新臺幣200萬元整"
        return bad

    def test_fix_then_passes_and_goes_on_to_checker(self):
        seen, checks = [], []
        def fixer(p, u, gd, detail, why):
            seen.append((gd, why))
            return guide_json()
        rec = self.build(writer=lambda p, u: self.bad_guide(), checker=lambda p, gd: checks.append(1) or all_supported())
        self.assertEqual(rec["check"]["stage"], "mechanical")        # 沒給 fixer＝不修正
        rec = g.build_record("grant:x:one", "https://example.gov.tw/a", fetch=lambda u: PAGE, writer=lambda p, u: self.bad_guide(),
                             checker=lambda p, gd: checks.append(1) or all_supported(), writer_model="w", checker_model="c",
                             cache_dir=self.dir / "cache", fixer=fixer)
        self.assertEqual(rec["status"], "published", rec["check"]["reasons"])
        self.assertEqual(len(checks), 1)
        self.assertEqual(len(seen), 1)
        self.assertTrue(any("quote 不在官方頁原文" in w for w in seen[0][1]))
        self.assertEqual(rec["check"]["fix"][0]["round"], 1)

    def test_fix_still_bad_fails_without_checker(self):
        calls = []
        rec = g.build_record("grant:x:one", "https://example.gov.tw/a", fetch=lambda u: PAGE, writer=lambda p, u: self.bad_guide(),
                             checker=must_not_call, writer_model="w", checker_model="c", cache_dir=self.dir / "cache",
                             fixer=lambda *a: calls.append(1) or self.bad_guide())
        self.assertEqual((rec["status"], rec["check"]["stage"], len(calls)), ("failed", "mechanical", 1))

    def test_fix_messages_list_each_failed_claim(self):
        gd = self.bad_guide()
        ok, detail, why = g.mechanical_check(gd, PAGE)
        msg = g.fix_messages(PAGE, "u", gd, detail, why)[1]["content"]
        self.assertIn("claims[0]", msg)
        self.assertNotIn("claims[1]", msg)
        self.assertIn("quote 不在官方頁原文", msg)

    def run_fake(self, rounds):
        os.environ.update({"DEEPSEEK_API_KEY": "sk-test-secret", "GUIDE_CHECKER": "anthropic:x", "ANTHROPIC_API_KEY": "sk-ant"})
        if rounds is not None:
            os.environ["GUIDE_FIX_ROUNDS"] = rounds
        g.list_deepseek_models = lambda key: {"deepseek-flash"}
        g.fetch_official = lambda url: PAGE
        calls = []
        def fake(spec, messages, max_tokens, timeout=0):
            if spec.startswith("anthropic"):
                calls.append("check")
                return json.dumps(all_supported()), 10, 10
            fixing = "機械核對沒過" in messages[1]["content"]
            calls.append("fix" if fixing else "write")
            return json.dumps(guide_json() if fixing else self.bad_guide()), 100, 100
        g.call_model = fake
        code, out, err = self.run_main(["run", "--ids", "grant:x:one"])
        return code, calls, json.loads((g.CACHE_DIR / "usage.json").read_text())

    def test_run_fixes_once_by_default_and_counts_usage(self):
        code, calls, usage = self.run_fake(None)
        self.assertEqual((code, calls), (0, ["write", "fix", "check"]))
        self.assertEqual(usage["days"][g.today()]["deepseek:deepseek-flash"]["calls"], 2)

    def test_fix_rounds_zero_disables_fix(self):
        code, calls, usage = self.run_fake("0")
        self.assertEqual((code, calls), (1, ["write"]))

    def test_bad_fix_rounds_is_config_error(self):
        os.environ.update({"DEEPSEEK_API_KEY": "k", "GUIDE_FIX_ROUNDS": "2"})
        g.list_deepseek_models = lambda key: {"deepseek-flash", "deepseek-v4-pro"}
        self.assertEqual(self.run_main(["run", "--ids", "grant:x:one"])[0], 2)

    def test_rerun_overwrites_previous_failed(self):
        g.save_record({"id": "grant:x:one", "slug": g.slug_of("grant:x:one"), "status": "failed", "guide": None,
                       "check": {"verdict": "fail", "stage": "mechanical", "reasons": ["x"]}, "disclaimer": g.DISCLAIMER})
        code, calls, usage = self.run_fake("0")             # run 不看舊檔，會重跑
        self.assertEqual(calls, ["write"])


class TestThinGate(Base):
    def test_thin_guide_blocked_before_mechanical_and_checker(self):
        thin = guide_json(who="官方頁未載明", value="官方頁未載明", deadline="官方頁未載明", steps=["看公告"],
                          claims=guide_json()["claims"][:3])
        rec = self.build(writer=lambda p, u: thin, checker=must_not_call)
        self.assertEqual((rec["status"], rec["check"]["stage"]), ("failed", "thin"))
        self.assertTrue(any("steps 只有 1 條" in r for r in rec["check"]["reasons"]))
        self.assertTrue(any("claims 只有 3 條" in r for r in rec["check"]["reasons"]))
        self.assertTrue(any("who／value／deadline" in r for r in rec["check"]["reasons"]))

    def test_each_threshold_alone(self):
        for over, key in ((dict(steps=["a", "b"]), "steps"), (dict(claims=guide_json()["claims"][:4]), "claims"),
                          (dict(who="未提及", value="官方頁未載明"), "who／value／deadline")):
            rec = self.build(writer=lambda p, u, o=over: guide_json(**o), checker=must_not_call)
            self.assertEqual(rec["check"]["stage"], "thin", over)
            self.assertTrue(any(key in r for r in rec["check"]["reasons"]))

    def test_two_of_three_fields_is_enough(self):
        rec = self.build(writer=lambda p, u: guide_json(deadline="官方頁未載明"))
        self.assertEqual(rec["status"], "published", rec["check"]["reasons"])

    def test_agent_mode_thin_writes_no_request(self):
        rec = g.build_record("grant:x:one", "https://example.gov.tw/a", fetch=lambda u: PAGE,
                             writer=lambda p, u: guide_json(steps=["a"]), checker=must_not_call, writer_model="w",
                             checker_model="agent", cache_dir=g.CACHE_DIR, agent_check=True)
        self.assertEqual(rec["check"]["stage"], "thin")
        self.assertFalse((g.CACHE_DIR / (g.slug_of("grant:x:one") + ".checkreq.json")).exists())

    def test_finalize_rechecks_thin_on_old_request(self):
        slug = g.slug_of("grant:x:one")
        rec = g.build_record("grant:x:one", "https://example.gov.tw/a", fetch=lambda u: PAGE, writer=lambda p, u: guide_json(),
                             checker=must_not_call, writer_model="w", checker_model="agent", cache_dir=g.CACHE_DIR, agent_check=True)
        rec["guide"] = guide_json(steps=["a"])                                   # 舊紀錄與舊題目檔是同一份太薄的 guide
        g.save_record(rec)
        req = g.write_checkreq(g.CACHE_DIR, slug, "https://example.gov.tw/a", rec["check"]["page_sha256"],
                               guide_json(steps=["a"]), "w")           # 舊題目檔：guide 太薄
        ans = {"page_sha256": req["page_sha256"], "guide_sha256": req["guide_sha256"],
               "claims": [{"i": i, "verdict": "supported", "reason": "ok"} for i in range(5)], "body_issues": []}
        p = self.dir / "ans.json"
        p.write_text(json.dumps(ans))
        code, out, err = self.run_main(["finalize", "--slug", slug, "--verdict", str(p), "--checker-name", "x"])
        pub = self.record(slug)
        self.assertEqual((code, pub["status"], pub["check"]["stage"]), (1, "failed", "thin"))


class TestCheckFix(Base):
    SLUG = g.slug_of("grant:x:one")

    def fix_fixture(self):
        """第一輪核對判 claim 1 unsupported；修正（換掉 claim 1）後完整重核。回傳 (records, 核對呼叫次數)。"""
        n = []
        def checker(p, gd):
            n.append(len(gd["claims"]))
            return self.verdicts.pop(0)
        return checker, n

    def run_build(self, checker, check_fixer):
        return g.build_record("grant:x:one", "https://example.gov.tw/a", fetch=lambda u: PAGE, writer=lambda p, u: guide_json(),
                              checker=checker, writer_model="w", checker_model="c", cache_dir=self.dir / "cache",
                              check_fixer=check_fixer)

    def bad_resp(self):
        r = all_supported()
        r["claims"][1] = {"i": 1, "verdict": "contradicted", "reason": "日期放錯欄"}
        return r

    def test_check_fail_fix_then_full_recheck_published(self):
        self.verdicts = [self.bad_resp(), all_supported()]
        checker, n = self.fix_fixture()
        seen = []
        def cf(p, u, gd, ai):
            seen.append(ai)
            return guide_json()
        rec = self.run_build(checker, cf)
        self.assertEqual(rec["status"], "published", rec["check"]["reasons"])
        self.assertEqual(n, [5, 5])                              # 第二次是完整重核，不是只核改過的條
        self.assertEqual(seen[0][1]["verdict"], "contradicted")
        self.assertEqual(rec["check"]["fix"][0]["kind"], "check")
        self.assertTrue(any("contradicted" in w for w in rec["check"]["fix"][0]["before"]))

    def test_recheck_still_fail_is_failed_and_only_one_fix(self):
        self.verdicts = [self.bad_resp(), self.bad_resp(), all_supported()]
        checker, n = self.fix_fixture()
        calls = []
        rec = self.run_build(checker, lambda *a: calls.append(1) or guide_json())
        self.assertEqual((rec["status"], rec["check"]["stage"], len(calls), len(n)), ("failed", "ai", 1, 2))

    def test_fix_that_becomes_thin_fails_at_thin(self):
        self.verdicts = [self.bad_resp(), all_supported()]
        checker, n = self.fix_fixture()
        rec = self.run_build(checker, lambda *a: guide_json(steps=["a"]))
        self.assertEqual((rec["check"]["stage"], len(n)), ("thin", 1))

    def test_no_check_fixer_means_no_fix(self):
        self.verdicts = [self.bad_resp()]
        checker, n = self.fix_fixture()
        rec = self.run_build(checker, None)
        self.assertEqual((rec["status"], len(n), "fix" in rec["check"]), ("failed", 1, False))

    def run_cli(self, rounds):
        os.environ.update({"DEEPSEEK_API_KEY": "sk-test-secret"})
        if rounds is not None:
            os.environ["GUIDE_CHECK_FIX_ROUNDS"] = rounds
        g.list_deepseek_models = lambda key: {"deepseek-flash", "deepseek-v4-pro"}
        g.fetch_official = lambda url: PAGE
        calls, verdicts = [], [self.bad_resp(), all_supported()]
        def fake(spec, messages, max_tokens, timeout=0):
            if spec.endswith("flash"):
                fixing = "事實核對者" in messages[1]["content"]
                calls.append("fix" if fixing else "write")
                return json.dumps(guide_json()), 100, 100
            calls.append("check")
            return json.dumps(verdicts.pop(0)), 100, 100
        g.call_model = fake
        code, out, err = self.run_main(["run", "--ids", "grant:x:one"])
        return code, calls, json.loads((g.CACHE_DIR / "usage.json").read_text())

    def test_run_default_fixes_once_and_counts_usage(self):
        code, calls, usage = self.run_cli(None)
        self.assertEqual((code, calls), (0, ["write", "check", "fix", "check"]))
        self.assertEqual(usage["days"][g.today()]["deepseek:deepseek-flash"]["calls"], 2)

    def test_check_fix_rounds_zero_disables(self):
        code, calls, usage = self.run_cli("0")
        self.assertEqual((code, calls), (1, ["write", "check"]))

    # ---- agent 模式：revise ----
    def agent_req(self):
        rec = g.build_record("grant:x:one", "https://example.gov.tw/a", fetch=lambda u: PAGE, writer=lambda p, u: guide_json(),
                             checker=must_not_call, writer_model="deepseek:deepseek-flash", checker_model="agent",
                             cache_dir=g.CACHE_DIR, agent_check=True)
        g.save_record(rec)
        return json.loads((g.CACHE_DIR / (self.SLUG + ".checkreq.json")).read_text())

    def answer(self, req, bad=None, **over):
        rows = [{"i": c["index"], "verdict": "supported", "reason": "ok"} for c in req["claims"]]
        if bad is not None:
            rows[bad] = {"i": bad, "verdict": "unsupported", "reason": "找不到"}
        ans = {"page_sha256": req["page_sha256"], "guide_sha256": req["guide_sha256"], "claims": rows, "body_issues": []}
        ans.update(over)
        p = self.dir / "ans.json"
        p.write_text(json.dumps(ans))
        return self.run_main(["finalize", "--slug", self.SLUG, "--verdict", str(p), "--checker-name", "agent-x"])

    def pub(self):
        return self.record(self.SLUG)

    def setup_revise(self, new_guide):
        os.environ["DEEPSEEK_API_KEY"] = "sk-test-secret"
        g.list_deepseek_models = lambda key: {"deepseek-flash"}
        self.prompts = []
        def fake(spec, messages, max_tokens, timeout=0):
            self.prompts.append(messages[1]["content"])
            return json.dumps(new_guide), 100, 100
        g.call_model = fake

    def test_revise_regenerates_round2_then_finalize_published(self):
        req = self.agent_req()
        self.assertEqual(self.answer(req, bad=1)[0], 1)
        self.assertEqual(self.pub()["check"]["answer_valid"], True)
        self.setup_revise(guide_json(deadline="自民國 115 年 12 月 1 日起至 116 年 1 月 15 日止（已修正）"))
        code, out, err = self.run_main(["revise", "--slug", self.SLUG])
        self.assertEqual(code, 0, err)
        self.assertIn("claims[1]", self.prompts[0])
        p = self.pub()
        self.assertEqual((p["status"], p["check"]["round"]), ("awaiting_check", 2))
        req2 = json.loads((g.CACHE_DIR / (self.SLUG + ".checkreq.json")).read_text())
        self.assertEqual(req2["round"], 2)
        self.assertNotEqual(req2["guide_sha256"], req["guide_sha256"])
        self.assertEqual(p["check"]["fix"][0]["kind"], "check")
        self.assertEqual(self.answer(req2)[0], 0)
        self.assertEqual(self.pub()["status"], "published")
        usage = json.loads((g.CACHE_DIR / "usage.json").read_text())
        self.assertEqual(usage["days"][g.today()]["deepseek:deepseek-flash"]["calls"], 1)

    def test_round2_fail_is_final_no_revise_no_refinalize(self):
        req = self.agent_req()
        self.answer(req, bad=0)
        self.setup_revise(guide_json(deadline="自民國 115 年 12 月 1 日起至 116 年 1 月 15 日止（改）"))
        self.assertEqual(self.run_main(["revise", "--slug", self.SLUG])[0], 0)
        req2 = json.loads((g.CACHE_DIR / (self.SLUG + ".checkreq.json")).read_text())
        self.assertEqual(self.answer(req2, bad=2)[0], 1)
        self.assertEqual(self.pub()["status"], "failed")
        n = len(self.prompts)
        self.assertEqual(self.run_main(["revise", "--slug", self.SLUG])[0], 2)
        self.assertEqual(self.answer(req2)[0], 2)               # 也不能換一份答卷重交
        self.assertEqual((self.pub()["status"], len(self.prompts)), ("failed", n))

    def test_revise_refused_for_published_and_invalid_answer_and_zero_rounds(self):
        req = self.agent_req()
        self.setup_revise(guide_json())
        self.assertEqual(self.run_main(["revise", "--slug", self.SLUG])[0], 2)     # awaiting_check：還沒收卷
        self.assertEqual(self.answer(req, page_sha256="0" * 64)[0], 1)              # 答卷壞掉：重交，不是 revise
        self.assertEqual(self.run_main(["revise", "--slug", self.SLUG])[0], 2)
        self.assertEqual(self.answer(req)[0], 0)
        self.assertEqual(self.pub()["status"], "published")
        self.assertEqual(self.run_main(["revise", "--slug", self.SLUG])[0], 2)
        req = self.agent_req()
        self.answer(req, bad=0)
        os.environ["GUIDE_CHECK_FIX_ROUNDS"] = "0"
        self.assertEqual(self.run_main(["revise", "--slug", self.SLUG])[0], 2)
        self.assertEqual(self.prompts, [])

    def test_revise_thin_result_is_failed(self):
        req = self.agent_req()
        self.answer(req, bad=0)
        self.setup_revise(guide_json(steps=["a"]))
        self.assertEqual(self.run_main(["revise", "--slug", self.SLUG])[0], 1)
        self.assertEqual((self.pub()["status"], self.pub()["check"]["stage"]), ("failed", "thin"))
        self.assertEqual(self.run_main(["revise", "--slug", self.SLUG])[0], 2)


class TestPublicSplit(Base):
    """guides/ 會推上公開 repo：只放 published 的公開版（不含核對者理由）；其餘狀態與完整紀錄只在 .cache/guides/records/。"""
    SLUG = g.slug_of("grant:x:one")
    SECRET = "SECRET核對者理由含官方頁原文片段"

    def judged(self, bad=None):
        r = all_supported()
        for c in r["claims"]:
            c["reason"] = self.SECRET
        if bad is not None:
            r["claims"][bad] = {"i": bad, "verdict": "unsupported", "reason": self.SECRET}
        return r

    def test_public_file_has_no_reasons_ai_or_details(self):
        rec = self.build(checker=lambda p, gd: self.judged())
        self.assertEqual(rec["status"], "published")
        g.save_record(rec)
        text = self.public_file(self.SLUG).read_text()
        pub = json.loads(text)
        self.assertNotIn("reason", text)                      # 鍵名 reason／reasons 與值都不能出現
        self.assertNotIn(self.SECRET, text)
        self.assertEqual(set(pub), {"id", "slug", "status", "guide", "check", "disclaimer"})
        self.assertEqual(set(pub["check"]), {"verdict", "checked_at", "writer_model", "checker_model", "official_url", "page_sha256"})
        for k in ("ai", "reasons", "mechanical", "fix", "stage", "answer_valid"):
            self.assertNotIn(k, pub["check"])
        for c in pub["guide"]["claims"]:
            self.assertEqual(set(c), {"text", "verdict"})
        self.assertNotIn('"quote"', text)
        full = self.record(self.SLUG)                         # 完整紀錄留在 .cache
        self.assertEqual(full["check"]["ai"][0]["reason"], self.SECRET)
        self.assertTrue(full["check"]["mechanical"])

    def test_public_record_is_idempotent_and_published_only(self):
        rec = self.build(checker=lambda p, gd: self.judged())
        pub = g.public_record(rec)
        self.assertEqual(g.public_record(pub), pub)           # 已是公開版再剝一次不變（verdict 不會掉）
        self.assertEqual([c["verdict"] for c in pub["guide"]["claims"]], ["supported"] * 5)
        rec["status"] = "failed"
        with self.assertRaises(ValueError):
            g.public_record(rec)

    def test_failed_and_awaiting_not_written_to_guides(self):
        rec = self.build(checker=lambda p, gd: self.judged(bad=1))
        self.assertEqual((rec["status"], rec["check"]["stage"]), ("failed", "ai"))
        g.save_record(rec)
        self.assertFalse(self.public_file(self.SLUG).exists())
        full = self.record(self.SLUG)
        self.assertEqual(full["status"], "failed")
        self.assertTrue(any("unsupported" in r for r in full["check"]["reasons"]))
        thin = self.build(writer=lambda p, u: guide_json(steps=["a"]), checker=must_not_call)
        g.save_record(thin)
        self.assertFalse(self.public_file(self.SLUG).exists())
        self.assertEqual(self.record(self.SLUG)["check"]["stage"], "thin")
        self.assertFalse(list(g.GUIDES_DIR.glob("*.json")) if g.GUIDES_DIR.exists() else [])

    def test_rerun_that_fails_unpublishes_the_old_public_file(self):
        g.save_record(self.build(checker=lambda p, gd: self.judged()))
        self.assertTrue(self.public_file(self.SLUG).exists())
        g.save_record(self.build(checker=lambda p, gd: self.judged(bad=0)))
        self.assertFalse(self.public_file(self.SLUG).exists())
        self.assertEqual(self.record(self.SLUG)["status"], "failed")

    def test_state_falls_back_to_public_file_without_cache(self):
        rec = self.build(checker=lambda p, gd: self.judged())
        g.save_record(rec)
        (g.records_dir() / (self.SLUG + ".json")).unlink()    # 剛 clone：沒有 .cache
        self.assertEqual(g.load_record(self.SLUG)["status"], "published")
        p = self.dir / "ans.json"
        p.write_text("{}")
        (g.CACHE_DIR / (self.SLUG + ".checkreq.json")).write_text(json.dumps({"slug": self.SLUG, "guide": guide_json()}))
        code, out, err = self.run_main(["finalize", "--slug", self.SLUG, "--verdict", str(p), "--checker-name", "x"])
        self.assertEqual(code, 2)                             # 已 published，不覆寫
        self.assertIn("published", err)
        self.assertTrue(self.public_file(self.SLUG).exists())


class FakeResp:
    def __init__(self, obj):
        self.raw = json.dumps(obj).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.raw


class TestCallModel(Base):
    """call_model 本身（組請求、解析回覆、錯誤處理、遮金鑰）：換掉 urlopen，不連網。"""

    def fake_urlopen(self, reply=None, err=None):
        self.reqs = []

        def urlopen(req, timeout=0):
            self.reqs.append(req)
            if err:
                raise err
            return FakeResp(reply)
        g.urllib.request.urlopen = urlopen

    def test_deepseek_request_and_parse(self):
        os.environ["DEEPSEEK_API_KEY"] = "sk-test-secret"
        self.fake_urlopen({"choices": [{"message": {"content": "{\"a\":1}"}}], "usage": {"prompt_tokens": 12, "completion_tokens": 3}})
        text, tin, tout = REAL_CALL("deepseek:deepseek-flash", [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}], 99)
        self.assertEqual((text, tin, tout), ("{\"a\":1}", 12, 3))
        req = self.reqs[0]
        body = json.loads(req.data)
        self.assertEqual(body["model"], "deepseek-flash")
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertEqual(body["max_tokens"], 99)
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(req.get_header("Authorization"), "Bearer sk-test-secret")
        self.assertTrue(req.full_url.startswith("https://api.deepseek.com/"))

    def test_anthropic_request_and_parse(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test"
        self.fake_urlopen({"content": [{"type": "text", "text": "{\"b\":2}"}], "usage": {"input_tokens": 20, "output_tokens": 5}})
        text, tin, tout = REAL_CALL("anthropic:some-model", [{"role": "system", "content": "SYS"}, {"role": "user", "content": "u"}], 77)
        self.assertEqual((text, tin, tout), ("{\"b\":2}", 20, 5))
        req = self.reqs[0]
        body = json.loads(req.data)
        self.assertEqual(req.get_header("X-api-key"), "sk-ant-test")
        self.assertEqual(req.get_header("Anthropic-version"), g.ANTHROPIC_VERSION)
        self.assertEqual(body["system"], "SYS")
        self.assertEqual([m["role"] for m in body["messages"]], ["user"])
        self.assertEqual((body["model"], body["max_tokens"]), ("some-model", 77))
        self.assertTrue(req.full_url.startswith("https://api.anthropic.com/"))

    def test_anthropic_key_only_from_env(self):
        with self.assertRaises(g.ConfigError):               # 沒有環境變數就是沒有，不會去讀任何檔案
            REAL_CALL("anthropic:some-model", [{"role": "user", "content": "u"}], 10)

    def test_401_is_fatal_and_run_exits_3_without_leaking_key(self):
        os.environ["DEEPSEEK_API_KEY"] = "sk-test-secret"
        g.list_deepseek_models = lambda key: {"deepseek-flash", "deepseek-v4-pro"}
        g.fetch_official = lambda url: PAGE
        g.call_model = REAL_CALL
        self.fake_urlopen(err=g.urllib.error.HTTPError("https://api.deepseek.com/chat/completions", 401, "Unauthorized", {},
                                                       io.BytesIO(b'{"error":"bad key sk-test-secret"}')))
        code, out, err = self.run_main(["run", "--ids", "grant:x:one"])
        self.assertEqual(code, 3)
        self.assertEqual(len(self.reqs), 1)                  # Fatal 不重試
        self.assertNotIn("sk-test-secret", out + err)
        self.assertFalse(list(g.GUIDES_DIR.glob("*.json")))   # 沒有寫出任何懶人包

    def test_http_500_error_message_redacted(self):
        os.environ["DEEPSEEK_API_KEY"] = "sk-test-secret"
        self.fake_urlopen(err=g.urllib.error.HTTPError("u", 500, "x", {}, io.BytesIO(b"oops sk-test-secret oops")))
        with self.assertRaises(g.ModelError) as cm:
            REAL_CALL("deepseek:deepseek-flash", [{"role": "user", "content": "u"}], 10)
        self.assertNotIn("sk-test-secret", str(cm.exception))
        self.assertIn("500", str(cm.exception))

    def test_list_models(self):
        self.fake_urlopen({"data": [{"id": "deepseek-flash"}, {"id": "deepseek-v4-pro"}]})
        self.assertEqual(self.saved[7]("sk-test"), {"deepseek-flash", "deepseek-v4-pro"})


if __name__ == "__main__":
    unittest.main(verbosity=1)
