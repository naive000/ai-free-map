# 第二階段規劃：從「資料儀表板」變成「每日 AI 情報平台」

> 2026-11-30 擬定。依據：4 個 agent 的分析報告（UIUX 審查、資料品質稽核、國際平台來源、AI 動態來源），加上主 session 的營運面檢查。
> 目標：每天早上打開頁面，**30 秒內知道「自上次以來有什麼變化、哪些值得我處理」**，而且看到的資料可信。

## 執行狀態（2026-11-30 晚）

| Phase | 狀態 | 備註 |
|---|---|---|
| A | ✅ | 今天首頁、資料修正、分流全站、新鮮度黃條 |
| B | ✅ | 網域 provider 181→10、跨來源未併重複 13→2；系列合併邏輯已寫但目前資料沒有非學生的分站系列 |
| C | ✅（部分） | superteam、grants_gov、nsf、大廠方案頁監控上線；**Kaggle 暫停**（reCAPTCHA）；Grants.gov 改標題過濾，補助 9 筆 |
| D | ✅ | 6 來源＋方案頁監控；免費上下架／降價／方案頁變動不佔每日名額；LiteLLM 價格 diff 未做 |
| E | ✅ | 我的待辦、已領取、復原、偏好、網址狀態、圖例 |
| F | ✅ | 方向鍵 tabs、tabpanel、焦點、對比、收件匣局部更新、手機首屏 |
| G | 待決 | 未動 |

## 0. 現況診斷（為什麼還不能當每日情報平台）

| 面向 | 問題 | 嚴重度 |
|---|---|---|
| 首頁 | 預設顯示 462 筆常青額度，而不是「今天的變化」。「今日新增」只算當天，隔一天沒開就看不到前一天的新增 | 阻礙 |
| 首頁 | 「7 天內截止」240 筆大多是雜訊：Black Friday 折扣 140 筆、印度校園賽 87 筆 | 阻礙 |
| 分流 | 卡片檢視不讀分流決定，已略過的項目每天還會出現；「已收下」之後沒有後續，沒有待辦，也沒有「已領取」狀態 | 阻礙 |
| 資料 | 「需信用卡」標反：mnfst 的 `no credit card` 被判成需要卡，有 5 筆錯誤留在成品裡 | 阻礙（篩選給錯答案） |
| 資料 | 地區不可信：Unstop 185 筆全標 global（其實是印度）；MLH 沒標；aifree 列了 185–247 國；`cn` 與 `china` 並存，共 252 種地區值 | 阻礙 |
| 資料 | 收進範圍外的項目：黑客松 167 筆限學生（38%）；另有教師、K-12 方案 17 筆。tags 混進大量科系或身分標籤 | 阻礙 |
| 資料 | 跨來源重複沒合併：aifree 有 132 筆 provider 是網域寫法，同主網域的有 56 組；跨平台重複的黑客松 4 組 | 明顯 |
| 資料 | 覆蓋率低：截止日只有 26%（新創 0%、額度 3%）；評分只有 11 筆；黑客松一半沒有 value | 明顯 |
| 資料 | 測試或內部活動混入（devpost `test`、Unstop 的 Debugging Test、MLH 內部活動）；2 筆 url 帶邀請碼 | 明顯 |
| 營運 | 資料過舊、來源失敗、git pull 失敗都只在頁尾或 console，第一眼看不出來 | 明顯 |
| 來源 | 黑客松只有 4 個平台；沒有 Kaggle、補助（grants）、大廠官方方案頁；完全沒有「AI 動態」 | 範圍缺口 |
| 可近用性 | `--faint` 對比約 3.2:1；tabs 沒有 tabpanel；收件匣重繪後焦點會掉；手機首屏被篩選列佔滿 | 小～明顯 |

## 1. Phase 總覽

