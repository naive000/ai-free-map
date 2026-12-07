# AI 免費資源地圖

[English](README.md) | **繁體中文**

**線上唯讀版：https://naive000.github.io/ai-free-map/** ——每天抓完資料後自動更新；在上面的收下／略過只存在你的瀏覽器。

每天自動彙整「**可以白拿的 AI 資源**」：免費 LLM API 額度、黑客松、新創雲端方案、AI 工具折扣、補助與就業、中國平台簽到積分——從 30 個上游來源合併去重，在本機的小型儀表板瀏覽與人工覆核。

- 6 個分類、**約 1,700 筆有效項目**，GitHub Actions 每天台灣時間 07:30 更新
- **自上次造訪以來的變化**：新出現、從來源消失、7 天內截止
- **AI 動態**：OpenRouter 新模型／免費上下架／降價、Anthropic 與 OpenAI 官方公告、Hugging Face 熱門、Hacker News、大廠新創方案頁變動
- **人工覆核**（有效／待確認／資訊過時／失效）寫進 `review.json` 並自動 commit

> 本專案只彙整與連結，條件以各官方頁面為準；不做自動領取。

## 分類

| 分類 | 內容 | 有效筆數 |
|---|---|---|
| `credit` 額度 | 免費 LLM API 額度、免費方案 | 502 |
| `startup` 新創雲端 | 新創雲端／AI 額度方案 | 743 |
| `hackathon` 比賽 | 黑客松、AI 競賽與賞金（線上、限地區、線下；含中國比賽平台與 Zindi） | 171 |
| `deal` 折扣 | 付費 AI 工具折扣 | 25 |
| `checkin` 中國平台積分 | 中國 AI 平台每日簽到額度 | 87 |
| `grant` 補助與就業 | 補助、政府培訓課程與 AI 職缺（美國 Grants.gov、NSF；台灣 SBIR、數位產業署、TTMS、台灣就業通、Yourator；中國官方公告；歐盟 EU Funding & Tenders、英國 Innovate UK、NLnet；日本 NEDO、韓國 K-Startup） | 175 |

只限學生的方案有收錄但預設隱藏（在 ⚙ 偏好打開）；只限教師、K-12 的方案不收。

## 使用

```bash
pip install -r requirements.txt
python3 fetch.py            # 抓所有來源 → data/data.json
python3 signals.py          # AI 動態 → data/signals.json
./run.sh                    # 起 server（127.0.0.1:7808，閒置 15 分鐘自動結束）
```

資料每天已自動 commit，clone 下來直接 `./run.sh` 也可以。
Windows：把 `tools/start-ai-intel.vbs` 複製到桌面，雙擊即可（會先起 WSL 裡的 server 再開瀏覽器）。

### 儀表板檢視

| 檢視 | 用途 |
|---|---|
| 今天 | 自上次造訪以來的新出現／消失、即將截止、我收下且快到期 |
| 問一句 | 打一句話（例如「獎金超過 10k 的線上黑客松」），拆成篩選條件，答案先講結論 |
| AI 動態 | 每日 AI 新聞與模型變動 |
| 卡片 | 依分類瀏覽，可搜尋、篩地區、線上／線下、免信用卡、tags、排序 |
| 分流收件匣 | 收下／略過／明天再看／已領取，可全鍵盤操作（分流決定只留本機，不推） |
| 供應商名錄 | 依供應商分組看全部項目 |

## 資料

| 檔案 | 內容 |
|---|---|
| `data/data.json` | 合併後的資料（schema 見 `schema.json`） |
| `data/signals.json` | AI 動態 |
| `data/history/YYYY-MM-DD.json` | 當日新增／消失的 id |
| `data/run.json` | 上次執行各來源的狀態 |
| `data/sources/*.json` | 各來源上一份原始輸出（來源失敗時沿用） |
| `review.json` | 人工覆核（公開，別寫私人資訊） |

主要欄位：`category`、`provider`、`title`、`value`、`claim_deadline`（領取／報名截止日）、`validity`（額度有效期）、`region`、`requires_card`、`tags`、`sources[]`（各來源的說法）、`review`、`first_seen_at`、`status`。

## 結構

| 路徑 | 用途 |
|---|---|
| `fetch.py` | 每日入口：跑所有轉接器 → 合併 → 寫 `data/` |
| `fetch/sources/*.py` | 各來源轉接器，輸出統一 schema |
| `merge.py` | 供應商正規化、去重、沿用舊 id、標記消失、套覆核 |
| `aliases.yaml` / `tags.yaml` | 供應商別名、tags 同義詞 |
| `signals.py` / `fetch/signals/` | AI 動態管線 |
| `scripts/validate.py` | schema 驗證、資料品質硬斷言、品質警告 |
| `server.py` / `web/` | 本機 server（只用 Python 標準庫）與頁面 |
| `PRODUCT.md` | 產品定位：給誰用、本機版與網站版、版本範圍 |
| `SPEC.md` | 設計規格與決策 |

## 資料來源與授權

