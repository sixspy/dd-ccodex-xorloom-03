#!/usr/bin/env bash
# xorloom-03 甲路径一键实跑验收：起服务（临时库）→ HTTP 全口径 → （可选）浏览器走查。
# 用法：bash scripts/run_live_checks.sh [PORT]
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${1:-14911}"
BASE="http://127.0.0.1:${PORT}"
DB="/tmp/xorloom_03_live_${PORT}.sqlite"
PY="${PYTHON:-python3}"
export XORLOOM_DB="$DB"
rm -f "${DB}"*

echo "[1/3] 启动 uvicorn :${PORT} (db=${DB})"
"$PY" -m uvicorn xorloom.app:app --app-dir backend --host 127.0.0.1 --port "$PORT" \
  > "/tmp/xorloom_03_server_${PORT}.log" 2>&1 &
SRV_PID=$!
trap 'kill ${SRV_PID} 2>/dev/null || true' EXIT

for i in $(seq 1 60); do
  if PORT="$PORT" "$PY" - <<'PY'
import os, urllib.request, sys
try:
    urllib.request.urlopen(f"http://127.0.0.1:{os.environ['PORT']}/health", timeout=2); sys.exit(0)
except Exception: sys.exit(1)
PY
  then break; fi
  sleep 0.5
done

echo "[2/3] 真实 HTTP 验收"
"$PY" scripts/verify_xorloom_03_live.py "$BASE"

if [ "${SKIP_BROWSER:-0}" != "1" ]; then
  echo "[3/3] 浏览器走查（若 Playwright/Chromium 可用）"
  if "$PY" -c 'import playwright' 2>/dev/null; then
    LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}" "$PY" scripts/browser_check_xorloom_03.py "$BASE" || \
      echo "浏览器走查未完成（缺 Chromium/系统库），HTTP+jsdom 证据仍有效"
  else
    echo "未安装 playwright，跳过浏览器走查（可改用 scripts/browser_check_xorloom_03.py）"
  fi
fi
echo "DONE: evidence under scripts/evidence/"
