# AI 情報儀表板 — 規格 v2

> 取代 Obsidian `Grok/00-Inbox/ai-intel-dashboard-spec.md`（v1，保留不動）。
> 目標：每天自動彙整「可以白拿的 AI 資源」——免費額度、黑客松、新創方案、折扣、中國平台積分——在本機頁面一次看完，並能人工覆核。
> 產品定位（給誰用、成功標準、版本範圍）見 [PRODUCT.md](PRODUCT.md)。

## 1. 已定案的決策（2026-11-30）

| 項目 | 決定 |
|---|---|
| 抓取思路 | 聚合「別人已整理好的聚合器」，不自己爬原始網站 |
| 語言 | Python 3（server 純標準庫；fetch 只依賴 PyYAML） |
| 排程 | GitHub Actions 每日 UTC 23:30（台灣 07:30），commit `data/` |
| repo | GitHub **public**（覆核備註也會公開，別寫私人資訊） |
| 打開方式 | 本地 server `127.0.0.1:7808`，用到才開，啟動時 `git pull`，閒置 15 分鐘自動結束（完整版） |
| 網站版（2026-12-01 定案） | GitHub Pages 唯讀版，與本機版並存、共用前端；覆核只顯示不能編輯，分流存 localStorage；每日 Actions 抓完後部署 |
| 覆核存檔 | `review.json`，server 寫入後自動 commit + push |
| 收錄 | 額度、黑客松（含限地區/線下）、新創雲端方案、付費折扣 deals、中國平台簽到積分、補助（2026-11-30 起） |
| 學生方案 | 2026-12-01 起改為收錄，標「學生限定」並預設隱藏（v1） |
| 台灣在地 | 2026-12-01 起納入範圍，另找來源（v1.1） |
| 介面語言 | 中英雙語（v1.1）；目前只有繁中 |
| 排除 | 推播通知（看成效再說） |

## 2. 架構

```
GitHub Actions (每日)                       本機
fetch.py                                     server.py :7808
 ├ fetch/sources/*.py  轉接器（各來源→統一 schema）   ├ 啟動時 git pull
 ├ merge.py   正規化→去重→沿用舊 id→標記消失→套覆核  ├ GET  /api/data    data.json + review.json
 └ 寫 data/data.json（原子寫入）                     ├ POST /api/review  寫 review.json → commit/push
      data/history/YYYY-MM-DD.json（當日差異）       └ 靜態檔 web/
      data/run.json（各來源狀態）

GitHub Actions（pages.yml：daily-fetch 完成後、或 main 改到 web/ 與 review.json 時）
scripts/build_site.py → _site/（web/ ＋ data/data.json 套好覆核 ＋ data/signals.json）→ GitHub Pages 唯讀版
 └ index.html 帶 data-static="1"：前端改讀靜態 JSON、不能覆核、分流與偏好存 localStorage
```

## 3. 資料來源

