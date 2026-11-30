# AI 情報儀表板

每天自動彙整「可以白拿的 AI 資源」：免費 LLM 額度、黑客松、新創雲端方案、AI 工具折扣、中國平台簽到積分。
資料由 GitHub Actions 每日抓取（台灣時間 07:30），在本機用一個小 server 瀏覽與人工覆核。

- 8 個上游來源（見下表），合併去重後約 1,900 筆
- 每天的「新增／消失／7 天內截止」
- 人工覆核（有效／待確認／資訊過時／失效）寫進 `review.json` 並自動 commit

> 本專案只彙整與連結，條件以各官方頁面為準；不做自動領取。

## 使用

```bash
pip install -r requirements.txt
python3 fetch.py            # 抓資料 → data/data.json
./run.sh                    # 起 server（127.0.0.1:7808，閒置 15 分鐘自動結束）
```

Windows：把 `tools/start-ai-intel.vbs` 複製到桌面，雙擊即可（會先起 WSL 裡的 server 再開瀏覽器）。

## 結構

| 路徑 | 用途 |
|---|---|
| `fetch.py` | 每日入口：跑所有轉接器 → 合併 → 寫 `data/` |
| `fetch/sources/*.py` | 各來源轉接器，輸出統一 schema |
| `merge.py` | 供應商正規化、去重、沿用舊 id、標記消失、套覆核 |
| `aliases.yaml` | 供應商別名表（去重用） |
| `schema.json` / `scripts/validate.py` | data.json 的 schema 與驗證 |
| `server.py` / `web/` | 本機 server 與頁面 |
| `review.json` | 人工覆核（公開，別寫私人資訊） |
| `data/data.json` | 合併後的資料 |
| `data/sources/*.json` | 各來源上一份原始輸出（來源失敗時沿用） |
| `data/history/YYYY-MM-DD.json` | 當日新增／消失的 id |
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