| Phase | 名稱 | 目標 | 工作量 | 依賴 |
|---|---|---|---|---|
| **A** | 明早可用 | 修正會讓篩選出錯的資料問題，加上「今天」首頁與新鮮度警示 | 約半天（今晚） | — |
| **B** | 資料品質與去重 | 正規化、去重、品質斷言寫進每日流程 | 約 1 天 | A |
| **C** | 國際平台與補助 | 新增 Kaggle、Superteam、Grants.gov、NSF，以及大廠方案頁監控 | 約 1.5 天 | B（去重規則） |
| **D** | AI 動態層 | 每天 ≤15 則「今天值得看」：新模型、降價、免費模型上下架、官方公告 | 約 1.5 天 | A（今天首頁） |
| **E** | 個人化與待辦 | 我的待辦、已領取、雜訊過濾偏好、URL 狀態、復原 | 約 1 天 | A |
| **F** | 可近用性與手機 | 對比、aria、焦點、手機首屏 | 約半天 | A、E |
| **G** | 營運與發布（選配） | 排程加跑、來源失聯偵測、唯讀公開版或推播 | 待決 | 全部 |

建議順序：**A → B → D → C → E → F → G**。D 排在 C 前面的理由：每日情報的價值主要來自「變化」，而 OpenRouter 的差異比對最直接、雜訊最少。

---

## Phase A：明早可用（今晚完成，明天 08:30 首次真實差異）

**A1 資料修正：會讓篩選出錯的部分**
- `fetch/sources/mnfst.py:19` 的信用卡判斷改用正則 `no (credit )?card|without .*card`，判斷不出來就回 None，不要預設 True。
- 學生、教師、K-12 方案一律排除（SPEC 原本就決定不收）：
  - `common.is_student_only` 擴充關鍵字，所有轉接器都要套用。
  - `hackathons.py` 遇到 studentOnly 直接排除，不只是在 eligibility 註記。
- 地區：
  - Unstop 預設標 `india`；MLH 沒有地點的標 `unknown`。
  - aifree 的國家清單超過 150 國就收斂成 `global`。
  - 國碼統一（`cn` → `china` 等）；沒有地區的標 `unknown`。
- tags：
  - 科系、身分類標籤移到 `eligibility`。
  - 修正截斷邏輯：現在是先排序再取前 12 個，等於照字母截斷。改成平台標籤優先保留。
- 標題黑名單：test、debugging、internal 這類不收。
- url 去掉 `invite`、`invite_code` 參數。

**A2「今天」首頁（新的預設檢視）**
- server 新增 `GET /api/history?since=YYYY-MM-DD`，合併多天的 added 和 gone。
- 前端在 localStorage 記錄 `last_visit`，把「新」定義為「自上次造訪以來」，不再只看當天。
- 跨分類的區塊：
  1. 自上次以來新增（依分類分組）
  2. 從來源消失
  3. 即將截止。只算額度、新創、黑客松，**排除 deal**；黑客松只算非學生的
  4. 我收下而且快到期的
- 首次使用（bootstrap）時顯示說明，不顯示 1,882 筆。

**A3 分流決定套用到全站**
- 卡片檢視預設隱藏「略過」的項目，「收下」的加上標記。
- 「明天再看」的到期日改用本機日期計算，避免 Actions 失敗一天，項目就回不到收件匣。

**A4 新鮮度警示**
- 頂部黃條，以下任一情況就顯示：
  - `meta.generated_at` 超過 26 小時
  - 有來源失敗
  - 啟動時 git pull 失敗（由 `/api/ping` 回傳）

**驗收**
- smoke 全過，並新增「今天首頁」「略過的項目在卡片檢視隱藏」「新鮮度黃條」的測項。
- 資料：信用卡誤標 0 筆；學生項目 0 筆；地區值 ≤ 15 種；Unstop 標 india。
- 明天 08:30 的 Actions 跑完後，「今天」首頁出現真實的新增和消失。

**使用者要做的事**：把 `tools/start-ai-intel.vbs` 複製到 Windows 桌面（沙箱不能寫桌面）。

---

## Phase B：資料品質與去重

**B1 供應商正規化**
- provider 是網域寫法時，先拆掉 `docs.`、`app.`、`console.`、`platform.` 等子網域再取主名。
- `provider_key` 少於 3 個字時保留原名，避免撞名，例如 `b`、`y`、`lm`。