| 來源 | 內容 | 授權 | 我們放的內容 |
|---|---|---|---|
| [luongnv89/freetokens](https://github.com/luongnv89/freetokens) | 免費額度、新創方案、折扣 | MIT | 可放摘要 |
| [aifree.dev](https://aifree.dev) | 免費額度、新創方案 | CC BY 4.0 | 可放摘要 |
| [sourcey/startup-credits](https://github.com/sourcey/startup-credits) | 新創方案 | MIT | 可放摘要 |
| [nejib1/Free-LLM](https://github.com/nejib1/Free-LLM) | 免費 LLM API | MIT | 可放摘要 |
| [mnfst/awesome-free-llm-apis](https://github.com/mnfst/awesome-free-llm-apis) | 永久免費 LLM API | CC0 | 可放摘要 |
| [precis1onz/tokenation](https://github.com/precis1onz/tokenation) | AA 評分 | MIT | 可放摘要 |
| [Devpost](https://devpost.com/hackathons) | 國際黑客松 | 未載明 | 自寫摘要 |
| [haiying-ai/ai-freebie-radar](https://github.com/haiying-ai/ai-freebie-radar) | 中國平台簽到積分 | MIT | 可放摘要 |
| [Superteam Earn](https://superteam.fun/earn) | AI 賞金 | 未載明 | 自寫摘要 |
| [Grants.gov](https://www.grants.gov) | 美國聯邦補助（只收 AI 相關） | 美國政府公開資料 | 可放摘要 |
| [NSF](https://www.nsf.gov/funding) | NSF 計畫公告 | 美國政府公開資料 | 可放摘要 |
| [獎金獵人 Bhuntr](https://bhuntr.com) | 台灣 AI 比賽 | 未載明 | 自寫摘要 |
| [KKTIX](https://kktix.com) | 台灣 AI 活動與比賽 | 未載明 | 自寫摘要 |
| [SBIR](https://www.sbir.org.tw) | 台灣小型企業創新研發補助 | 未載明 | 自寫摘要 |
| [數位產業署 ADI](https://moda.gov.tw/ADI/) | 台灣數位產業補助 | CC0 | 可放摘要 |
| [國科會 NSTC](https://www.nstc.gov.tw) | 台灣國科會補助 | 非商業用途 | 只放名稱、日期、連結 |
| [產業發展署 IDA](https://www.ida.gov.tw) | 台灣產業發展署補助 | 非商業用途 | 只放名稱、日期、連結 |
| [青年職訓資源網 TTMS](https://ttms.etraining.gov.tw) | 勞動部 AI 培訓課程 | 政府網站資料開放宣告 | 可放摘要 |
| [台灣就業通](https://www.taiwanjobs.gov.tw) | 台灣公立就業職缺，以台北市為主（AI 相關） | 政府資料開放授權條款-第1版 | 可放摘要 |
| [Yourator](https://www.yourator.co) | 台灣新創職缺（AI 相關） | 著作權屬平台 | 只放名稱、日期、連結 |
| [魔搭 ModelScope 比賽](https://modelscope.cn/competition) | 中國 AI 比賽 | 未載明 | 自寫摘要 |
| [天池 Tianchi](https://tianchi.aliyun.com/competition) | 中國 AI 比賽（阿里雲） | 未載明 | 自寫摘要 |
| [百度 AI Studio 比賽](https://aistudio.baidu.com/competition) | 中國 AI 比賽 | 未載明 | 自寫摘要 |
| 中國補助與扶持（官方公告＋人工清單） | 中國 AI 補助與扶持計畫 | 未載明 | 自寫摘要 |
| [EU Funding & Tenders Portal](https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/home) | 歐盟補助徵件（AI 相關） | CC BY 4.0 | 可放摘要 |
| [Innovate UK Business Connect](https://iuk-business-connect.org.uk) | 英國創新補助（AI 相關） | 未載明 | 自寫摘要 |
| [NLnet Foundation](https://nlnet.nl) | 開源／開放網路技術補助 | 未載明 | 自寫摘要 |
| [NEDO](https://www.nedo.go.jp) | 日本研發公募（AI 相關） | 需標示出處；商業轉載須先聯絡 NEDO | 自寫摘要 |
| [K-Startup](https://www.k-startup.go.kr) | 韓國創業支援公告（AI 相關） | 未載明 | 自寫摘要 |
| [Zindi](https://zindi.africa) | 有獎金的 AI 競賽（以非洲為主、全球可參加） | 未載明 | 自寫摘要 |

AI 動態：[OpenRouter](https://openrouter.ai) 模型 API、Anthropic 與 OpenAI 官方公告、[Olshansk/rss-feeds](https://github.com/Olshansk/rss-feeds)、Hugging Face 熱門、Hacker News。

## 授權

程式碼以 [MIT License](LICENSE) 釋出。
`data/` 裡彙整的資料來自上列各來源，仍依各來源自己的授權與條款（例如 aifree.dev 的資料為 CC BY 4.0）。授權只允許連結的來源只顯示名稱、日期與連結；沒載明授權的來源只放我們自己寫的簡短摘要。
