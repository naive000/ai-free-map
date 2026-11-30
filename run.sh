#!/usr/bin/env bash
# 啟動 AI 情報儀表板（已在跑就直接回傳）；等到 server 可連線才結束，方便外層接著開瀏覽器。
set -euo pipefail
cd "$(dirname "$0")"
PORT="${AIINTEL_PORT:-7808}"
URL="http://127.0.0.1:${PORT}/"
up() { curl -fsS -m 2 "${URL}healthz" >/dev/null 2>&1; }
if up; then echo "已在執行：$URL"; exit 0; fi
mkdir -p .cache
nohup python3 server.py --port "$PORT" "$@" >> .cache/server.log 2>&1 &
for _ in $(seq 1 60); do up && { echo "已啟動：$URL"; exit 0; }; sleep 0.5; done
echo "啟動失敗，看 .cache/server.log"; tail -20 .cache/server.log; exit 1
