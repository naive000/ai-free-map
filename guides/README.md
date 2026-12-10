# 懶人包

針對「台灣拿得到＋價值高」的單一機會（補助、比賽、新創方案、培訓），寫一份中文申請懶人包。A 模型寫、B 模型對照官方頁核對，核對不過不上架。

**這個資料夾會推上公開 repo，所以只放已上架（published）的公開版。** 沒過核對（failed）、還在等核對（awaiting_check）的完整紀錄，以及核對者的判斷說明（常夾官方頁原文），一律只存在本機 `.cache/guides/records/<slug>.json`（已 gitignore）。

## 流程

```
python3 scripts/guides.py select [--limit 30]              # 列候選，不呼叫 AI
python3 scripts/guides.py run --dry-run --ids <id,...>     # 只抓官方頁、估 token 與花費
python3 scripts/guides.py run [--ids <id,...>] [--max 5]   # 沒給 --ids 就讀 guides/queue.json
python3 scripts/guides.py run --checker agent ...          # 核對改由外部子代理做：只出題，不呼叫核對模型
python3 scripts/guides.py finalize --slug <slug> --verdict <答卷.json> --checker-name "<名稱>"   # 收卷
```

每個項目：抓官方頁（項目 url，或 queue.json 的 `official_url`）→ 寫手只根據官方頁文字寫 JSON → 機械核對（每條 claim 的 quote 要逐字出現在官方頁；claim 的數字要出現在 quote；正文的數字要出現在官方頁；不可含電話或 email）→ 核對模型逐條判 supported／unsupported／contradicted，並檢查正文有沒有官方頁沒寫的具體事實 → 全過才 `published`，任何一關沒過整份 `failed`（完整紀錄存 `.cache/guides/records/`，失敗原因在那份紀錄的 check 裡；不進本資料夾）。機械核對沒過就不呼叫核對模型。

## 內容門檻（thin gate）

寫手產出後、機械核對前先檢查內容夠不夠厚（例如官方頁只是公告殼、細節在 PDF 的，寫手會全寫「官方頁未載明」，這種不該上架）：who／value／deadline 三欄至少 2 欄不是「未載明」「未提及」等字樣；steps ≥ 3；claims ≥ 5。門檻值是 `guides.py` 的常數 `THIN_MIN_FIELDS／THIN_MIN_STEPS／THIN_MIN_CLAIMS`。不過就 `failed`、`check.stage = "thin"`，不出題、不呼叫核對模型。`finalize` 也會再檢查一次（防舊題目檔）。

## 依核對結果修正（最多 1 次）

核對判 fail 時（`GUIDE_CHECK_FIX_ROUNDS`，預設 1，0 關閉；修正呼叫計入用量與花費上限）：

- 一般模式：把 unsupported／contradicted 的 claim 與 `body_issues`（含原因）回給寫手，請它依官方頁改正或刪除；改完重跑內容門檻＋完整機械核對＋核對模型**完整**重核（不是只核改過的條）。第二次仍 fail 就 `failed`。
- agent 模式：`finalize` 判 fail 後，`python3 scripts/guides.py revise --slug <slug>` 讀核對結果與 `.cache` 題目檔請寫手修正，過了門檻與機械核對就重新出題（新的 `guide_sha256`，題目檔 `round` = 2，status `awaiting_check`），再照原流程 `finalize`。只有「核對者真的逐條判了、結果不過」的 round 1 收卷能 revise；答卷本身壞掉（hash 不符、缺條、格式錯）請修答卷重交 `finalize`。round 2 收卷 fail 就是最終 `failed`，不能再 revise、也不能重交（fail closed）；published 的也拒絕。
- 本機紀錄（`.cache/guides/records/`）的 `check.fix[]` 記錄每輪：`kind`（mechanical｜check）、`round`、`before`（修正前的原因）、`error`（修正呼叫失敗時）。公開版不含這些。

## 機械核對的一次修正機會

機械核對沒過（quote 太短、claim 的數字不在 quote、quote 不在原文等）時，寫手 temperature 0，原樣重跑只會得到同樣結果，所以 `run` 會把失敗的 claim 與原因逐條列出、連同原本的 JSON 回給寫手，請它只修正那些地方（換成官方頁中更長、逐字、含該數字的片段，或刪掉該 claim 與正文對應的具體事實），再做完整機械核對；第二次仍沒過就 `failed`。最多 1 次，`GUIDE_FIX_ROUNDS=0` 關閉；修正呼叫算寫手用量，計入 `.cache/guides/usage.json` 與 `GUIDE_RUN_USD` 上限。有修正時 `check.fix` 記 `rounds` 與修正前的原因。

重跑先前 `failed` 的項目：`run --ids <id>` 本來就會重新抓頁、重寫並覆寫 `.cache/guides/records/<slug>.json`，不需另外清除。注意已 published 的重跑也會被覆寫：重跑結果沒過核對的話，`guides/<slug>.json`（公開版）會被移掉，不會繼續掛著舊內容。

## 由 Claude Code 子代理核對（agent 模式）

沒有核對模型的 API 金鑰時，用 `GUIDE_CHECKER=agent`（或 `run --checker agent`）把核對拆成「出題→外部填答→收卷」：