**B2 去重**
- 網址比對改成跨 provider 分桶做（例：linear 與 linearapp 指向同一頁）。
- 黑客松跨平台去重，用「正規化標題＋開始日」比對。
- 斷詞時做簡單的單複數處理。
- 讓只剩泛用字的標題也能成為合併目標。

**B3 系列合併**
- 同一主辦方、同名的分站（例：Craft N Code 的 Delhi、Haryana 等）合併成一筆，用「N 個場次」展開。

**B4 標籤正規化**
- 新增 `tags.yaml` 同義詞表：`ai/ml` = `machine learning/ai`、`health` = `healthcare`、`trial_credit` = `trial credits`……
- 拿掉 `all`、`other` 這類無意義標籤。

**B5 value 與 title 清理**
- value 不要再截在 90 字，改成卡片端用 CSS 截斷。
- free_llm 的「Not published」這類佔位文字改成空值。
- 模板標題（「X 免費 API」）改成由供應商與內容組合產生。

**B6 欄位語意**
- sourcey 的 `effective_from` 不要當成 `verified_at`，另存成 `effective_from`。

**B7 品質斷言寫進每日流程**
- 寫進 `scripts/validate.py`：
  - 以下三項不通過就讓這次執行失敗：信用卡反向、地區清單超過 50 國、學生項目。
  - 以下項目超過門檻就寫進 `run.json` 的 `warnings[]`，並顯示在頁面的新鮮度黃條：
    - 重複對數 > 5
    - provider 是網域寫法
    - url 帶追蹤參數
    - 來源筆數比前一天少 30% 以上
    - 覆蓋率下降超過 10 個百分點
    - `verified_at` 超過 90 天的佔 30% 以上

**驗收**
- 同主網域的重複組數 ≤ 5，網域寫法的 provider ≤ 10，所有斷言都通過。
- 穩定性與韌性測試照舊：連跑兩次 0 新增 0 消失；來源失敗時改用上一份。

---

## Phase C：國際平台與補助

| 來源 | 取得方式（已實測） | 進哪個分類 | 工作量 |
|---|---|---|---|
| Kaggle | `POST kaggle.com/api/i/competitions.CompetitionService/ListCompetitions`，回 764 筆，其中 22 筆未截止，有獎金、截止日、主辦方 | hackathon（標 `kaggle`） | 0.5 天 |
| Superteam Earn | `GET earn.superteam.fun/api/listings/`，9 筆，用 AI 關鍵字篩 | hackathon（賞金） | 0.25 天 |
| Grants.gov | `POST api.grants.gov/v1/api/search2`，免 key，關鍵字 AI 有 101 筆 | **grant（新分類）** | 0.5 天 |
| NSF | 計畫公告 RSS | grant | 0.25 天 |
| 大廠新創方案頁 | AWS Activate、Microsoft Founders Hub、Cloudflare、NVIDIA Inception、OpenAI、Anthropic：每天對頁面文字取 hash，並用正則抽出 `$` 金額，有變動就產生一則訊號 | startup（官方核對）＋動態 | 0.5 天 |
| 評估 | Hackalist（月份 JSON 檔）、HackTrack-EU（歐洲）、awesome-builder-programs（README） | — | 0.25 天 |

- 放棄：ETHGlobal（403）、DoraHacks（沒有 API）、HackerEarth、Gitcoin（已改版）。lablab.ai 和 Taikai 暫緩。
- Kaggle 用的是內部端點，可能改版，要沿用「失敗時改用上一份快照」的機制。

**驗收**：每個新來源都有快照與失敗退回機制；grant 分類有自己的分頁；大廠方案頁改版時，「今天」首頁會出現一則訊號。

---

## Phase D：AI 動態層（新的資料類型：signal）

動態和「可以領的資源」性質不同，所以另外建 `data/signals.json`（每日差異、保留 30 天），不混進 items。

