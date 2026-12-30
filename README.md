# iAnime

[在线站点](https://anime.saop.cc) · [Arch 生产部署和热门榜说明](deploy/README.md)

在线动漫站。支持番剧检索、追番、分集播放、切换线路、断点续播和自动连播。观看进度保存在浏览器中。采集器把来源、元数据、线路和任务状态写入 PostgreSQL，视频只在线读取。

只收录日本动画。示例配置覆盖 [《葬送的芙莉莲》第一季](https://frieren-anime.jp/story/1st/) 第 1 至 28 集和当季新番，通过 [AniList](https://anilist.co/anime/154587) 复核日本产地、日文原名和首播年份。元数据无法确认时暂停本次更新，保留已经核验的旧版。升级前未标明产地的记录保留在数据库，不进入公开目录、详情或播放接口。

## 热门榜采集

[生产部署说明](deploy/README.md) 包含榜单快照、增量同步、后台补线、按需解析和恢复步骤。每个站点独立维护分页进度，已绑定的站内条目按外部 ID 追更。可播分集直接播放，待解析分集由用户点选，解码通过后进入播放页。下文的季番采集器仍可独立使用。

### 站内网址和目录

首页用 `/`，搜索用 `/?q=番名`。番剧库、放送表、追番和历史分别在 `/library`、`/schedule`、`/following` 和 `/history`。详情用 `/{目录序号}`，播放用 `/{目录序号}/{站内集号}`。序号只追加，换榜不改号。原 `/anime/{slug}`、分集分享及 `/weekly` 通过 308 转到新地址。用户记录和评论仍使用原键。无正式目录的本地演示保留 slug。

[扩充全站日漫目录](deploy/README.md#扩充全站日漫目录)使用 Bangumi 归档。收录、分集对照、来源匹配和实播是独立状态。没有正片证据的条目只展示资料。

### 分集与旧线路复核

用 [Bangumi 分集目录](https://github.com/bangumi/api/blob/master/open-api/v0.yaml) 的条目、章节 ID 和正篇集号核对站内分集。遇到跨季累计编号、海外拆分版或上下集，逐话核对片内标题和版本。只有核实过的位置、时长与入口摘要才能写进 `tools/import/chapter_editions.json`。来源顺序、入口或片长改变后暂停该条发布。

旧线路修正需要独立保存的核对表。按 `tools/import/reviewed_repair.py` 的 `Review` 字段提供实际播出章节、目标章节、旧线 ID、清单摘要和两份标题截图摘要。先核对原始截图，命令只校验记录一致性和实际解码。表、数据库备份、回执均保存在私有目录。每条切换独立提交，部分失败时按日志与数据库状态核对，勿整批重放。

```sh
# 检查当前绑定和线路，不修改数据
python3 tools/import/reviewed_repair.py "$PLAN"
# 先验播，写修前快照，在同一事务中停用旧线并发布替代线
python3 tools/import/reviewed_repair.py "$PLAN" --apply "$NEW_PRIVATE_DIR"
# 仅当两条线路与切换回执逐字段一致时才恢复旧线
python3 tools/import/reviewed_repair.py "$NEW_PRIVATE_DIR/$OLD_ID.after.json" --rollback "$RECEIPT_SHA256"
```

如果来源已有永久绑定，替代集是片长基准不变的单条公开 HLS，可以在预检和提交时都加 `--lines-only`。它会直接对照现有目录和地址摘要，验播后只停用清单指定的旧播放记录，插入同集的新播放记录。两步共用一次事务。来源、绑定、候选、章节和分集时长保持不变。未绑定、来源暂停、地址已占用或有在途任务时会中止该条。回滚仍使用上述命令。

### 核验公开站外播放器

站外线路使用[哔哩哔哩官方外链播放器](https://player.bilibili.com/)。补缺清单在 `tools/import/embedded_players.json`，已有主线的备选清单在 `tools/import/embedded_backups.json`。两份清单都随 Web 构建，接口不能指定任意嵌入地址。用户需要手动点播和选集。站外播放时可手动标记看完，站内不提供这类线路的下载、自动续播或自动连播。

在已导入正篇目录、安装 Chromium 和采集依赖的环境中运行。默认只核验章节标题、视频身份、时长、起播和两次跳转。写入前请确认这一版 Web 已包含同一份清单。补缺仅适用于仍未登记任何线路、保持默认片长且没有在途任务的分集。回执目录必须是新建的私有路径，保留命令输出的摘要。回滚会停用新增线路、恢复原片长，若已有其他变更则中止。

```bash
python3 tools/import/embedded.py
python3 tools/import/embedded.py --apply "$NEW_PRIVATE_DIR"
python3 tools/import/embedded.py --rollback "$NEW_PRIVATE_DIR/after.json" "$RECEIPT_SHA256"
```

给已有正片补备线时，先逐话核对放送目录、片内的各篇内容和不同版本的剪辑差异。合集需要同时固定稿件、分 P 序号和公开 CID，逐篇验播。核对主线的章节和地址摘要后，按话号明确指定范围。以下命令以《哆啦A梦》第 23、58 话为例。

```bash
python3 tools/import/embedded_backup.py --episodes 23 58 --inspect
python3 tools/import/embedded_backup.py --episodes 23 58
python3 tools/import/embedded_backup.py --episodes 23 58 --apply "$NEW_PRIVATE_DIR"
python3 tools/import/embedded_backup.py --rollback "$NEW_PRIVATE_DIR/after.json" "$RECEIPT_SHA256"
```

首条命令只核对数据库。正式写入会重新验播，在同一事务中复查主线、保存快照并追加备线。上下篇需要全部通过，切到备线后可手选分篇。回滚仅停用本次新增且未发生变化的备线，保留验播记录、原有线路和分集时长。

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

在第二个终端进入解压后的 `ianime` 目录，让采集器连接同一数据库。使用具备 Chromium 沙箱支持的非 root 用户。首次运行用 `--enable-new` 登记并监测仓库来源。保留该选项持续接入新番，已手动暂停的来源保持暂停。

```sh
export DATABASE_URL='postgresql://localhost/ianime'
python3 -m venv .venv
.venv/bin/pip install -r tools/import/requirements.txt
.venv/bin/playwright install chromium
.venv/bin/python tools/import/worker.py --enable-new tools/import/season.json tools/import/frieren.json
```

在第三个终端进入 `ianime/apps/web` 运行 `bun server.ts`。访问 [首页](http://127.0.0.1:3000/)、[播放第 1 集](http://127.0.0.1:3000/frieren/1) 或 [采集管理](http://127.0.0.1:3000/dash/anime)。管理令牌只在当前页面内使用。对外服务请使用 HTTPS。

| 设置 | 作用 |
| --- | --- |
| `API_BIND` | API 监听地址，默认 `127.0.0.1:8080` |
| `API_ORIGIN` | Web 访问 API 的地址，默认 `http://127.0.0.1:8080` |
| `HOST`、`PORT` | Bun Web 监听地址和端口，默认 `127.0.0.1`、`3000` |
| `IANIME_MEDIA_PROXY` | Bun 访问镜像的可选代理，采集器使用标准 `HTTPS_PROXY` 环境变量 |
| `IANIME_RULE_PROXY` | 访问 KazumiRules、bangumi-data 的可选代理，未配置时使用进程网络设置 |
| `IANIME_SITE_PROXY` | 采集时可选的本机 HTTP 代理。仅支持回环地址，向代理请求连接已经检查过的公网 IP，保留 TLS 校验 |
| `MEDIA_DIR` | 仅用于独立测试的公开样片目录。未设置时 API 关闭本地媒体路由 |

## 当季发现与追更

[季度配置](tools/import/season.json) 按日本时间切换冬、春、夏、秋四季。每 15 分钟刷新 AniList 放送进度，只选择日本出品、非成人、已经播出的 TV、TV_SHORT 和 ONA。缺少时长或已播证据时等待下次刷新。按 AniList ID 或唯一日文原名从 [bangumi-data](https://github.com/bangumi-data/bangumi-data) 补译名。同名冲突、季数不符或源站指明其他产地时不自动合并。

当季默认配置 GiriGiri、量子、DM84、7sefun、cyfz、WYDM 和 akianime，其中后两套允许使用索引外的规则。常驻进程还会继续检查曾为该作品提供过可播放线路的规则。每 10 秒检查到期任务，新番每小时检查一次，芙莉莲每 6 小时检查一次。跨季连载继续追踪。分集从最新已播集向前补，未匹配或未通过解码的集数不会出现在前台。首页展示当季已入库的作品，后台可查已播、待补和下次放送时间。

### 独立在线目录

`season.json` 的 `catalogs` 接入 DM7GO、海星动漫、Miruro、Anispy、ANIMOTVSLASH 和 KADR，复用站内的 XPath、浏览器解析和按集验收。独立来源的 ID 带 `external-`，仅跟踪已逐部核对的公开详情页。规则仓库暂时无法加载时，这些目录仍可单独采集。要仅检查独立目录，可在配置副本里将 `rules` 设成空数组，不加 `--sweep`。

每次核对 AniList ID、日本产地、非成人标记、日文原名和首播年份。目录还要符合绑定的片名、年份和作品路径。DM7GO 与海星要求标明日本，Miruro 按唯一页面、完整标题和年份核验，页面提供 AniList ID 时还要与追踪项一致。每集仍须经过时长、首帧及跳转检查。不同站点返回同一媒体路径时只计一条。音轨与字幕按来源实际提供的版本播放。

Miruro 仅启用指定域名的短时 MP4。先启动新版 API 完成数据库迁移，再启动采集器。采集器每 10 分钟检查一次，距离 `exp` 到期不足 15 分钟会重新解析。刷新失败时只保留旧地址到其原定有效期。即使采集器暂停，过期线路也会自动从公开接口隐藏。配置和日志不保存签名链接，运行中的播放器通过接口获取有效地址。

Anispy 的目录有时会预先列出多集。采集时核对详情页的规范地址、标题和当前作品的首播年份，再校验分集按钮的编号、作品路径和已播上限。只使用页面实际请求、上游匹配的 HLS 清单。该站没有给出明确的到期时间，因此用 `max_age_minutes` 将每次验证结果的有效期限制在 30 分钟，按 10 分钟间隔轮询。若同时配置了上游有效期，取较早的截止时间。即使仍在有效期内，源站也可能提前失效。

ANIMOTVSLASH 按完整片名、日文别名、发行年份和分集路径区分正篇、迷你剧场与先导片。迷你剧场的分集时长参考[万代频道](https://www.b-ch.com/titles/9924/006)，保留原有解码时长校验。KADR 还核对播放按钮的标题与集号，点击后根据媒体响应确认 HLS 类型，按 10 分钟间隔轮询，线路有效期上限为 30 分钟。浏览器报告 `net::ERR_NETWORK_CHANGED` 时，采集器对中断的步骤重试一次。来源拒绝访问时仍暂停采集该规则。

同一目录提供不同媒体服务时，`alternate.episodes` 按 AniList ID 指定已核对的集号。备用线路沿用原目录的作品、年份和分集校验，独立验播和刷新。双线共用详情页，目录故障可能同时影响两条线路的刷新。

- 《猫猫のひとりごと》第三季第 1 集可从 KADR 的原声选项加载 Fenix 主清单。采集器校验路径中的 `ep001`，拒绝串集、音频子清单和缺少签名参数的地址。原声与默认配音不同。
- 《JKダークサモナーとデキ……ていない!?》第 1 集将 Videas HLS 和 Rumble MP4 分开。其他集保持原来的域名范围，避免误关只有 MP4 的分集。两个版本的清晰度和片头长度可能不同。

首次补库或需要重新发现来源时，可单次检查整份 KazumiRules 快照，包括索引外规则。在常驻采集器使用的同一环境中执行以下命令。

```sh
.venv/bin/python tools/import/worker.py --once --sweep --enable-new tools/import/season.json
```

全仓检查先按 `probe_titles` 搜索，未命中、需要交互验证或未通过安全检查的规则会跳过。命中的规则还需逐部匹配，按集验证播放。部分源失败时命令可能返回非零，已验证的分集独立保留。遇到拒绝访问或限流时，采集器会暂停该规则一小时。可改用 `--preview --sweep` 只检查匹配。

`target_lines` 默认为 2。不同作品可并行采集，同一作品优先检查索引内规则。近 24 小时内已有足够不同来源通过解码的集数会跳过，同集仅查询参数不同的媒体地址不重复入库。人工停用的线路不计入目标。用 `--once --recheck` 强制复测。

`keywords` 只缩短搜索词，仍须唯一匹配正式片名或别名。`episode_offsets` 只对明确列出的作品与规则生效，最小话号必须恰好等于偏移加一。合并多个赛段的目录使用 `combined` 指定标题、规则和完整话号范围，范围长度须与 AniList 总集数一致。例如[《飙马野郎》](https://jojo-portal.com/anime/sbr/story/)后两个赛段在合并目录中取第 2 至 12 集，映射为该条目的第 1 至 11 集。

季度配置可按 AniList ID 指定额外的 `aliases` 或按集指定 `episode_info`。例如 [《佐佐木与文鸟小哔》第二季第 1 集](https://www.hulu.jp/sasaki-and-peeps-season2?season_id=1535294) 是 47 分钟加长集，[《僵尸搜寻中》第 9 集](https://tver.jp/episodes/epe6vmdl41) 的发行页标注 24 分钟。分集设置只覆盖该集的预期时长，仍须通过解码与跳转检查。

《苍蓝传承》的[第 11 集](https://tv.apple.com/jp/episode/%E3%82%B7%E3%83%8A%E3%83%A2%E3%83%B3%E5%91%B3%E3%81%AE%E3%83%9E%E3%83%88%E3%83%AC%E3%83%BC%E3%83%8C/umc.cmc.6molqn83ur8fsuy2vrqv8qfic?showId=umc.cmc.1ex3rh5550nfwc605wengxizc)和[第 12 集](https://tv.apple.com/jp/episode/%E3%82%A6%E3%82%A7%E3%83%AB%E3%82%B7%E3%83%A5%E3%82%B7%E3%82%A7%E3%82%BF%E3%83%BC/umc.cmc.6mmz5gs1m9lwi9sq5i8cfyqz2?showId=umc.cmc.1ex3rh5550nfwc605wengxizc)分别按 25、26 分钟核验。对已入库分集，只有原时长仍是 AniList 的整季默认值、所有可用线路的解码记录都符合新时长时，采集器才会在发布同一事务内更新时长。缺少证据或版本冲突时保留原记录。

增量模式 `incremental: true` 下，每集独立验证并提交。默认 24 小时内跳过已经成功的集数，可以用 `refresh_hours` 调整。单次更新用 `--once`，需要对已入库分集提前重新解码时加 `--recheck`。搜索无结果或单集探测失败时保留已有线路。外部源可能临时失效，追更依赖采集进程持续运行。

## 使用 Kazumi 规则

采集器参照 [Kazumi 的 XPath 规则](https://kazumi.app/docs/rules/develop-rules/)、[API 解析](https://github.com/Predidit/Kazumi/blob/main/lib/services/plugin/api_rule_strategy.dart) 和 [WebView 视频嗅探](https://kazumi.app/docs/architecture/video-parser/)。示例的 `discover` 设为 `repository`，从 [KazumiRules](https://github.com/Predidit/KazumiRules) 的同一份快照读取根目录规则文件，包含上游已弃用的旧规则。旧站可能已换域或停止维护。只跟踪官方发布的规则时改用 `index`。移除 `discover` 则只检查手动配置的 `rules`。

自动发现时，`rules` 按规则名提供额外约束和优先级。示例保留 GiriGiri 和量子的作品 ID、域名和线路。其他来源从规则声明的站点检索。先核验 AniList 日本产地、原名和年份，再完整匹配片名与话号。遇到与已有来源相同的媒体地址就尝试下一条。所有发布的集数均须在独立浏览器环境中实际解码、符合预期时长且能跳转续播。关闭增量模式或执行 `--audit` 时，要求同一条线路覆盖第 1 集至 `max_episode` 且全部通过。后台可查看未接入原因与上次通过的清晰度。

```sh
.venv/bin/python tools/import/worker.py --list-rules
.venv/bin/python tools/import/worker.py --preview tools/import/xpath.example.json
.venv/bin/python tools/import/worker.py --preview tools/import/frieren.json
.venv/bin/python tools/import/worker.py --audit tools/import/frieren.json
```

`--preview` 只检查作品身份、搜索、分集与线路数。`--audit` 会联网试播，两者都不写库。单次检查发现失败会返回非零状态，已通过的结果仍然有效。[XPath 示例](tools/import/xpath.example.json) 专用于预览。实际入库使用 [完整来源配置](tools/import/frieren.json) 的结构，按作品复制到本地 `sources/`，再运行以下命令。

```sh
.venv/bin/python tools/import/worker.py tools/import/frieren.json sources/*.json
```

- `series` 填写 AniList 数字 ID、日文原名、中文标题、年份、站内 slug 和展示信息。不同季分别配置。按原话号归集，排除预告、花絮以及超过已知总集数的条目。自动发现默认验收前两集。用 `max_episode` 指定要连续验收的集数。
- `rules` 每项使用唯一的 `id`，`rule` 填索引中的规则名。默认跟随 main，可用 `ref` 固定提交，也可用相对配置文件的 `rule_file` 加载本地规则。每次调度重新读取规则，在后台展示规则版本、检索和分集模式。多个来源并行运行，更小的 `priority` 优先。
- `site_hosts` 和 `media_hosts` 分别限制采集页面和媒体探测允许访问的 HTTPS 域名。只配置可使用的公开来源，播放地址对浏览器可见。HLS 需要跨域支持。不要在地址中放入私密凭据。
- 搜索默认使用站内标题，可设 `keyword` 和 `aliases`。按规范化后的完整标题匹配。多条同名结果可用 `source` 限定来源 ID 或链接。`checks` 逐项校验 API 详情字段，`roads` 选择线路。分集按数字、话号或 `episode_pattern` 的第一个捕获组识别。
- 支持 XPath、表单、API、JSON 路径、分隔符和嵌套分集。静态解析可读取 video、source、公开播放器 JSON、单层 iframe，或用 `media_pattern` 的第一个捕获组限时匹配地址。
- 自动发现或手动开启 `webview: true` 时，直链优先。规则开启 `useWebview` 的播放页由 Playwright Chromium 执行，观察 iframe、video、source 和网络请求。新上下文用项目的 hls.js 或原生 MP4 试播，不携带来源页面的登录态。源码运行需先在 `apps/web` 完成 `bun install --frozen-lockfile`。浏览器与发现过程的站点请求经过临时本地通道，限制为公网 443 端口。需要验证码、访问被拒、仅在原站可播的来源不会自动接入。
- 现有 [MacCMS 配置](tools/import/maccms.example.json) 也需要通过日漫校验。旧来源配置缺失 AniList ID 或日文原名时不会继续发布。

来源默认暂停，首次登记传 `--enable-new` 或在后台启用。加 `--once` 可立即检查一次所有启用来源。后台可以启停采集、对已绑定的来源排队同步、上下架番剧和单集、开关线路。暂停采集保留已有内容，重新采集不会恢复人工下架的条目。

## 换线策略

在线源由浏览器直连，MP4 和 HLS 编码、片头及时长可能不同，自动换源时按播放秒数恢复，不能保证画面完全对齐。
HLS 清单加载失败时直接尝试本集下一条线路。当前标签页会在 5 分钟内优先选择其他可用主机。仍可手动选择原线路，成功播放后恢复其优先级。播放器只记录主机名和到期时间。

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

在隔离库中运行 `PORT=3000 EVIDENCE=已有输出目录 python3 scripts/check_season.py` 可核验首页、季度列表、28 集站内起播与跳转，再抽查三部新番。可用 `CHECK_KEYS=1,14,28` 单独复测指定集。脚本仅保留截图和解码结果。

PR 和 main 均执行检查。仅 main 验收通过后交付 Linux 压缩包及 SHA-256 校验文件。工作流不连接生产环境。

## 许可证

代码使用 [GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0-only）。
