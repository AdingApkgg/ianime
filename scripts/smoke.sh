#!/usr/bin/env bash
# 只对空白测试库执行。服务生命周期由本脚本管理。
set -euo pipefail
: "${DATABASE_URL:?请指定独立测试数据库}"
export API_BIND="${API_BIND:-127.0.0.1:18080}" PORT="${PORT:-13000}"
export API_ORIGIN="http://$API_BIND" MEDIA_DIR="${MEDIA_DIR:-$PWD/media}"
export HOST=127.0.0.1 WEB_URL="http://127.0.0.1:$PORT"
export EVIDENCE="${EVIDENCE:-$PWD/verification}"
export IANIME_TEST_DEMO=1
mkdir -p "$EVIDENCE"
binary="${API_BIN:-target/debug/ianime-api}"
"$binary" --seed-demo
"$binary" --seed-demo
"$binary" >"$EVIDENCE/api.log" 2>&1 &
api_pid=$!
web_pid=""
finish() {
  if [[ -n "$web_pid" ]]; then kill "$web_pid" 2>/dev/null || true; fi
  kill "$api_pid" 2>/dev/null || true
  wait || true
}
trap finish EXIT
wait_url() {
  for _ in {1..60}; do
    if curl --noproxy '*' --max-time 3 -fs "$1" >/dev/null; then return; fi
    sleep 0.5
  done
  tail -30 "$EVIDENCE"/*.log
  exit 1
}
wait_url "$API_ORIGIN/health"
(cd apps/web && exec bun server.ts) >"$EVIDENCE/web.log" 2>&1 &
web_pid=$!
wait_url "$WEB_URL/"
python3 scripts/check_playback.py
python3 scripts/check_catalog.py
