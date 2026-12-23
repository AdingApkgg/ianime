#!/usr/bin/env bash
# 在 Arch 宿主机使用 Chromium 自身沙箱，Compose 数据库只映射到回环地址。
set -euo pipefail
umask 077
cd "$HOME/ianime"
source .env
export DATABASE_URL="postgresql://ianime:$POSTGRES_PASSWORD@127.0.0.1:38761/ianime"
cd "releases/$RELEASE"
export IANIME_CHROMIUM="${IANIME_CHROMIUM:-}"
export PLAYWRIGHT_NODEJS_PATH=/usr/bin/node
if test -d runtime; then export PYTHONPATH="$PWD/runtime"; fi
python="$HOME/ianime/.venv/bin/python"
state="$HOME/ianime/receipts"
exec 9>"$state/collector.lock"
flock -n 9 || exit 0
# 分开记录首集与补集进度，中断后从上个完成的批次继续。
timeout 2400 "$python" -u tools/import/popular_worker.py popular.json --first --threads 2 --limit 12 \
  --cursor "$state/first.cursor" --providers lzizy giriGiriLove DM84
timeout 3200 "$python" -u tools/import/popular_worker.py popular.json --threads 1 --limit 2 \
  --cursor "$state/rest.cursor" --providers lzizy giriGiriLove DM84 WYDM
