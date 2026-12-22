# ianime

在线动漫站。支持番剧检索、追番、分集播放、切换线路、断点续播和自动连播。观看进度保存在浏览器中。采集器把来源、元数据、线路和任务状态写入 PostgreSQL，视频只在线读取。

内置来源为 [Morevna Project](https://morevnaproject.org/anime/) 的英语版 [第 3 集](https://morevnaproject.org/anime/episode-3/) 和 [第 4 集](https://morevnaproject.org/anime/episode-4/)，保留原话号。两集各有两个 Internet Archive 镜像，属于同一家服务商。画面、音轨和封面版权归原作者，使用 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) 许可，站内提供中文标题与简介。发行条目见 [第 3 集](https://archive.org/details/morevna-ep.-3-0-2-english) 和 [第 4 集](https://archive.org/details/morevna-ep.-4-0-2-english)。

## 运行 GitHub Actions 交付包

从 [Actions](https://github.com/AdingApkgg/ianime/actions/workflows/ci.yml) 下载成功的 main 构建产物 `ianime-linux-x64-<commit>`，解压外层归档。需要 Linux x86_64、Bun 1.4.5、Python 3.11+ 和独立的 PostgreSQL 17 或 18 数据库。包内包含 API、Web 生产依赖、采集脚本和示例配置，不含媒体文件。

在第一个终端启动 API，启动时自动迁移。通过环境变量单独注入 `IANIME_ADMIN_TOKEN`，使用至少 32 个无空格可打印 ASCII 字符的随机令牌。未设置时管理接口关闭，公开播放仍可用。

```sh
sha256sum -c ianime-linux-x64.tar.gz.sha256
tar -xzf ianime-linux-x64.tar.gz
cd ianime
export DATABASE_URL='postgresql://localhost/ianime'
./ianime-api
```

在第二个终端进入解压后的 `ianime` 目录，让采集器连接同一数据库。首次运行用 `--enable-new` 登记并启用内置来源。常驻运行会每 10 秒检查调度，默认每 6 小时重新核验 Morevna。

```sh
export DATABASE_URL='postgresql://localhost/ianime'
python3 -m venv .venv
.venv/bin/pip install -r tools/import/requirements.txt
.venv/bin/python tools/import/worker.py --enable-new tools/import/morevna.json
```

在第三个终端进入 `ianime/apps/web` 运行 `bun server.ts`。访问 [首页](http://127.0.0.1:3000/)、[播放第 3 集](http://127.0.0.1:3000/anime/morevna/3) 或 [采集管理](http://127.0.0.1:3000/dash/anime)。管理令牌只在当前页面内使用。对外服务请使用 HTTPS。

| 设置 | 作用 |
| --- | --- |
| `API_BIND` | API 监听地址，默认 `127.0.0.1:8080` |
| `API_ORIGIN` | Web 访问 API 的地址，默认 `http://127.0.0.1:8080` |
| `HOST`、`PORT` | Bun Web 监听地址和端口，默认 `127.0.0.1`、`3000` |
| `IANIME_MEDIA_PROXY` | Bun 访问镜像的可选代理，采集器使用标准 `HTTPS_PROXY` 环境变量 |
| `MEDIA_DIR` | 仅用于独立测试的公开样片目录。未设置时 API 关闭本地媒体路由 |

## 同时使用多个来源

一份配置对应一个来源下的一部作品。复制 [MacCMS 配置示例](tools/import/maccms.example.json) 到本地 `sources/`，填入获准使用的接口、作品 ID、播放组和媒体域名。配置支持 HTTPS 直连 MP4、HLS，播放地址会对浏览器公开。HLS 资源应允许跨域访问。不要在地址中放入私密凭据。

```sh
.venv/bin/python tools/import/worker.py tools/import/morevna.json sources/*.json
```

- 每份配置使用独立 `id` 和可区分的 `name`。重复运行保留后台的启停状态。新来源默认暂停，可在后台启用或首次登记时传 `--enable-new`。加 `--once` 可立即检查所有已启用来源一次。
- 需要合并的来源使用相同 `series.slug`、标题和年份。按原话号合并，不按列表位置猜测。MacCMS 用 `duration_seconds` 填默认时长，`duration_by_episode` 可按话号覆盖。时长差超过两秒会拒绝合并。更小的 `priority` 优先。
- 后台支持启停采集、排队同步、失败重试、整部和单集上下架、开关线路。暂停采集保留已有内容。采集失败保留上一版，重新采集不会恢复人工下架的内容。采集器停机时调度请求会等待下次启动。
- Archive 来源按条目、许可、元数据中的 SHA-1、文件长度及两端各 1 KiB 样本核验，未下载整片计算摘要。仅明确列入配置的发行版本会入库。MacCMS 则按作品 ID 和预期标题发现新增集数。

## 换线策略

同一发行文件的镜像共用一个播放器。Web 服务核对 Range 响应，从下一个未发送的字节接续。连续 2.5 秒平均速度低于 480 KiB/s 时，会预热备用镜像，每次浏览器请求最多预热一次、上限 8 MiB。读数停顿一秒时优先使用已对齐的备用数据，否则让两个镜像同时请求相同位置，先返回有效数据的一路继续，取消另一条。手动切镜像也保留原缓冲。

转发占用服务器带宽，不落盘。会话状态在进程内，多实例部署应让同一播放路径的请求到达同一个进程，反向代理应关闭该路径的响应缓冲。

中断时间超过可用缓冲仍会卡顿。不同编码的 MP4 或 HLS 通过浏览器直连，错误或长时间停滞后按播放时间恢复到下一条线路。所有线路都失败才显示重试。

## 源码开发与验证

API 使用 Rust stable、Axum、SQLx。Web 使用 React 19、React Router 8 SSR、TypeScript 7、Vite、Tailwind CSS、Base UI、Video.js 和 hls.js。接口生成工具单独使用 TypeScript 6。开发需要 Node.js 24 和 Bun 1.4.5。

```sh
export DATABASE_URL='postgresql://localhost/ianime'
cargo build --locked
target/debug/ianime-api
```

在另一个终端运行采集器，再启动前端。

```sh
cd apps/web
bun install --frozen-lockfile
bun run dev
```

更新接口、执行换线测试并生成生产构建。

```sh
cargo run --locked -p ianime-api -- --openapi > packages/openapi.json
(cd tools/openapi && bun install --frozen-lockfile)
(cd apps/web && bun run client && bun run typecheck && bun test tests/online.test.ts && bun run build)
```

[CI](.github/workflows/ci.yml) 使用隔离测试库、模拟双源和本地生成的两集《海风列车》，不依赖外部片源在线。用 `/usr/bin/python3 scripts/film.py` 生成 720p 和 480p HLS 需要 FFmpeg、PyGObject、librsvg 和 Pillow。安装 Python Playwright 和 Chromium 后，指定空白测试数据库运行 `bash scripts/smoke.sh`，会写入演示数据并验证打包后的实播、慢网、自动切线、重试、续播和连播。`scripts/check_online.py` 与 `scripts/cut-online.ts` 仅供独立的 Morevna 测试环境注入断流。

PR 和 main 均执行检查。仅 main 验收通过后交付 Linux 压缩包及 SHA-256 校验文件。工作流不连接生产环境。

## 许可证

代码使用 [GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0-only）。