| 轉接器 | 來源 | 進哪個分類 | 備註 |
|---|---|---|---|
| `freetokens` | luongnv89/freetokens `index.json` | credit / startup / deal | 主力；學生方案目前濾掉（v1 改為標記保留） |
| `aifree` | aifree.dev `/api/v1/offers` | credit / startup | CC BY 4.0，需標出處；學生方案目前濾掉（v1 改為標記保留） |
| `free_llm` | nejib1/Free-LLM `data/providers.json` | credit | 供應商層級 |
| `mnfst` | mnfst/awesome-free-llm-apis `data.json` | credit | 永久免費權威清單 |
| `tokenation` | precis1onz/tokenation `EVERGREEN.md`/`LIMIT-TIME.md` | credit | 補 AA 評分；限時項目可獨立成筆 |
| `devpost` | devpost.com `/api/hackathons`（官方站內 JSON、免 key） | hackathon | 國際黑客松；授權未載明 → 只放名稱、獎金、截止日、連結與自寫摘要（≤200 字）。取代原本無授權的 Hackathon-Radar（`hackathons`，2026-12 移除） |
| `sourcey` | sourcey/startup-credits（tarball） | startup | 每家公司一個 YAML |
| `freebie_radar` | haiying-ai/ai-freebie-radar `activities.json` | checkin | 中國平台每日簽到／額度 |
| `superteam` | earn.superteam.fun `/api/listings/` | hackathon（賞金） | 只收標題或描述含 AI 的；0 筆屬正常 |
| `grants_gov` | api.grants.gov `search2`（POST、免 key） | **grant** | 標題須含 AI 相關詞（全文搜尋雜訊 97%） |
| `nsf` | NSF 計畫公告 RSS | grant | 關鍵字過濾；截止日多半抽不到 |
| `bhuntr` | 獎金獵人 bhuntr.com（sitemap → 個別競賽頁） | hackathon | 台灣 AI 比賽；usage own-summary |
| `kktix` | KKTIX `events.atom` | hackathon | 台灣 AI 活動；常態 0 筆；usage own-summary |
| `sbir` | 經濟部 SBIR 計畫 | grant | usage own-summary |
| `moda_adi` | 數位發展部 數位產業署 | grant | CC0；usage full |
| `nstc` | 國科會 RSS | grant | 非商業用途 → usage link-only（description／eligibility 清空） |
| `ida` | 產業發展署新聞 RSS | grant | 非商業用途 → usage link-only |
| `ttms` | 青年職訓資源網 ttms.etraining.gov.tw（產業新尖兵課程） | grant（`extra.kind=training`） | 政府網站資料開放宣告；usage full |
| `taiwanjobs` | 台灣就業通職缺（勞動力發展署開放資料，以台北市為主） | grant（`extra.kind=job`） | 政府資料開放授權條款-第1版；usage full |
| `yourator` | Yourator 站內職缺 JSON | grant（`extra.kind=job`） | 著作權屬平台 → usage link-only，只留職稱、公司、地點、薪資、連結 |
| `modelscope` | 魔搭社區 modelscope.cn 比賽列表 API | hackathon | 中國 AI 比賽；ALLOW_EMPTY；usage own-summary |
| `tianchi` | 天池 tianchi.aliyun.com 比賽列表 | hackathon | 中國 AI 比賽；報名截止為 null 時用比賽結束日；ALLOW_EMPTY；usage own-summary |
| `aistudio` | 百度 AI Studio 比賽列表 | hackathon | 只收學習賽；ALLOW_EMPTY；usage own-summary |
| `cn_grants` | 中國政府公告頁（自動）＋ `curated/cn_grants.yaml`（人工清單，每週更新，`as_of` 超過 21 天警告） | grant | 回 0 筆代表壞了（不在 ALLOW_EMPTY）；usage own-summary |
| `eu_ft` | EU Funding & Tenders Portal 搜尋 API（deadline ≥ 今天、AI 相關） | grant | `region_raw=eu` → 歐洲；CC BY 4.0；usage full；ALLOW_EMPTY |
| `innovate_uk` | Innovate UK Business Connect「目前開放」列表＋詳情頁 | grant | 英國（歐盟資助的項目標歐洲）；今天截止且英國當地時刻已過的不收；ALLOW_EMPTY；usage own-summary |
| `nlnet` | NLnet Foundation 開放徵件 | grant | 歐洲；0 筆代表壞了；usage own-summary |
| `nedo` | NEDO 公募一覧（日本） | grant | 亞洲；需標示出處、商業轉載須先聯絡 NEDO → usage own-summary；ALLOW_EMPTY |
| `kstartup` | K-Startup 진행중 公告（韓國） | grant | 亞洲；ALLOW_EMPTY；usage own-summary |
| `zindi` | Zindi 競賽 API | hackathon | 全球可參加（以非洲議題為主）；0 筆代表壞了；usage own-summary |
| ~~`kaggle`~~ | kaggle.com 內部 `ListCompetitions` | hackathon | **暫停**：非瀏覽器請求回 reCAPTCHA，轉接器保留未排程 |

另有獨立的 **AI 動態** 管線 `signals.py` → `data/signals.json`（OpenRouter 模型 diff、Anthropic／OpenAI／Olshansk 官方公告、HF trending、HN、大廠新創方案頁監控）。

`fetch.py` 的 `ATTRIBUTION` 每筆都要有 `license`（來源載明的授權，沒載明寫「未載明」）與 `usage`（`full` 可放摘要／`own-summary` 只放名稱金額截止日連結、摘要自寫、不轉貼原文／`link-only` 只放名稱日期連結）；`fetch.py` 統一套用（`data/sources/*.json` 寫入的也是套用後的版本），`scripts/validate.py` 斷言 link-only 來源不得有 description。
`own-summary` 的做法：條款沒寫能否轉載的來源，公開資料只有名稱、金額、截止日、官方連結等結構化欄位——`description`、`eligibility` 一律是 `null`（人工清單 `extra.curated` 是我們自己寫的摘要，例外），`extra` 只留白名單鍵或 80 字以內的短值（`fetch.EXTRA_KEEP`；`award_text`、`note` 等自由文字拿掉），`student_only`、`extra.ai_specific` 這類從原文推導的旗標在清掉原文之前先算好。原文只存本機 `.cache/private_text.json`（不公開），`enrich.py` 組 prompt 時補回去，產生中文一句話重點；快取的 hash 只看公開欄位，所以拿不到私有原文時既有 AI 結果不會失效。`validate.py` 硬斷言 own-summary 單一來源項目沒有 description／eligibility、`extra` 沒有超過 80 字的字串（網址除外）；`scripts/check_public.py` 掃 `data.json` 與 `data/sources/*.json`。

所有來源的 `description`／`eligibility` 在 `prepare` 階段統一拿掉電話、email 與「聯絡人／洽詢／承辦人／聯絡資訊／聯絡電話」字句（`fetch.common.scrub_contact`）；`validate.py` 對 active 項目文字欄位命中電話或 email 樣式發品質警告。

