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
case "${1:-sync}" in
  sync)
    export IANIME_FEED_PROXY="${IANIME_FEED_PROXY:-}"
    export IANIME_FEED_PROXY_FOR="${IANIME_FEED_PROXY_FOR:-}"
    exec 9>"$state/collector.lock"
    flock -n 9 || exit 0
    exec timeout 900 "$python" -u tools/import/source_index.py --threads 3 --pages 8 --details 24
    ;;
  resolve)
    export IANIME_PROBE_ORIGIN="${IANIME_PROBE_ORIGIN:-https://anime.saop.cc/}"
    export IANIME_EXCLUDE_MEDIA_HOSTS="${IANIME_EXCLUDE_MEDIA_HOSTS-vip.dytt-hot.com,vip.ffzy-play6.com}"
    exec "$python" -u tools/import/resolve_worker.py --threads "${IANIME_WARM_THREADS:-2}"
    ;;
  *) exit 2 ;;
esac
