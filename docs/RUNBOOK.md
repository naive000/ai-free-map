# RUNBOOK

## 日常
- GitHub Actions `daily-fetch` 每天 UTC 23:30（台灣 07:30）跑 `fetch.py` 並 commit `data/`。手動觸發：Actions 頁 → daily-fetch → Run workflow。
- 本機看：桌面 `start-ai-intel.vbs`（或 `./run.sh`）→ http://127.0.0.1:7808 。server 啟動時 `git pull --ff-only`，閒置 15 分鐘自動結束；頁面開著會每分鐘 ping 一次維持存活。
- 覆核：卡片 → 詳情 → 選狀態＋備註 → 儲存。server 寫 `review.json`，背景 `commit` →（有 remote）`pull --rebase` → `push`。

## 常見狀況
| 症狀 | 處理 |
|---|---|
| 頁尾某來源紅色「失敗（沿用 …）」 | 上游掛了或改格式。看 `data/run.json` 的 error；本機 `python3 -c "from fetch.sources import X; ..."` 單獨重跑該轉接器修正。期間沿用 `data/sources/X.json`，不會被誤判消失 |
| 同一個 offer 出現兩張卡 | 供應商名稱寫法不同 → 在 `aliases.yaml` 加別名，重跑 `fetch.py` |
| 今日新增爆量 | 通常是某來源改了 slug/ref 格式。檢查該轉接器的 `ref=`，確保跨天穩定且全域唯一 |
| 打不開 7808 | `tail .cache/server.log`；port 被占用時 `AIINTEL_PORT=78xx ./run.sh` |
| 覆核 push 失敗 | 詳情頁會顯示訊息；手動 `git pull --rebase && git push` |

## 開發
- 不連網：`AIINTEL_OFFLINE=1 python3 fetch.py`（讀 `.cache/`）
- 模擬來源失敗：`AIINTEL_FAIL=aifree,sourcey`
- 假裝今天：`AIINTEL_TODAY=2026-12-01`
- 只跑部分來源：`python3 fetch.py --only freetokens,hackathons`（其他來源用上一份快照）
- 驗收：`.claude/skills/verify/SKILL.md`（fetch → validate → 穩定性 → 韌性 → `scripts/smoke.py`）

## 新增來源
1. `fetch/sources/<name>.py` 實作 `fetch(fetched_at) -> list[item]`，用 `fetch.common.make_item`
2. `ref` 必須跨天穩定、在該來源內唯一
3. 加進 `fetch.py` 的 `SOURCES`、`ATTRIBUTION`，以及 `merge.py` 的 `PRIORITY`
4. 跑 verify 流程

## 下一版候選
- 台灣在地（政府補助、在地黑客松）：RSS 多數 404、Accupass/KKTIX 擋非瀏覽器 → 需 browserclaw 或人工清單
- TG 每日摘要通知
- 學生方案（目前在轉接器層濾掉）