每日抓取有牆鐘上限：每個來源最多 `SOURCE_BUDGET_SEC`（預設 150 秒；慢的來源在 `SOURCE_BUDGETS` 個別放寬）、整體 `FETCH_BUDGET_SEC`（預設 600 秒）；逾時視同該來源失敗，沿用上一份快照。來源從 `SOURCES` 移除後（例如授權有問題而拿掉的來源），只屬於它的項目直接清掉，不保留「消失」狀態、不計入當日消失數。
滑動視窗來源（`yourator` 取前 60 筆、`taiwanjobs`）：上一份快照有、這次掉出視窗但掉出後不滿 14 天的職缺沿用（`extra.dropped_on` 記第一次沒抓到的日期、回到視窗就拿掉，14 天從這天起算；`extra.first_fetched` 記首次進快照的日期；輸出總數上限 120），避免職缺只因排序變動就被標成消失。

地區詞彙：`global／china／india／us／canada／uk／europe／asia／taiwan／multi／other／unknown`。轉接器把真正的地區放在 `extra.region_raw`（`eu`／`europe`→europe；`japan`／`korea`／`singapore`／`asia`→asia；`uk`→uk；`africa`→other；`global`→global），`fetch.py` 的 `prepare` 統一對回 `region`。前端地區篩選有群組：歐洲含 uk、亞洲含 india（台灣、中國各自獨立），見 `web/app.js` 的 `REGION_GROUP`。

單一來源失敗不影響其他來源；失敗的來源沿用上一次的資料並在 `run.json` 標 `failed`。

## 4. 統一 schema（每一筆 item）

見 `schema.json`。重點欄位：

- `id`：`{category}:{provider_key}:{title-slug}`；之後只要任一來源 ref 對得上就沿用舊 id（覆核不會掉）
- `category`：`credit | hackathon | startup | deal | checkin | grant`
- `claim_deadline`：**領取／報名截止日**（YYYY-MM-DD）；`validity`：**額度有效期**（文字）——兩者分開
- `sources[]`：每個來源各自的說法（name、url、value、verified_at、status、ref）
- `review`：初始值來自來源（來源已驗證→`verified`，否則 `pending`），`review.json` 覆蓋它
- `first_seen_at` / `last_seen_at`：第一次／最後一次出現；`status`：`active | expired | gone`
- `student_only`：只限學生（2026-12-01 起收錄、前端預設隱藏）；只限教師／K-12 的仍在 `fetch.audience_filter` 排除
- `gone_at`：從所有來源消失的日期；消失的項目保留 7 天供「今日消失」顯示

## 5. 去重規則

1. `provider_key` = 供應商名稱正規化（小寫、去標點與 `ai/api/inc/labs` 等尾綴）→ 再查 `aliases.yaml`
2. 同 `category` + 同 `provider_key` 下，標題去掉停用詞後的 token Jaccard ≥ 0.5，或網址相同 → 合併
3. 供應商層級來源（標題只剩停用詞）：該供應商只有一筆時併入；否則併入標題最泛用的那筆；都沒有就獨立
4. 合併後欄位取優先序最高的來源：freetokens > aifree > sourcey > free_llm > mnfst > tokenation > 其他；缺的欄位由後面補
5. `score` 取最大值

## 6. UI（大眾版）

> 2026-11-30 起每天預設開「今天」首頁。

- **今天（預設）**：自上次造訪以來的新出現（依分類）、從來源消失、即將截止（只算額度／新創／黑客松，7 天內）、我收下且快到期；首次建立日顯示說明而不列新增
  - 「上次造訪」= localStorage 記的上次資料日期；同一天重開沿用前一次基準；最多回看 7 天；首次建立日（history 的 bootstrap）不算新增
- 新鮮度黃條：資料超過 26 小時、有來源失敗、啟動時 git pull 失敗、`meta.warnings`
- 分流決定全站套用：略過的項目卡片檢視預設隱藏（可勾「顯示已略過」），收下的標「已收下」；「明天再看」用本機日期計算
- 頂部：標題、最後更新、總筆數、新增／消失（自上次造訪）／7 天內截止（不含折扣）
- 分頁：額度、比賽、新創雲端、折扣、中國平台積分
- 篩選：搜尋、地區、線上/線下（比賽）、免信用卡、tags、顯示已過期/已消失/broken
- 排序：截止日（預設）、評分/金額、最近更新、最新加入
- 卡片：標題、供應商、價值、截止日（7 天內紅、過期灰刪除線）、tags、前往、覆核點
- 詳情：完整描述、各來源說法、覆核狀態＋備註編輯（存到 server → review.json）
- broken 預設隱藏（可切換顯示），不從資料刪除，方便改回來
- 只限學生的項目（`student_only`）預設隱藏，偏好勾「顯示只限學生的」才出現，卡片標「限學生」
- 詳情列「最後確認」：來源驗證日與人工覆核日取較新的，都沒有就用最後一次在來源看到的日期

## 7. 開發 Phase

0 骨架 → 1 freetokens + hackathons → 2 合併與差異 → 3 server 與頁面 → 4 搜尋篩選排序 → 5 覆核 → 6 其餘來源 → 7 GitHub Actions（建 public repo 前先確認）→ 8 捷徑與收尾

## 8. 不在範圍

登入／多使用者、資料庫、跨裝置同步、自動領取額度（法律風險）、推播（看成效再說）。
