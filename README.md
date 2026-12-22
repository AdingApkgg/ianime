# ianime

独立在线动漫站。支持番剧浏览、标题和标签检索、本机追番与观看历史、分集播放、切换线路、断点续播和自动连播。

样片《海风列车》由 [scripts/film.py](scripts/film.py) 生成。两集各 24 秒，每集独立编码 720p 和 480p 两份 HLS。两条线路在演示环境共用同一台服务器。没有接入第三方片源。

![海风列车](apps/web/public/art/sunset.webp)

## 运行 GitHub Actions 交付包

从 [Actions](https://github.com/AdingApkgg/ianime/actions/workflows/ci.yml) 中成功的 main 构建下载 `ianime-linux-x64-<commit>`，解压外层归档。需要 Linux x86_64、Bun 1.4.5 和可用的 PostgreSQL 数据库。构建环境为 Ubuntu 24.04。媒体、Web 生产依赖和 API 二进制已包含在包内。

```sh
sha256sum -c ianime-linux-x64.tar.gz.sha256
tar -xzf ianime-linux-x64.tar.gz
cd ianime
export DATABASE_URL='postgresql://localhost/ianime'
export MEDIA_DIR="$PWD/media"
./ianime-api --seed-demo
./ianime-api
```

另开一个终端，在解压出的 `ianime/apps/web` 中运行 `bun server.ts`。访问 [首页](http://127.0.0.1:3000/) 或 [第一集](http://127.0.0.1:3000/anime/sea-train/1)。API 在启动时自动执行迁移。演示数据只在执行 `--seed-demo` 时写入，请使用独立数据库。

## 源码开发

| 目录 | 内容 |
| --- | --- |
| `apps/api` | Rust、Axum、SQLx、PostgreSQL，提供目录、分集、线路和 OpenAPI |
| `apps/web` | React 19、React Router 8 SSR、TypeScript 7、Vite、Tailwind CSS、Base UI、Video.js 和 hls.js |
| `tools/openapi` | 独立运行 openapi-typescript，使用它依赖的 TypeScript 6 编译器 API |
| `scripts` | 样片生成、Linux 打包、浏览器验收 |

使用 Rust stable、Node.js 24、Bun 1.4.5 和 PostgreSQL 17 或 18。演示媒体生成需要 FFmpeg（含 libx264 和 AAC）、Python 3、PyGObject、librsvg 和 Pillow。Debian/Ubuntu 可使用 `ffmpeg python3-gi gir1.2-rsvg-2.0 python3-pil`。

```sh
export DATABASE_URL='postgresql://localhost/ianime'
export MEDIA_DIR="$PWD/media"
/usr/bin/python3 scripts/film.py
cargo build --locked
target/debug/ianime-api --seed-demo
target/debug/ianime-api
```

在另一个终端启动前端。

```sh
cd apps/web
bun install --frozen-lockfile
bun run dev
```

API 默认监听 `127.0.0.1:8080`，通过 `API_BIND` 调整。Web 服务通过 `API_ORIGIN` 找到后端，默认使用 `http://127.0.0.1:8080`。生产构建执行 `bun run build` 后运行 `bun run start`，默认监听 `127.0.0.1:3000`，可用 `HOST` 和 `PORT` 调整。只把公开样片目录配置为 `MEDIA_DIR`，留空时 API 不提供本地媒体。

### 更新接口和验证

```sh
cargo run --locked -p ianime-api -- --openapi > packages/openapi.json
(cd tools/openapi && bun install --frozen-lockfile)
(cd apps/web && bun run client && bun run typecheck && bun run build)
```

在安装了 Python Playwright 和 Chromium 的环境中，确保 `DATABASE_URL` 指向空白测试库，运行 `bash scripts/smoke.sh`。脚本会导入两次样例、启动服务，检查真实视频的分辨率和播放时间、切线、刷新续播、自动连播、300 KB/s 限速及主线路 404 恢复。结束后关闭本次服务，截图和结果写入 `verification/`。

GitHub Actions 对 PR 和 main 执行检查，手动触发也可运行。仅 main 通过打包后实播验收才交付 Linux 压缩包及 SHA-256 校验文件。工作流不连接生产环境。

## 许可证

本项目使用 [GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0-only）。
