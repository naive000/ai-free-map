---
name: verify
description: 實際啟動並操作 AI 情報儀表板驗收（抓資料→schema→server→Playwright 逐分頁操作與截圖）。改了 fetch/、merge.py、server.py、web/ 後、commit 前使用。
---

# 驗收 AI 情報儀表板

1. 抓資料（不連網可加 `AIINTEL_OFFLINE=1` 用 `.cache`）：
   `python3 fetch.py` → 看摘要：各來源 ✓、失敗來源、新增／消失數。
2. schema：`python3 scripts/validate.py` 必須 ✓。
3. 穩定性：同一份快取連跑兩次 `AIINTEL_OFFLINE=1 python3 fetch.py`，第二次「本次新增 0、本次消失 0」。
4. 韌性：`AIINTEL_FAIL=aifree,sourcey AIINTEL_OFFLINE=1 python3 fetch.py` → 兩者標失敗但「改用上一份」，新增／消失仍為 0。
4b. AI 動態：`AIINTEL_OFFLINE=1 python3 signals.py` 連跑兩次 → 第二次「本次新增 0」、today 是今天、沒有重複 id；`AIINTEL_FAIL=openrouter AIINTEL_OFFLINE=1 python3 signals.py` → openrouter 標 failed、舊 items 還在。
   第一次跑 pages（方案頁監控）只建 state 不產生訊號；免費上下架／降價／方案頁變動不佔每日 15 則名額。
5. 端到端：`python3 scripts/smoke.py` → 全部通過（目前 48 項，含今天首頁、分流收件匣（含 d 已領取、u 復原、j 局部更新）、供應商名錄、新鮮度黃條、略過隱藏、偏好、網址狀態、分頁方向鍵、手機首屏）；截圖在 `docs/screenshots/`（自己打開看 today*.png、tab-*.png、detail.png、inbox.png、dir*.png、mobile*.png、dark*.png）。
   今天首頁的「新出現」在首次建立日不會有資料，smoke 用 page.evaluate 模擬隔天差異來測。
   smoke 也會清空再還原 `triage.json`（分流決定，只留本機）。
   smoke 會起 server（port 7899，不 pull/不 push），測完自動還原 review.json 並撤掉測試 commit。
6. 回報時附：fetch 摘要、smoke 結果、至少一張截圖路徑。

## 坑
- 沙箱內起的 server 只有同一個指令內連得到；要在同一個 Bash 指令裡啟動＋測試＋收掉。
- 別用 `pkill -f server.py`（會殺到自己的 shell），用 pgrep 找 PID。
- `data/sources/*.json` 是各來源上一份原始輸出，來源失敗時靠它避免誤判「消失」，不要刪。
- 重建資料要刪 `data/data.json` 與 `data/history/*.json`，同一天內會維持「首次建立」狀態。
