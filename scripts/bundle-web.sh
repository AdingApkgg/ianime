#!/usr/bin/env bash
# React Router 构建后打成自包含的 Bun 服务。生产目录无需复制 node_modules。
set -euo pipefail
out="${1:?请指定空的输出路径}"
mkdir -p "$out/web/build"
out="$(realpath "$out")"
cd apps/web
cp -r build/client "$out/web/build/"
if [[ -n "${IANIME_EDITIONS:-}" ]]; then
  mkdir -p "$out/web/build/client/media/editions"
  find "$IANIME_EDITIONS" -maxdepth 1 -type f -name '*.m3u8' -exec cp -t "$out/web/build/client/media/editions" {} +
  if [[ -f "$IANIME_EDITIONS/editionPrograms.json" ]]; then
    install -m 600 "$IANIME_EDITIONS/editionPrograms.json" "$out/web/editionPrograms.json"
  fi
fi
if [[ -n "${IANIME_DISCOVERY:-}" ]]; then
  cp "$IANIME_DISCOVERY" "$out/web/discovery.json"
fi
if [[ -n "${IANIME_STORIES:-}" ]]; then
  cp "$IANIME_STORIES" "$out/web/windowOrigins.json"
fi
if [[ -n "${IANIME_TIMINGS:-}" ]]; then
  install -m 600 "$IANIME_TIMINGS" "$out/web/lineTimings.json"
fi
if [[ -n "${IANIME_ALTERNATE_CUTS:-}" ]]; then
  install -m 600 "$IANIME_ALTERNATE_CUTS" "$out/web/alternateCuts.json"
fi
if [[ -n "${IANIME_EPISODE_WARNINGS:-}" ]]; then
  install -m 600 "$IANIME_EPISODE_WARNINGS" "$out/web/episodeWarnings.json"
fi
if [[ -n "${IANIME_COVERS:-}" ]]; then
  mkdir -p "$out/web/build/client/covers"
  find "$IANIME_COVERS" -maxdepth 1 -type f \( -name '*.jpg' -o -name '*.png' -o -name '*.webp' \) -exec cp -t "$out/web/build/client/covers" {} +
fi
sed 's@from "./community/index"@from "../community/index"@;s@from "./app/lib/@from "../app/lib/@;s@const path = "\./build/server/index\.js";@import * as compiled from "./server/index.js";@;s@from "./online"@from "../online"@;s/const build = await import(path) as ServerBuild;/const build = compiled as ServerBuild;/' server.ts >build/bundle.ts
bun build build/bundle.ts --target=bun --minify --outfile="$out/web/server.ts"
(cd "$out" && tar -czf compact.tar.gz web && sha256sum compact.tar.gz >compact.sha)
