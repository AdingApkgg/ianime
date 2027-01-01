#!/usr/bin/env bash
# 将当前构建打成 Linux 交付包。只在新目录中打包，避免混入旧版本文件。
set -euo pipefail
out="${1:?需要输出目录}"
mkdir -p "$out"
root="$out/ianime"
mkdir "$root"
mkdir -p "$root/apps/web" "$root/scripts"
cp README.md LICENSE "$root/"
cp "${API_BIN:-target/release/ianime-api}" "$root/ianime-api"
cp -R apps/web/{build,bun.lock,package.json,server.ts,online.ts,community} "$root/apps/web/"
mkdir -p "$root/apps/web/app/lib"
cp apps/web/app/lib/{changes,edition.server,story.server,urls,url-index.server}.ts "$root/apps/web/app/lib/"
mkdir -p "$root/tools/import"
cp tools/import/{archive_source.py,kazumi.py,public_net.py,webview.py,worker.py,season.py,popular.py,popular_worker.py,catalog_snapshot.py,identity.py,identity_links.json,title_equivalents.json,provider_aliases.json,provider_feed.py,providers.json,source_index.py,resolve_worker.py,season.json,frieren.json,xpath.example.json,maccms.example.json,requirements.txt} "$root/tools/import/"
cp tools/import/{chart_index.py,chart_snapshot.py,archive_catalog.py,archive_apply.py,archive_release.py,schedule.py,discovery.py,cover_cache.py,episode_match.py,episode_match.json} "$root/tools/import/"
cp tools/import/{archive_aliases.json,archive_editions.json,probe_pool.py} "$root/tools/import/"
cp tools/import/{bangumi_episodes.py,broadcast_dates.json,online_sources.py,chapter_editions.py,chapter_editions.json,story_editions.json,edition_playlists.py,reviewed_repair.py,check_repair_backup.py} "$root/tools/import/"
cp tools/import/{embedded.py,embedded_players.json,embedded_backup.py,embedded_backups.json,embedded_programs.json} "$root/tools/import/"
cp tools/import/candidate_mode.sql "$root/tools/import/"
cp scripts/{smoke.sh,check_playback.py,check_catalog.py,check_chapters.py} "$root/scripts/"
(cd "$root/apps/web" && bun install --production --frozen-lockfile)
tar -C "$out" -czf "$out/ianime-linux-x64.tar.gz" ianime
(cd "$out" && sha256sum ianime-linux-x64.tar.gz > ianime-linux-x64.tar.gz.sha256)