| 來源 | 產生的訊號 | 規則 |
|---|---|---|
| OpenRouter `/api/v1/models` | 新模型、降價、`:free` 上下架、即將下架 | 新增：created 在 48 小時內；降價：降幅 ≥ 20%；`:free` 增減一律收；expiration_date 在 14 天內。**免費模型上下架同時連到額度分類** |
| Anthropic release notes（`.md`） | 官方更新 | 依 `### 日期` 分段，取 36 小時內的段落 |
| OpenAI RSS 加 Olshansk/rss-feeds | OpenAI、Google AI、Mistral、xAI、Groq 等的官方公告 | 36 小時內，標題符合 release、launch、model、pricing、API、free；排除 customer、case study |
| HF trending | 熱門新模型 | 取 top 10，createdAt 在 14 天內或今天首次進榜；去掉 GGUF 和量化版的重複 |
| HN Algolia | 社群熱議 | points ≥ 30，標題含 AI 關鍵字，取前 5 |
| LiteLLM 價格表（後做） | 直連 API 價格變動 | 只比對主要供應商的 input 和 output 價 |

- 每類最多 5 則，每天總量 ≤ 15。
- **MVP 不用 LLM 摘要**：訊號多半是結構化事實（模型名、舊價 → 新價），用模板產生文字即可。若之後要加摘要，用 Claude Haiku，估計每月成本低於 1 美元。
- 失聯偵測：任一 feed 超過 N 天沒有新內容就標「失聯」。例如 xAI 的 feed 停在 9 月、Meta 停在 7 月。
- 不能用的來源：Reddit（403）、Artificial Analysis 舊 API（已退役）、Qwen blog（已停更）。

**驗收**：「今天」首頁有一塊「AI 動態」，每天 ≤ 15 則，每則附來源連結。連跑兩天，第二天只出現新的差異。

---

## Phase E：個人化與待辦

- **我的待辦**：
  - 「收下」的項目依截止日排序。
  - 新增「已領取／已報名」狀態，存進 triage.json，所以只留本機。
  - 快到期的項目在「今天」首頁提醒。
- **雜訊過濾偏好**：記住要排除的分類、地區、付費折扣、需信用卡，套用到全站，包括「今天」首頁的計數。
- 篩選狀態寫進 URL，方便加書籤。
- 按 y、n、l 之後跳出 toast，可以按 u 復原。
- 補上評分與覆核狀態顏色的圖例。

## Phase F：可近用性與手機

- `--faint` 的對比拉到 4.5:1 以上。
- tabs 補上 tabpanel，支援方向鍵切換。
- stat 按鈕加 `aria-pressed`；卡片支援 Space 鍵開啟。
- 收件匣改成局部更新，不要整塊重繪，避免焦點掉。
- 手機：header 精簡，標籤列預設收合，讓第一張卡片出現在首屏。

## Phase G：營運與發布（待決，見下節）

- Actions 每天跑兩次（07:30、19:30），黑客松和動態會更即時。
- 來源筆數驟降、feed 失聯、Actions 失敗時，顯示在頁面黃條。GitHub 也會寄信通知排程失敗。
- 選配：GitHub Pages 唯讀版。資料本來就公開，手機和別台電腦可以直接開；分流決定改存 localStorage，覆核功能在唯讀版關閉。
- 選配：每日 Telegram 摘要。之前決定「之後再說」。

---

## 2. 待你決定的事項

| # | 問題 | 我的建議 | 影響哪個 Phase |
|---|---|---|---|
| 1 | 每日預設頁改成「今天」首頁？ | 是 | A |
| 2 | 學生、教師方案直接排除，還是收進來但預設隱藏？ | 直接排除，與 SPEC 一致 | A |
| 3 | 新增「補助 grant」分類？ | 是 | C |
| 4 | 新增「AI 動態」層（不是可以領的資源，是新聞與變化）？ | 是，先做 MVP | D |
| 5 | GitHub Pages 唯讀公開版？ | 晚一點再做，等 A–D 穩定後 | G |
| 6 | Telegram 每日摘要？ | 維持之後再說 | G |

## 3. 不做

- ETHGlobal、DoraHacks 的直接爬取（會被擋或沒有 API；付費的 Apify 不接）。
- Reddit、GitHub Trending 的 HTML 解析：雜訊高、不穩。
- 台灣在地來源：維持排在下一版。這輪實測過，政府 RSS 404，活動站回 403。
- 自動領取額度。
