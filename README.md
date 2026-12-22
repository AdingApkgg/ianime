# ianime

在线动漫站。支持番剧检索、追番、分集播放、切换线路、断点续播和自动连播。观看进度保存在浏览器中。采集器把来源、元数据、线路和任务状态写入 PostgreSQL，视频只在线读取。

只收录日本动画。默认配置检索 [《葬送的芙莉莲》第一季](https://frieren-anime.jp/) 的前两集，通过 [AniList 条目 154587](https://anilist.co/anime/154587) 复核日本产地、日文原名和首播年份。元数据无法确认时暂停本次更新，保留已经核验的旧版。升级前未标明产地的记录保留在数据库，不进入公开目录、详情或播放接口。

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

在第二个终端进入解压后的 `ianime` 目录，让采集器连接同一数据库。首次运行用 `--enable-new` 登记并启用内置来源。常驻运行会每 10 秒检查调度，默认每 6 小时重新核验两条来源。

```sh
export DATABASE_URL='postgresql://localhost/ianime'
python3 -m venv .venv
.venv/bin/pip install -r tools/import/requirements.txt
.venv/bin/python tools/import/worker.py --enable-new tools/import/frieren.json
```

在第三个终端进入 `ianime/apps/web` 运行 `bun server.ts`。访问 [首页](http://127.0.0.1:3000/)、[播放第 1 集](http://127.0.0.1:3000/anime/frieren/1) 或 [采集管理](http://127.0.0.1:3000/dash/anime)。管理令牌只在当前页面内使用。对外服务请使用 HTTPS。

| 设置 | 作用 |
| --- | --- |
| `API_BIND` | API 监听地址，默认 `127.0.0.1:8080` |
| `API_ORIGIN` | Web 访问 API 的地址，默认 `http://127.0.0.1:8080` |
| `HOST`、`PORT` | Bun Web 监听地址和端口，默认 `127.0.0.1`、`3000` |
| `IANIME_MEDIA_PROXY` | Bun 访问镜像的可选代理，采集器使用标准 `HTTPS_PROXY` 环境变量 |
| `IANIME_RULE_PROXY` | 专用于访问 KazumiRules 的可选代理，未配置时使用进程网络设置 |
| `MEDIA_DIR` | 仅用于独立测试的公开样片目录。未设置时 API 关闭本地媒体路由 |

## 使用 Kazumi 规则

采集器读取 [KazumiRules 索引](https://github.com/Predidit/KazumiRules/blob/main/index.json)，按名称加载对应 JSON 并核对版本。解析器参照 [Kazumi 的 XPath 规则](https://kazumi.app/docs/rules/develop-rules/) 和 [API 解析实现](https://github.com/Predidit/Kazumi/blob/main/lib/services/plugin/api_rule_strategy.dart)。规则按配置启用，仓库发布的全部站点不会自动加入。示例用 giriGiriLove 的简中 MP4 和 lzizy 的 HLS，播放地址由规则实时发现，未写死视频链接。

```sh
.venv/bin/python tools/import/worker.py --list-rules
.venv/bin/python tools/import/worker.py --preview tools/import/xpath.example.json
.venv/bin/python tools/import/worker.py --preview tools/import/frieren.json
```

预览无需数据库，只检查作品身份、搜索、分集与线路数。它不会验证每条线路都能播放。[XPath 示例](tools/import/xpath.example.json) 专用于预览。实际入库使用 [完整来源配置](tools/import/frieren.json) 的结构，按作品复制到本地 `sources/`，再运行以下命令。

```sh
.venv/bin/python tools/import/worker.py tools/import/frieren.json sources/*.json
```

- `series` 填写 AniList 数字 ID、日文原名、中文标题、年份、站内 slug 和展示信息。不同季分别配置。按原话号归集，排除预告、花絮以及超过已知总集数的条目。示例用 `max_episode: 2` 只收前两话，去掉该字段即可跟踪全部正片。
- `rules` 每项使用唯一的 `id`，`rule` 填索引中的规则名。默认跟随 main，可用 `ref` 固定提交，也可用相对配置文件的 `rule_file` 加载本地规则。每次调度重新读取规则，在后台展示规则版本、检索和分集模式。多个来源并行运行，更小的 `priority` 优先。
- `site_hosts` 和 `media_hosts` 分别限制采集页面和媒体探测允许访问的 HTTPS 域名。只配置可使用的公开来源，播放地址对浏览器可见。HLS 需要跨域支持。不要在地址中放入私密凭据。
- 搜索默认使用站内标题，可设 `keyword` 和 `aliases`。按规范化后的完整标题匹配。多条同名结果可用 `source` 限定来源 ID 或链接。`checks` 逐项校验 API 详情字段，`roads` 选择线路。分集按数字、话号或 `episode_pattern` 的第一个捕获组识别。
- 支持 XPath 相对选择器、表单 POST、API 的 GET 和 JSON / 表单 POST、字段与数组 JSON 路径、分隔符和嵌套分集格式。直链优先，静态播放页可读取 video、source、公开播放器 JSON、单层 iframe，或用 `media_pattern` 的第一个捕获组提取地址。正则设有执行时限。未实现 WebView 脚本执行、验证码交互、去广告或受保护视频解密，依赖这些功能的规则可能只能列出剧集。
- 现有 [MacCMS 配置](tools/import/maccms.example.json) 也需要通过日漫校验。旧来源配置缺失 AniList ID 或日文原名时不会继续发布。

来源默认暂停，首次登记传 `--enable-new` 或在后台启用。加 `--once` 可立即检查一次所有启用来源。后台可以启停采集、排队同步、失败重试、上下架番剧和单集、开关线路。暂停采集保留已有内容，重新采集不会恢复人工下架的条目。

## 换线策略

默认两家在线源由浏览器直连，MP4 和 HLS 编码、片头及时长可能不同，自动换源时按播放秒数恢复，不能保证画面完全对齐。

对于已校验为同一发行文件的 Archive 镜像，共用一个播放器。Web 服务核对 Range 响应，从下一个未发送的字节接续。连续 2.5 秒平均速度低于 480 KiB/s 时，会预热备用镜像，每次浏览器请求最多预热一次、上限 8 MiB。读数停顿一秒时优先使用已对齐的备用数据，否则让两个镜像同时请求相同位置，先返回有效数据的一路继续，取消另一条。手动切镜像也保留原缓冲。

转发占用服务器带宽，不落盘。会话状态在进程内，多实例部署应让同一播放路径的请求到达同一个进程，反向代理应关闭该路径的响应缓冲。

中断时间超过可用缓冲仍会卡顿。所有线路都失败才显示重试。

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

[CI](.github/workflows/ci.yml) 使用隔离测试库、模拟双源和本地生成的两集《海风列车》，不依赖外部片源在线。用 `/usr/bin/python3 scripts/film.py` 生成 720p 和 480p HLS 需要 FFmpeg、PyGObject、librsvg 和 Pillow。安装 Python Playwright 和 Chromium 后，指定空白测试数据库运行 `bash scripts/smoke.sh`，会写入演示数据并验证打包后的实播、慢网、自动切线、重试、续播和连播。`scripts/check_online.py` 用于已运行的隔离验收环境，需要默认两集双源数据和 `PORT`、`IANIME_ADMIN_TOKEN`、`EVIDENCE`。它检查桌面或 `MOBILE=1` 模拟视口下的实际解码、手动切换、模拟媒体错误后自动换线和刷新续播。`IANIME_TEST_DEMO=1` 仅供样片隔离测试使用。

PR 和 main 均执行检查。仅 main 验收通过后交付 Linux 压缩包及 SHA-256 校验文件。工作流不连接生产环境。

## 许可证

代码使用 [GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0-only）。
