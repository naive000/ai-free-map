# AI 免費資源地圖

[English](README.md) | **繁體中文**

**線上唯讀版：https://naive000.github.io/ai-free-map/** ——每天抓完資料後自動更新；在上面的收下／略過只存在你的瀏覽器。

每天自動彙整「**可以白拿的 AI 資源**」：免費 LLM API 額度、黑客松、新創雲端方案、AI 工具折扣、補助與就業、中國平台簽到積分——從 11 個上游來源合併去重，在本機的小型儀表板瀏覽與人工覆核。

- 6 個分類、**約 1,700 筆有效項目**，GitHub Actions 每天台灣時間 07:30 更新
- **自上次造訪以來的變化**：新出現、從來源消失、7 天內截止
- **AI 動態**：OpenRouter 新模型／免費上下架／降價、Anthropic 與 OpenAI 官方公告、Hugging Face 熱門、Hacker News、大廠新創方案頁變動
- **人工覆核**（有效／待確認／資訊過時／失效）寫進 `review.json` 並自動 commit

> 本專案只彙整與連結，條件以各官方頁面為準；不做自動領取。

## 分類

| 分類 | 內容 | 有效筆數 |
|---|---|---|
| `credit` 額度 | 免費 LLM API 額度、免費方案 | 441 |
| `startup` 新創雲端 | 新創雲端／AI 額度方案 | 742 |
| `hackathon` 比賽 | 黑客松與 AI 賞金（線上、限地區、線下） | 275 |
| `deal` 折扣 | 付費 AI 工具折扣 | 152 |
| `checkin` 中國平台積分 | 中國 AI 平台每日簽到額度 | 75 |
| `grant` 補助與就業 | AI 相關政府補助（Grants.gov、NSF） | 9 |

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

| 來源 | 內容 |
|---|---|
| [luongnv89/freetokens](https://github.com/luongnv89/freetokens) | 免費額度、新創方案、折扣 |
| [aifree.dev](https://aifree.dev)（CC BY 4.0） | 免費額度、新創方案 |
| [sourcey/startup-credits](https://github.com/sourcey/startup-credits) | 新創方案 |
| [nejib1/Free-LLM](https://github.com/nejib1/Free-LLM) | 免費 LLM API |
| [mnfst/awesome-free-llm-apis](https://github.com/mnfst/awesome-free-llm-apis) | 永久免費 LLM API |
| [precis1onz/tokenation](https://github.com/precis1onz/tokenation) | AA 評分 |
| [SEPURI-SAI-KRISHNA/Hackathon-Radar](https://github.com/SEPURI-SAI-KRISHNA/Hackathon-Radar) | 黑客松（備援：Devpost API） |
| [haiying-ai/ai-freebie-radar](https://github.com/haiying-ai/ai-freebie-radar) | 中國平台簽到積分 |
| [Superteam Earn](https://superteam.fun/earn) | AI 賞金 |
| [Grants.gov](https://www.grants.gov) | 美國聯邦補助（只收 AI 相關） |
| [NSF](https://www.nsf.gov/funding) | NSF 計畫公告 |

AI 動態：[OpenRouter](https://openrouter.ai) 模型 API、Anthropic 與 OpenAI 官方公告、[Olshansk/rss-feeds](https://github.com/Olshansk/rss-feeds)、Hugging Face 熱門、Hacker News。

## 授權

程式碼以 [MIT License](LICENSE) 釋出。
`data/` 裡彙整的資料來自上列各來源，仍依各來源自己的授權與條款（例如 aifree.dev 的資料為 CC BY 4.0）。