1. `run`：寫手產出＋機械核對通過後，不呼叫核對模型，寫出題目檔 `.cache/guides/<slug>.checkreq.json`，並把 `.cache/guides/records/<slug>.json` 的 `status` 設為 `awaiting_check`（不是 published，也不寫進本資料夾）。題目檔有：`slug`、`official_url`、`page_sha256`、`page_text_path`（官方頁文字檔 `.cache/guides/<slug>.txt`）、`guide`（全文，含 quote）、`guide_sha256`（guide 正規化 JSON 的 sha256）、`claims`（`index`、`text`、`quote`）、`answer_format`（答卷格式）、`instructions`（給核對者的完整指示，與 AI 核對同標準）。
2. 外部核對者（主 session 派出的子代理）讀題目檔與官方頁文字，回一份答卷 JSON：`{"page_sha256", "guide_sha256", "claims":[{"i","verdict","說明"}], "body_issues":[{"field","text","說明"}]}`（逐條判斷的說明欄名稱見題目檔的 `answer_format`），hash 原樣抄題目檔。
3. `finalize` 嚴格驗證（fail closed）：兩個 hash 都要與題目檔一致、每個 claim index 都要有且只有一個 verdict（supported｜unsupported｜contradicted）；格式不對、缺條、hash 不符一律 `failed`。`finalize` 還會：(a) 讀 `.cache/guides/<slug>.txt` 官方頁快取文字，讀不到就 `failed`（不能略過 hash 檢查）；(b) 要求題目檔的 `guide` 與 `.cache/guides/records/<slug>.json` 記錄的 `guide` 完全相同（比對 `guide_sha256`；`page_sha256`、`official_url`、`round` 也要與紀錄一致），失敗的收卷不會把題目檔的內容寫進紀錄（不能靠先失敗一次再重交繞過），並對這份 `guide` 重跑完整內容門檻與機械核對（逐字引文、數字、聯絡資訊），任何一項不過都 `failed`。全部 supported 且 `body_issues` 為空才 `published`。`check.checker_model` 記 `--checker-name`，`check.checked_at` 是台灣日期。只有 `awaiting_check`（或先前 finalize 失敗的）才能收卷，已 published 的不覆寫。狀態從 `.cache/guides/records/<slug>.json` 讀；沒有 `.cache`（剛 clone）時退回讀本資料夾的公開版（那只會是 published，所以一樣不覆寫）。

## 檔案

累計用量（花費是內部營運資訊）不放在這個會公開的資料夾，記在本機 `.cache/guides/usage.json`（`days[日期][provider:model]` 的 calls、prompt_tokens、completion_tokens、usd 估算；`.cache/` 已 gitignore）。

| 檔案 | 內容 |
|---|---|
| `queue.json` | 要處理的項目：`items[]` 每筆 `id`（必填）、`official_url`（選填） |
| `<slug>.json` | 一份已上架的懶人包公開版（slug＝sha1(id)[:12]，和該項目的分享頁 slug 相同）；只有 published 的才有這個檔 |

公開版 `<slug>.json` 欄位（白名單，`guides.py` 的 `public_record`）：

- `id`、`slug`、`status`（固定 `published`）、`disclaimer`（「AI 整理，以官方公告為準」）
- `guide`：`title_zh`、`one_liner`、`who`（誰能申請）、`value`（能拿到什麼）、`deadline`、`steps[]`、`documents[]`、`pitfalls[]`、`claims[]`（每條只有 `text` 與 `verdict`；**不含 quote、不含核對者的判斷說明**）
- `check`：只有 `verdict`（pass）、`checked_at`（台灣日期）、`writer_model`、`checker_model`、`official_url`、`page_sha256`（官方頁抽出文字的 sha256）、`round`（agent 模式第幾輪；沒有就不出現）

本機完整紀錄（`.cache/guides/records/<slug>.json`，不公開）：同樣的欄位，`status` 還可以是 `awaiting_check`｜`failed`；`guide` 含 quote，抓頁就失敗時是 `null`；`check` 另有 `stage`（失敗在哪一關：fetch｜write｜thin｜mechanical｜ai｜finalize｜revise｜done）、`mechanical[]`、`ai[]`（逐條判定與說明）、失敗原因清單、`fix[]`、`answer_valid`。

## 環境變數

金鑰只從環境變數讀，不印出、不寫檔：`DEEPSEEK_API_KEY`、`ANTHROPIC_API_KEY`（核對者用 anthropic 時才需要）。
`GUIDE_WRITER`（預設 `deepseek:deepseek-flash`）、`GUIDE_CHECKER`（預設 `deepseek:deepseek-v4-pro`，例如改成 `anthropic:<模型名>`）；兩者相同會拒絕執行。`GUIDE_FIX_ROUNDS`（機械核對修正次數，預設 1，0 關閉）、`GUIDE_CHECK_FIX_ROUNDS`（核對回饋修正次數，預設 1，0 關閉）、`GUIDE_RUN_USD`（單次估算花費上限，預設 1）。內建價格表只有 deepseek-flash 查證過，其他模型用偏高的預設，可用 `GUIDE_WRITER_PRICE`／`GUIDE_CHECKER_PRICE`（"輸入,輸出"，每百萬 token 美元）覆寫。

官方頁文字、claims 的 quote（官方頁逐字原文）、核對者的判斷說明與失敗原因只存在 `.cache/guides/`（已 gitignore，不公開）；公開的 `guides/<slug>.json` 不含這些，只留 claim 的 text 與 verdict。
