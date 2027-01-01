# iAnime 生产部署

线上站点为 [anime.saop.cc](https://anime.saop.cc)。在 Arch 的 `~/ianime` 下运行独立 Compose 项目。Cloudflare Tunnel 只把这个域名送入 Caddy，未匹配的主机返回 404。Web 和 API 走容器网络，Caddy 和 PostgreSQL 的宿主机端口只监听回环地址。

发布后用 `python3 scripts/check_chapters.py` 只读验收线上正篇目录。它检查四部重排作品的 JSON、章节唯一性、顺序及重点话号，不登录、不触发解析和播放。公网实测与 CI 的本地测试分开运行。

Cloudflare 的 [Browser Integrity Check](https://developers.cloudflare.com/waf/tools/browser-integrity-check/) 可能对默认的 Python 请求返回 HTTP 403 和错误码 1010。巡检使用带项目地址的真实客户端标识。若仍被拒绝，保留状态和 Ray ID 排查，勿以其他客户端重试代替巡检通过。浏览器验收应在详情页加载完成后展开“Bangumi 正篇目录”，核对目录内容及同源请求的状态。

## 发布包与数据

在 Linux 构建机按 CI 完成 Rust 和 Web 构建。用 `bash scripts/bundle-web.sh /path/to/new-build` 产生精简 Web 包，目标目录需要是新目录。通过 rsync 将 API、Web 包和校验文件传到发布目录并核验 SHA-256。

热门目录以 [Bangumi 官方归档](https://github.com/bangumi/Archive) 的 subject.jsonlines 为准。校验官方 ZIP 的 SHA-256 后，配合 [bangumi-data](https://github.com/bangumi-data/bangumi-data) 的 dist/data.json 生成。

```sh
python3 tools/import/popular.py dump.zip data.json popular.json
```

取动画条目中带日本标签、非成人、有首播年份的前 1,200 部。按想看、看过、在看、搁置、抛弃五项人数之和降序排列，同分按 Bangumi ID 排序。首发使用 2026-12-22 的归档。近期热度榜和评分排名不参与排序。目录与数据库分离，前端按 slug 合并，用户可追番，已有入口的分集支持按需解析，只有通过解码验证的线路才显示为可直接播放。

## 目录与启动

- 项目根目录存放 compose.yaml、Caddyfile 和权限 600 的 .env。RELEASE 指向独立版本目录名。POSTGRES_PASSWORD 和 IANIME_ADMIN_TOKEN 分别使用独立随机值，均不写入代码。
- releases/$RELEASE 下放置 ianime-api、解压得到的 web 目录、popular.json，以及采集器 tools/import 和 apps/web/node_modules/hls.js/dist/hls.min.js。
- secrets 目录仅放当前隧道的 tunnel.json 和 tunnel.yml。配置采用 protocol 为 auto，credentials-file 为 /etc/cloudflared/tunnel.json，入口为 anime.saop.cc 到 http://caddy:80，末尾为 http_status:404。
- 执行 `docker compose config --quiet` 和 `docker compose up -d --wait`。先用带 Host 请求头的回环地址检验目录、可播详情和后台鉴权，再检查 tunnel 连接并绑定代理 CNAME。已有版本回滚时改回原 RELEASE，再执行 Compose 更新。数据库卷独立保留，结构不兼容时先检查迁移。
- 宿主机的 .venv 使用 tools/import/requirements.txt，需支持 Chromium 沙箱和对应 Playwright 浏览器。若使用离线依赖，可将按宿主机 Python ABI 解析的 wheel 内容放在版本下的 runtime，使用系统 Node。要复用现有的 Chromium，可在 .env 设置 IANIME_CHROMIUM 为已验证的可执行文件路径，浏览器沙箱始终启用。采集器从环境读取数据库地址，不在日志打印凭据。

## 初始化与追更

在发布目录运行。命令继承服务使用的 DATABASE_URL、PYTHONPATH 和 Chromium 设置。首次导入使用生成 popular.json 时的同一份 bangumi-data。快照、原始规则、采集日志和密钥留在私有工作目录，勿提交。

```sh
python3 tools/import/catalog_snapshot.py popular.json /path/to/data.json /path/to/new-snapshot
python3 tools/import/source_index.py --catalog /path/to/new-snapshot/catalog.json \
  --media /path/to/new-snapshot/media.json --pages 8
```

### 多榜目录

旧目录已上线时保留原来的 `position` 和作品 ID，新条目只追加。首页和番剧库的 `board=trends|rank|collects` 分别使用热度、排名和收藏名次。每榜按输入顺序去重、排除非日漫及成人内容，再顺延取满 240、1200、1200。三榜共享同一个作品页和分集库。

配置 `IANIME_POPULAR` 后，Web 进程只缓存公开列表。12 秒内复用上次结果，12 至 30 秒内访问可先读上一份列表，同时触发一次更新。30 秒后请求会等待更新完成。多个请求共享同一次更新。目录接口返回 5xx 时，可在原结果 90 秒的有效期内沿用旧列表并退避 5 秒。过期或首次失败时展示已审核的离线目录。分集详情、播放地址和用户数据均不使用这份缓存。

三榜快照同时从 bangumi-data 补充放送资料。单独升级旧快照可运行 `python3 tools/import/schedule.py previous/popular.json data.json snapshot/popular.json`。只接受日语、Bangumi ID 唯一且日本首播年份吻合的记录。此步骤不改作品、榜单、播放绑定或数据库，发布时将新目录和 Web 构建放入同一个版本。

首页和 `/?season=current` 以日本首播日划分季度。`/schedule` 以北京时间周一为起点，按作品的 P7D 周播规则计算本周预计时间。没有完结日期的周播作品只在首播季推算。放送平台是历史收录信息，站内可看集数取自验播结果。测试包的 `scripts/smoke.sh` 同时检查演示播放和三榜页面，避免只测到演示分支。

重建榜单需要保留每个来源的抓取日期和分页响应。以下文件放在同一快照目录。第 1 页用表中名称，后续页在扩展名前加偏移量，如 `subjectsrank-50.json`。只有页码和长度完整的结果才能参与发布。

| 文件名 | 内容 |
| --- | --- |
| subjects.json | 校验过的 Bangumi Archive 中动画条目的 JSON 数组，包含原始地区标签和分级 |
| kazumi.json | Kazumi 的 Bangumi 热度缓存 `/kazumi/v1/popular/subjects`，每页 24。记录缓存更新时间，可能晚于网页 |
| subjectsrank.json | Bangumi `GET /v0/subjects?type=2&sort=rank`，每页 50 |
| searchheat.json | Bangumi `POST /v0/search/subjects`，空关键词、动画类型、排除 NSFW、按 `heat` 即收藏人数排序，每页 20 |

```sh
python3 tools/import/chart_snapshot.py previous/catalog.json data.json snapshot
python3 tools/import/chart_index.py snapshot/catalog.json snapshot/media.json
```

如果收藏搜索结果提前截断，给第一步添加 `--archive-collects`，整榜改用同一份 Bangumi 归档的想看、看过、在看、搁置和抛弃人数之和。此时不需要 `searchheat.json`。

在两步之间按 `identity.reviewed` 的 AniList ID 分批调用 `identity.fetch_media`，用 ID 到媒体对象的 JSON 字典生成 `snapshot/media.json`。已有有效身份始终沿用数据库记录。番剧目录和三榜名次在同一事务发布。相同名次重复导入沿用当前版本，换榜保留历史快照，查询最新版本取 `chart_snapshot` 最大 ID。前端用同一批次的 `snapshot/popular.json`。随后运行采集器的 `--revisit-unmatched`，新片仅在身份和播放入口核验通过后进入验播队列。

### 采集来源

[TvTFun 公开目录对照](tvtfun-review.md) 记录了按 Bangumi 章节 ID 核对累计话号与季内号的方法，以及同一线路挂多条资源时的去重样本。

#### Bangumi 分集与在线源

运行 `source_index.py` 时，采集器自动维护 `bangumi_schedule`、`bangumi_chapter` 和 `bangumi_retry`。每轮默认刷新至多 6 部，连载优先。已有完整分页快照时，在已初始化的版本目录执行以下命令。两个目录分别存放按作品 ID 分组的 `<subject_id>.json.gz` 数组，API 目录可省略。先核归档的发布摘要，API 快照需包含该作品所有分页。

```sh
python3 tools/import/source_index.py --chapter-archive /path/to/archive --chapter-api /path/to/official
```

保留 `sort`（累计号）、`ep`（季内号）、章节 ID、类型、放送日期与来源位置。仅把唯一、已播的正篇关联到原有站内分集，SP 和重号分别留作参考与复核。归档缺少季内号时，只对从 1 开始且与完整季总数一致的目录同号关联。更新失败保留上一次完整目录。已绑定的条目保留站内 ID、评论与播放进度。

采集和目录 API 共用[放送日期核对表](../tools/import/broadcast_dates.json)。作品与章节 ID 下依次记录季内号、累计号、归档旧日期和日本节目表日期。仅在这四项身份和旧日期全部吻合时，才用核对日期判断是否已播并在目录展示。保留数据库中的原始日期，上游更改日期或编号后旧规则自动失效。更新表时同步构建 API 和打包采集脚本。

日期以电视台当地节目表为准，凌晨节目沿用节目表标注日。《军曹》参考[东京电视台](https://www.tv-tokyo.co.jp/anime/keroro2/story01_26.html)和[制作方月表](https://www.bn-pictures.co.jp/keroro/schedule/index.html)，第七季两种长度的播出版取最早排期。第 250 话采用[分集记录](https://www.mau2.com/anime/kerorogunsou-5/ep/250)和[季度表](https://thetvdb.com/series/sgt-frog/seasons/official/5)一致的 2009-02-14。其余个别勘误见[朝日电视台](https://www.tv-asahi.co.jp/doraemon/story/0026/)、[东京电视台第 362 话](https://www.tv-tokyo.co.jp/anime/naruto/sp/episodes/episodes13/)、[第 664 话](https://www.tv-tokyo.co.jp/anime/naruto/sp/episodes/episodes37/index.html)及[读卖电视台](https://www.ytv.co.jp/conan/archive/k20270109.html)。

详情页和播放页展开「Bangumi 正篇目录」时才请求 `GET /api/v1/series/{slug}/chapters`。接口核对已上架日漫、目录身份和所属作品。已经关联的正篇须对应同一站内分集和季内号。尚无站内记录的已确认正篇可显示为「暂无入口」。隐藏、重号、撤回、未播和其他类型的章节不进入菜单。目录未初始化时接口返回空列表，旧 API 缺少此接口时仍可照常选集。

选择「播放」或「解析」只使用站内已有的季内号。累计号用于对照，章节 ID 链接到 Bangumi。展开目录、筛选暂无入口或切换顺序均不触发验播，连播和续播也不会越过空缺。目录里的正篇数量只表示可核对编号的条目数，不代表作品总集数或可播集数。

[《乌龙派出所》](https://animestore.docomo.ne.jp/animestore/ci_pc?workId=20622)和[《我们这一家》旧版](https://animestore.docomo.ne.jp/animestore/ci_pc?workId=11092)有部分正篇与日本 d 动画商店编号不同。仅在同部作品内日文题名双向唯一对应，且章节 ID、季内号与累计号均相符时，[对照表](../apps/web/app/lib/official-number.ts)才会提示异号。题名比较采用 NFKC、忽略大小写与标点，保留数字。更新时按官方分卷逐话核实，不从相邻记录推算缺项。提示不生成播放地址，不参与线路统计。

AGE 和电影天堂各自维护增量游标。AGE 只解析公开、未受限的播放组，同时检查日文原名、作品类型、所选线路和页面话号。电影天堂只取日本动画详情中的 `dyttm3u8` 组。两者都要通过章节、上游去重、跨域、实际片长、首帧和跳转解码检查。用户手动选线及最后一条 HLS 线路为冷清单预留较长时间，自动首选仍可快速切走。

对于 HTML 来源，`reviewed_repair.py --lines-only` 仅接受已复核的电影天堂整话直链。预检和正式执行各自会联网读取一次对应的公开详情页，同批同一作品共用该次快照。工具核对完整播放组、已审章节与固定入口，再在写锁内复查绑定和来源版本。详情拒绝访问时停止。详情变化或分集有歧义时保留原线。AGE 播放页、临时地址和未核实的拆分段不能走这条路径。

《柯南》修复归档含原始播放线快照、索引、前后回执和 `regular-after-48.json`。在备份原机运行 `python3 -I -B tools/import/check_repair_backup.py "$BACKUP" "$ARCHIVE_SHA256" --baseline "$BASELINE"`，传入预先留存的归档摘要和对应版本的 `chapter_editions.json`。脚本只读内存，校验包内文件清单、逐行回执关联和第 48 批后的常规正篇增量，不解包、不连接数据库。归档与旁置摘要一起损坏或被替换时，单靠旁置摘要无法证明来源。请将原始清单地址与回执保留在私有目录。

单条回滚前，保留同目录下的 `.before.json` 和 `.after.json`，用切换时记录的后者摘要运行 `python3 tools/import/reviewed_repair.py "$AFTER_FILE" --check-rollback "$AFTER_SHA256"`。此命令在只读事务内核对两份回执、分集发布状态、来源开关和新旧线路的完整记录，不请求媒体。通过只代表查询当时符合回滚条件。获准实际回滚时用同一文件和摘要，将选项换成 `--rollback`，写入事务仍会再次核对。

后台的“独立双线”要求两条有效线路的来源方、站点、清单主机和去掉临时参数后的地址均不同。`coverage.dual_hls` 只计至少有一对独立 HLS 的分集。`coverage.dual_embed_required` 只计所有独立组合都依赖站外播放器的分集。其他格式的直连组合也可能满足独立性，因此这两项之和可以小于总数。额外的站外入口不影响已有双 HLS 的分类。两份清单都经过本站代理时，后台按相同主机处理，实际分片来源需另查。新 Web 遇到旧 API 会隐藏拆分数字。

重复播出、拆条或错序的长篇使用 `chapter_editions.json` 逐话记录。数组依次为来源位置、Bangumi 章节 ID、当前发行版参考秒数、实测毫秒数、播放组 SHA-256、可选的原自动片长。目录、入口摘要或实测时长不符时暂停该候选。未登记的片段不得按位置顺推。可参考[电视台水田版分集表](https://www.tv-asahi.co.jp/doraemon/story/bk/?y=2009)。

### 各来源的正篇位置

站内选集和观看进度始终使用同一个 Bangumi 正篇。一个来源可能删掉特番，另一个来源又在中段插入重播。以《乌龙派出所》为例，茅台标 302 的内容是日版 303，魔都标 302 的内容是日版 304。不能由这两条记录推导未核实的 301 或 303。

对已核准的同一话，先在片头、转场两侧、片中和片尾比对实际画面。若两版的剪辑不同，保留原进度坐标，给新入口配置换算表。运行 `scripts/bundle-web.sh` 时，可将 `IANIME_TIMINGS` 设为该表的绝对路径。也可在部署机将表放入 `web/lineTimings.json`，权限 600，随 Web 版本切换。保留其余已核定的记录，回滚时同时恢复旧表。

如意剪辑版的独立插入段可用 `tools/import/edition_playlists.py` 的 `reviewed_vod` 处理。先用两版画面确定正篇、切点和前后场景，将已核定的媒体清单 URL 摘要、原文摘要、分片总数、断点组号（从 1 开始）、起始毫秒和组内每片毫秒写入私有的 `ReviewedInterval` 记录。复核时传入实际媒体清单地址、未改写的清单原文和该记录。只接受固定主机下的明文 VOD，任一摘要或边界变化都须重新核验。

以生成文本 UTF-8 字节的 SHA-256 命名 `web/build/client/media/editions/<摘要>.m3u8`，只发布这份索引。原入口在来源位置表里只作观测，避免自动采集将它重新添加到播放器。校时按新索引的完整分片表生成，已排除的区间不能再次计入 `cuts`。对照原始分片次序、转场两侧、片尾和离线索引后再启用。视频分片仍从原 CDN 获取。

表为 JSON 数组。每项包含 `slug`、站内话号字符串 `key`、完整入口的 SHA-256 小写十六进制 `entry`、分片数组 `parts` 和转场数组 `cuts`。分片按 HLS 点播清单原序记录 `[起点毫秒, 时长毫秒, cc]`，每项独立四舍五入。转场按源内时间升序记录 `[起点毫秒, 长度毫秒]`，正数代表该版多出的区间，负数代表该版缺少的原版区间。相同作品、话号及入口有重复配置时停用该组。播放器核对每个分片后才换算时间。发布时分别验证转场前后双向换线、原线路续播和清单变化后的回退。该表不增加播放资格。

同一入口偶尔多出一段时，可在对应条目单独设置 `extraMs`，单位为毫秒，最大 60000。基准表仍按短版填写。长版需多出 2 到 32 个连续分片，两端有独立断点，只能找到一个恰好对齐的插入位置，且前后所有正篇分片的起点、长度和相对断点都要对上。缺片、切点重叠、重复命中或只有总时长相符时，播放器不做校时。发布时保留旧版进度坐标，分别核对跨越插入点的拖动、续播和切回。

如果合辑会混入其他正篇，不能只换算时间。逐话核对双方入口和实际内容后，可在 Web 工作目录部署权限为 600 的 `alternateCuts.json`。私有构建也可通过 `IANIME_ALTERNATE_CUTS` 指定该文件。表为 JSON 数组，每项含作品 `slug`、站内话号字符串 `key`、整话入口数组 `programs` 和合辑入口数组 `alternates`。两个数组都只记录完整入口的 SHA-256 小写十六进制摘要。标记同一话两次、重复入口、冲突、没有匹配整话时，保留原有选线行为。核准后合辑可手选，进度仅保留在当前播放页内，播完不触发正篇连播。它不会被正篇的故障切换或主机偏好选中。发布和回滚均需一并校验入口及该表。

已逐话确认的错集可以保留手选。在 Web 工作目录部署权限为 600 的 `episodeWarnings.json`，私有打包使用 `IANIME_EPISODE_WARNINGS`。每项包含作品 `slug`、站内话号字符串 `key`、旧入口完整 URL 的 SHA-256 小写十六进制摘要 `entry` 和说明实际差异的 `note`。仅命中对应的直连 HLS。只剩旧入口时，整页提示正篇待补。补入正篇后，旧入口仍标记为错集，须手选后自行播放，不参与首选、自动换线、连播、正篇进度或下载。地址变更或规则重复时不沿用旧判断。此表不改库，随 Web 一同备份和回滚。逐话对过题名的外站节目页单列展示，不计入线路数。

选集和正篇目录单列「需手选」的集数，点「只看待补和手选」可核对缺口。Web 只为表内本作的相关话号并行读取站内线路，当前话复用播放页查询。其他话的查询超过 900 毫秒或暂时失败时，保留手选入口，暂停对该话的连播和快捷续播。前一集播完后不会跨过它跳到后一集。补入已验证的正篇后，刷新详情和播放页即可重新判断。

独立核实过的站外整话按 `tools/import/embedded_programs.json` 绑定。逐项复核日版正篇标题、Bangumi 章节、原稿件、分 P、CID、实际内容和时长。用 `embedded_backup.PROGRAMS[subject, episode]` 取得记录，再交给 `embedded.probe` 检查实际 CID、中段、片尾及缓冲终点。分 P 与 CID 必须同时匹配，不能从相邻话外推。先核对 Web 白名单和旧线保护，再备份并追加入口。回退时先核实及停用本批新增记录，复查旧入口提示，最后回退 Web。台配编号和站内集号不同，含拆篇的合集还需核对分 P 顺序。站外播放器需要点播，无法继承站内播放进度或打包下载。

茅台 `vodcnd14.sbjxc.com` 仅剩一条直连且有核准的外嵌备用时，hls.js 复用当前正片分片的加载进度判断卡顿。播放停住至少 8 秒且分片长时间无响应，或已测得的速度表明仍要等待超过 14 秒，才提前切换。快传完的分片继续等，正常暂停、手选和另有直连时沿用原策略。验收要分开记录切换耗时、外站实际可播和自动续播能力。

部署端可在 `tools/import/chapter_positions.local.json` 放置人工复核后的数组。每项以 `provider` 和 `external`（来源的条目 ID，字符串）区分发行版，另含 `subject`、`anilist`、`year`、`title`、`source_title`、`total`（允许的最大源话号）、`seconds` 和 `episodes`。每话按下列顺序记录。

|字段|用途|
|---|---|
|日版话号、来源位置、Bangumi 章节 ID|按源标签寻址，缺话留空，不压缩编号|
|来源实测毫秒数、播放组摘要|摘要使用 `chapter_editions.digest` 计算，原始地址只留在受限环境|
|允许生成验播候选的布尔值、目录秒数|`false` 只记录实际内容，`true` 仍要过作品、章节、唯一入口和解码检查|

该表只适用于已核对的单入口 MacCMS 版。每个版本只接收已核准的位置，同一版本重复位置、重复正篇或入口摘要冲突会拒绝加载。某话缺失、改址或同一视频换参数重复时，单独跳过受影响的话。拆话、合篇继续使用专用的 `Pair` 和 `Story` 清单。已经上线的旧行需另行备份、复查和切换，加载映射不会自动搬迁它们。

此文件不随公开构建包分发。生产升级时从上一受限版本继承或用复核回执重建，核对摘要，先在隔离目录导入并对比候选结果，再重启解析服务。不要用远程订阅内容覆盖此表。

对已在 `CUTS` 登记的整套发行版，复核后新增单入口可写入部署机的 `tools/import/chapter_additions.local.json`。此表也需随受限版本继承。每个来源条目只写一次，包含 `provider`、`external`、`subject`、`anilist`、`year`、`title`、`source_title`、`total` 和 `episodes`。每话记录为 `[日版话号, 来源位置, Bangumi章节ID, 实测毫秒数, 播放组摘要, 站内正篇秒数]`。核对整话全部故事及顺序后才可登记。比如同一集含上下两篇，只有上篇或把下篇放进下一集的入口不能作为整话发布。

加载时拒绝覆盖原有正篇、章节、位置和入口，拆分片占用的每个位置都保留。验播按新入口的实测片长核对，保留站内时长，仍须通过原有整表、章节和解码验证。发布前对比新旧候选与实际清单，检查旧线是否混篇。回滚时连同分集表、换线时间表和对应数据库快照一起复核。

《我们这一家》[第 75、77 话](https://atashi5.net/story02.html)在两家合辑的同一位置。两段共用一个来源话号，分别绑定 Bangumi 的两个章节。先核对片内标题、剧情和转场，再将上游入口、分片路径、逐段时长和转场处的分片序号固定在 `story_editions.json`。每条线路在播放时只读公开点播清单。分片仍由播放器从原站获取。遇到保护清单、跳转到外站或内容变更时停止，不回退到整条合辑。

生产 Web 工作目录的 `windowOrigins.json` 为私有配置，按提供方 ID 存放已核实且不含查询参数的入口，权限为 600。使用精简包时在部署目录单独安装，或在私有构建时通过 `IANIME_STORIES` 指定文件。不得将含配置的包发布到公共仓库。缺少配置或摘要不符的线路返回 404。切换版本时应保留旧配置和已发布的合并索引，并在绑定前检查新清单的两个端点。

#### 合并整话的时长与选线

对同一特别篇拆成多段的情况，先按首播日、Bangumi 正篇 ID、片内标题及分篇顺序核对每一段。私有快照按来源位置保存为 `<位置>.json`，地址和清单不进 Git。用空输出目录构建内容寻址的播放清单。

```sh
python3 tools/import/edition_playlists.py --specials "$SNAPSHOTS" "$PROGRAMS"
```

保留之前上线的其他节目索引。将新生成的 `.m3u8` 放入 Web 的 `build/client/media/editions/`，将 `editionPrograms.json` 放入 Web 工作目录，权限 600。使用 `IANIME_EDITIONS` 打包时目录要包含所有在用清单和本批时长表。公开构建包不携带生产清单或时长表。

Web 启动时校验每份清单的 SHA-256、段数和总时长。通过后，选集进度和续播采用整话时长。播放页还要匹配当前线路地址。已验证的首选整话优先于其他集记住的主机，用户仍可手动切换，失败冷却仍然生效。采集使用的原始片长基准和历史记录不迁移。

先核对公网清单的首尾、每段中点和全部接缝。对已核实错集的旧线，用 `reviewed_repair.py` 预检和切换时都加 `--lines-only --specials "$SNAPSHOTS"`。再分别用桌面和触屏视口确认超过原片长的进度能恢复。回滚时逐条核对回执，先恢复旧线，再切回原 Web 目录和配套时长表。部分回滚时只保留仍在用的整话记录。

#### 来源更新

- 生产启用 providers.json 的站点目录。附加的电影分类与主分类共用来源标识约束。MacCMS 校验日本地区、年份和分类，HTML 规则按配置的详情路径解析。可在版本目录放置已审核的 DM84.json、WYDM.json 规则快照。未提供时从 KazumiRules 索引读取。
- 暴风、360、索尼、无尽、魔都、iKun、U酷、鸭鸭、厂长、牛牛、闪电、[吉吉](https://jjzy.tv/help_new/)、[如意](https://ryzy.tv/help/)和[茅台](https://caiji.maotaizy.cc/api.php/provide/vod/?ac=list)分别维护目录游标。极速、次元城和樱花动漫（yhdmyy）试采时没有通过播放抽检，配置保留为 `enabled: false`，不参与生产采集。HTML 来源使用 detail_xpath 时还要核对日本地区、标题、年份和播放页所属的作品 ID。
- 遇到个别目录 TLS 握手失败时，可在宿主机 `.env` 设置 `IANIME_FEED_PROXY` 为本机已有的 HTTP CONNECT 代理地址，并设 `IANIME_FEED_PROXY_FOR=suoni,modu,ikunzy,ryzy,maotai`。默认为空。名单包含同站电影分类，作用范围限目录请求。只把已核对的公网 IP 交给回环代理，仍校验原域名证书。播放页和媒体请求使用原有路径。
- 百度目录在 `providers.json` 启用了 `catalog_retry`。直连也复用单次扫描内的会话。请求连接超时为 20 秒，读取使用当前页剩余的时间。每页从首次请求开始共用 70 秒，含建连、退避、重试与慢正文，翻页重新计时。通道按剩余时间截断慢响应，空闲上限 75 秒。
- 日志 `bdzy catalog last page ms` 记录最后一页总耗时，`attempts` 为该页请求次数，`last headers ms` 为从该页开始到最后一次收到响应头的毫秒数。若最后一次未收到响应头则显示 `-`。CONNECT、TLS 和等待首包都可能报 `ReadTimeout`，不能单凭这个错误判断是哪个阶段。
- 仅对 GET 的临时传输故障等 1.2 秒后重试一次，保留原页码和增量窗口。剩余时间不足以退避并连接时直接结束。HTTP 拒绝、证书校验失败、响应内容不符均不重试。失败沿用游标退避，离线回放不发起重试。其他代理目录的读取时限仍为 20 秒，播放请求不使用目录会话。
- 索尼返回的页数包含空尾页。仅在启用 `recheck_tail` 时允许倒数第二页空缺，完成回填后，每轮从首页开始的增量采集都会重查原末两页。中间空页和返回错误页码仍会退避。详见 [MacCMS 设计对照](maccms-review.md)。
- provider_cursor 分开记录历史翻页和最近更新。每页写入与游标提交在同一事务。内容摘要变化时才更新 provider_item，未命中的条目保留一周再复查。首次仅接受在热门榜唯一、AniList 确认为非成人日本动画且有已播集数的记录。source_binding 保存站点 ID 与作品身份。冲突进入 conflict，原绑定与旧线路保留。
- 在项目根目录放置 collect.sh、ianime-collect.service、ianime-collect.timer、ianime-resolver.service。对新服务执行以下命令。升级前先停止旧任务并备份数据库，旧的 popular_worker.py 任务不再与新服务同时运行。

```sh
systemctl --user link "$PWD/ianime-collect.service" "$PWD/ianime-collect.timer" "$PWD/ianime-resolver.service"
systemctl --user daemon-reload
systemctl --user enable --now ianime-collect.timer ianime-resolver.service
systemctl --user start --no-block ianime-collect.service
journalctl --user -u ianime-collect.service -u ianime-resolver.service -n 40
```

每轮结束五分钟后再次检查新页、补历史页和已绑定条目的分集变化。增量任务可单独执行 `python3 tools/import/source_index.py`。可选的 `--spool` 只用于受信任的离线回放，文件名为 `站点ID-页码.gz`，内容为 UTF-8 JSON 格式的 FeedPage，已提交页自动跳过。不要传入用户上传的内容。

启用目录代理的站点按一次扫描复用 CONNECT 和 TLS 连接。连接及读取超时分别为 10 秒和 20 秒。断连、超时和 TLS 意外中断只重试一次，证书校验失败、HTTP 拒绝和重定向均不重试。使用 `--spool` 和 `--details 0` 离线回填已采到的 MacCMS 分页时，网络退避仍然有效，HTTP 拒绝和人工停用也不会解除。

身份复核分三处。identity_links.json 按 Bangumi ID、旧映射、首播年和原名修正错季或漏填的 AniList ID，保留原始榜单。title_equivalents.json 核对已唯一映射的两侧完整原名和作品形式。provider_aliases.json 为同一对 ID、年份和标题补充站点译名，使用时还要校验年份。已有绑定一旦冲突会冻结解析，保留之前已验播的线路。

AniList 明确返回空时长时，只有双侧 ID、日文原名、首播年、类型都一致的条目可以使用 `identity._RELEASE_MINUTES` 中有发行方或影院出处的时长。保留原始响应，仍须通过日本产地、分级、已播集数和逐集解码校验。

已入库的作品补充 `duration_seconds` 后，可按 Bangumi ID 单独执行 `python3 tools/import/source_index.py --recheck-duration 2108`。例如[《重金属摇滚双面人》发行资料](https://studio4c.shop-pro.jp/?pid=9116560)标注全 12 话，每话约 14 分钟。该命令只更正尚无播放线路、没有验播租约且仍使用原始默认片长的集数，重新排队时长不符的候选，不放宽验播误差。

单线路复核需显式加 `--compatible-single`。仅当已有线路唯一、有效，且该集有唯一解码记录、实测片长同时符合新旧标准时，才校正默认片长并重排其他站点因时长不符被拒的候选。已下架、过期、有其他历史线路或正在验播的集数跳过。工作进程会在最后一次失败确为时长不符时记录 `actual_s` 和 `expected_s`，不记录签名地址。

整话版与短篇版分别计数。[《齐木楠雄的灾难》第一季](https://www.b-ch.com/titles/5342/001)采用 24 话周播版，[《萩萩公主》](https://bgm.tv/subject/5694/ep)采用 26 话版。`episode_match.py` 的 `BROADCASTS` 列出原始分篇数、完整话时长及核过的站点条目。对每个播放组检查完整编号和地址唯一性，禁止从 120 条短篇中截取前 24 条作为周播版。

拆条与重排需要单独核实来源版本。按放送目录、发行目录、片内标题比对后，在 `episode_match.json` 按 Bangumi 作品和话号记录来源序号及该组入口的 SHA-256。大山版只登记逐条核过的早期短篇。[《我们这一家》发行目录](https://zh.wikipedia.org/wiki/我們這一家動畫集數列表)与 [Bangumi 目录](https://bgm.tv/subject/40388/ep)的集序多次变化，按两段标题比对并抽验片内标题。每次入库会先核完整播放组及入口摘要，验播前再核绑定、话号和时长。未登记、入口变更或属于未复核拆条版的候选不能发线。存量错序候选须先备份，再按原始目录重建，不能在旧序号上反复套偏移量。

《游戏王 ZEXAL II》按 [Video Market 日本发行目录](https://www.videomarket.jp/title/167199)每话约 24 分钟校验，包含[总第 84 话](https://www.videomarket.jp/title/167199/A167199011999H01)和[总第 146 话](https://www.videomarket.jp/title/167199/A167199073999H01)。站内对应 Bangumi 48670、AniList 15489，其他季和作品不受影响。

对于独立发行的篇章，`target_first` 指定其在站内的起始集号，`total` 是来源篇章完整集数。例如[《怪》的化猫篇从第 9 集开始](https://lineup.toei-anim.co.jp/ja/tv/ayakashi/episode/9/)，只填第 9–11 集。仅对指定来源 ID 使用 `final_suffix` 接受“第 N 集完结”，其中 N 必须等于核定总集数。[游戏王 ZEXAL II](https://www.tv-tokyo.co.jp/anime/yugioh-zexal/episodes/episodes07/) 从第 74 集起算，[THE BIG-O](https://www.sunrise-inc.co.jp/work/detail.php?cid=74) 取前 13 集，[1993 年 JOJO OVA](https://www.cdjournal.com/news/-/14438) 对应合集第 8–13 集。[为美好的世界献上祝福 OAD](https://animestore.docomo.ne.jp/animestore/CQ/notice-4351) 对应第一季第 11 集。

已绑定的正片后面如果连续收录独立 OVA，可用 `原始ID:range:目标BangumiID` 配合 `parent_anilist`、`first`、`total` 和 `episodes`。先核对母条目开启状态、来源、标题、地区、年份和正片范围，再逐组检查完整编号，缺集或重号会隔离派生条目。各个分段必须互不重叠。逐话发行的剧场版可用单条目 `target_episode` 指定集号，站点重新合并时自动隔离。不同片长按 `duration_seconds` 逐集记录，例如[《鲁邦三世 PART4》日播正片](https://www.b-ch.com/titles/5440/001)每集约 23 分钟。

分割放送可在 `provider_aliases.json` 的 `parts` 中记录核实过的提供方条目 ID、站点原始标题和集数。对核实过的合集，`total` 表示源站完整集数，`first` 指定本站第一集在合集里的位置。例如 [飙马野郎](https://jojo-portal.com/news/anime/598/) 的合并版第 2 至 12 集对应第二、三赛段。要求完整集序，任一集缺失或增加都会触发隔离。条目 ID 专用的标题不自动加入通用别名。

有些站点把分季单独列出，仍保留原编号。此时用 `number_from` 声明源站首集号。例如 [石纪元第四季第二部分](https://dr-stone.jp/bddvd/4th/4th-box2/) 使用原编号 13 至 24，[银魂延长战](https://bgm.tv/subject/47576) 使用 253 至 265。缺号、越界和同名条目的其他 ID 都不能套用此规则。HTML 列表缺年份时，还须在详情页核对年份。

仅在具体来源 ID 和版本均已核实时，用 `source_year` 记录源站采用的制作年或提前上映年，例如 [千年女优](https://jfdb.jp/en/title/135)、[未麻的部屋](https://jfdb.jp/title/7568)、[空之境界终章](https://www.karanokyoukai.com/archive/news/index.html) 和 [摇曳百合夏日时光](https://yuruyuri.com/ova/product/nachuyachumi.php)。榜单与 AniList 身份的年份校验仍然生效。[短篇集](https://bgm.tv/subject/504950/ep) 各话时长不同时，`duration_seconds` 可指定完整的逐集秒数，不会修改已入库分集。站点主域名与备用域名共用同一来源和游标。

《Fate/strange Fake》有[第 1 话于 2024 年先行播出](https://news.aniplex.co.jp/detail.html?id=66676)和[2026 年电视放送](https://fate-strange-fake.com/onair/)两种标年。只为已核对的 13 集目录保留 2024 年映射。2023 年《黎明低语》特别篇另行绑定。

更新复核表后可单次传入 `--reviewed-media media.json --revisit-unmatched`，使用 catalog_snapshot.py 生成的受信任 AniList 快照补充身份，提前重查尚未绑定的未命中条目。这个开关不解除站点暂停或失败退避。常规任务无需传入。

AGE 和电影天堂的未绑定条目如果必须逐话核对拆分、合篇或特别篇版本，会标记为 `unmatched`，原因为「等待分集版本复核」。条目每七天重新检查一次本地版本表，来源修订时提前检查。缺少对应版本时不请求详情，也不占用 `--details` 名额。补齐同一来源和条目 ID 的 `CUTS` 或 `PARTS` 后，下一轮即可重验身份和分集，仍要通过正常验播。这个流程保留已有绑定及线路。

## 解析与核验

- 前端通过 `POST /api/v1/series/{slug}/episodes/{key}/resolve` 请求单集。204 表示已可播，202 表示等待，429 表示队列已满或暂时退避。单集同时只允许一份解析租约。地址、请求头和规则不由访客指定。
- 解析器保留一个按需线程，后台并发由 `IANIME_WARM_THREADS` 指定，默认两个。资源上限见 [服务文件](ianime-resolver.service)。分集锁允许不同集并发，点播请求优先。后台轮转补齐缺集、第二条独立线路和临期链接。不同查询串、同一媒体路径不会计作两条线路。解码失败不覆盖旧线路，禁止访问或限流时单源退避。
- 两个及以上后台线程共用直链验播 Chromium，每次解码新建独立上下文，验证完关闭。点播保留独立浏览器，动态站点脚本只在单独浏览器执行，同时最多两个。并发调高后对照等长窗口的实际发布数、时长不符和超时数，并检查 `TasksCurrent`、`MemoryCurrent` 和重启次数。改回一个后台线程即可停用共享浏览器。
- 全站日漫库按作品、发行年和正篇数单独识别已复核的特典标签。只排除明确列出的标签，保留全部整数正篇号。正篇仍须从首集到末集逐号吻合，正篇和特典共用地址时整组拒绝。
- 《名侦探柯南》《乌龙派出所》《我们这一家》和《哆啦A梦》水田版存在重排、拆分或合并版本。点播 API 和后台解析器共用 [候选条件](../tools/import/candidate_mode.sql)。仅有同名同号的旧候选保留在库中，不再自动补线。新增入口需逐话登记发行版本和 Bangumi 正篇，领取及发布时仍校验来源、地址指纹、章节和实播证据。临期旧线只可对同集同源的原地址续签，不得改媒体路径、分集参数或另开线路。已有可播线保持原样。
- `candidate_mode.sql` 在编译时嵌入 API，解析器在启动时从同目录读取。单独打包采集器时须一并带上。更新此文件须重建 API 并配套更新解析器，无需改表或重新绑定整部作品。
- 首次绑定时，如果站点的正片编号超出已核定集数，先隔离待复核。只有按站点 ID 和总集数确认的分段才能映射到指定范围，例如《排球少年》第四季前 13 集。已绑定的来源保持原有映射。
- 后台每批先按集汇总可用线路，再选出 256 集。领单和发布时重新校验租约、来源、集数及线路。对同一来源并发降权，优先复用该绑定上次成功的入口名。每集仍独立解码，同一次验播中相同的媒体地址仅试一次，签名变化后重验。连续两次时长不符退避 6 小时，第三次起退避 24 小时，入口修订后重置。
- 同一绑定有两集以上时长异常且没有成功样本时，先试其他来源。静音验播页用四倍速，首帧及跳转后的解码、时间推进和片长均需通过。播放器保留用户播放速度。后台排队和领取均跳过尚在冷却的单入口直链。DNS 明确无地址时只冷却该域名 5 分钟，正常解析后可提前恢复。其他入口继续验播。
- 如果一集的可播线路全部位于 `svip.jijiplay14.com`、`ukzyvod3.ukubf5.com`、`play.hhuus.com`、`1080p.huyall.com`、`svip.jijiplay18.com` 或 `v.gsuus.com`，后台优先寻找独立来源和主机，即使已有两条线路也会再补一条。前端优先本标签页播过的主机，保留手动选线，收到明确的播放请求 403 时停止重试并按当前进度切线。官方站点入口按作品 ID、年份和 slug 单独展示，不计入站内验播。
- 播放页的分集外链还须精确匹配本站正篇键。《我们这一家》按日文两篇原题、台版双标题和木棉花官方合辑的时间点逐集对照，外站连播按台版编排。例如[台版 52 话](https://www.youtube.com/watch?v=u8D9tiOqAZE&t=1065s)对应本站第 51 话。日本 [Apple TV 第 183 话](https://tv.apple.com/jp/episode/%E3%83%A6%E3%82%B9%E3%81%AF%E3%81%A3%E3%81%8F%E3%81%97%E3%82%87%E3%82%93/umc.cmc.1938hmob87v7w0o0to7bnq7wi?showId=umc.cmc.p9o72582jxqpc9regcxv4dnt)对应[正篇 93](https://bgm.tv/ep/1085417)，同日的 [SP3](https://bgm.tv/ep/1085416) 独立。外链不参与自动换线、同步进度或视频下载。
- iKun、光速、豪华、红牛、虎牙的 HLS 验播仅给对应页面开放 `public_net.SEGMENT_TARGETS` 登记的单一 HTTPS 分片主机和端口，只允许 GET 或 OPTIONS 访问 TS。入口、普通页面和其他来源不能借用该端口。更新白名单前要核对播放清单、分片响应和实际解码。
- 对照[日本分集目录](https://animestore.docomo.ne.jp/animestore/ci_pc?workId=23871)，《游戏王 ZEXAL II》按总第 74–146 话编号。限已复核的 9 条缺尾目录使用 `missing_tail`，严格核对整组标签，未提供的末尾集数保持缺失。《热带雨林的爆笑生活 FINAL》按[发行卷](https://a-onstore.jp/item/item-1000183054/)映射，只有已确认的连续两话一卷标签才生效。
- 解析器按近期验播成功率调整站点顺序。同一媒体域名在 15 分钟内连续出现三个不同分集解码失败或超时，暂停尝试该域名 15 分钟。可用 IANIME_EXCLUDE_MEDIA_HOSTS 显式排除媒体域名，逗号分隔，设为空字符串清除默认排除项。IANIME_PROBE_ORIGIN 指定模拟播放页的公开站点根地址，包含结尾的斜杠，部署到其他域名时一并调整。
- 核对覆盖时分别统计 indexed_episode、playable_episode 和 playable_line。分集候选数只能说明已找到入口。检查管理端下架状态、公开目录、实际视频播放进度和切换线路。升级可保留原版本目录和 PostgreSQL 备份。遇到问题先停止新采集器，回退 Web 时保留能识别新迁移的 API。切勿直接让旧 SQLx 二进制连接有未知迁移的库，或用旧备份覆盖新增数据。

## 动漫区资料和封面

声优、制作公司、评分人数和关联番剧从本地 Bangumi 归档生成，只扩充已审定的日漫。使用与三榜快照对应的 subjects.json、含原始 JSON Lines 的归档和已缓存的榜单响应。以下命令从仓库根目录执行，out 使用本次构建的空目录。

```sh
mkdir -p out
python3 tools/import/discovery.py popular.json charts/subjects.json bgm.zip out/discovery.json
python3 tools/import/cover_cache.py popular.json charts out/covers
python3 tools/import/cover_cache.py popular.json charts out/covers --missing-only
(cd apps/web && bun run build)
IANIME_DISCOVERY="$PWD/out/discovery.json" IANIME_COVERS="$PWD/out/covers" bash scripts/bundle-web.sh out/bundle
```

打包时从 apps/web 读取文件，传入的两个环境变量请用绝对路径。只在首轮正常结束后运行补缺命令。上游拒绝或限流时停下核对，不切换出口重试。封面位于 web/build/client/covers，图片缺失时回退到 Bangumi 的 common 尺寸。替换版本时同时带上 web/discovery.json 和封面目录。

生产验收要看公开域名的 HTML 响应头 `Speculation-Rules` 指向 `"/navigation-rules.json"`，并用浏览器切换番剧库筛选项，分别检查文档、路由数据和图片请求。站内预取规则只影响本站，目录缓存不参与播放鉴权和线路选择。追番、关注、收藏、点赞及进度均按当前浏览器保存。

## iAnime 独立账号和社区

Web 进程在 IANIME_USERS 指定的 SQLite 文件保存账号、会话、片单、进度、评论、通知、订阅和 VAPID 密钥。部署时在 Compose 根目录创建属主为容器用户 1000 的 users 目录，权限 0700。此目录独立于版本目录和采集 PostgreSQL。单个 Web 实例运行消息队列，扩展到多个实例前需另行安排单一发送者。仅开发回环地址默认使用内存库。

- IANIME_ORIGIN 填浏览器使用的 HTTPS 源，包含协议、不带末尾斜杠，换域名时同步修改 Caddy。只有入口确实由 Cloudflare 覆盖客户端地址且源站没有其他公网入口，才设置 IANIME_CF=1。
- 用户名与密码独立注册。恢复码只显示一次，修改或恢复密码会轮换恢复码并注销其他会话。用户登录后在账号页手动合并自己设备的访客记录，退出后仍保留访客原记录。同步按操作合并，不把整份本机片单覆盖到其他设备。
- 评论按集隔离，发布和编辑后都需审核。在 /dash/anime 使用现有管理凭据展开“评论审核”，可通过、拒绝或下架。访客只能看到公开内容。
- 每两分钟检查一次已上线的最新集号，首次建立基线不补送旧集。新集和获准公开的回复进入站内消息。设备需在登录后主动开启浏览器通知。推送只发给当前有效会话，登出、改密或订阅过期会解除绑定。保留 users 数据才能保留原推送身份。移动端系统不支持时仍可在账号页查看消息。
- 看完一集后，详情页的续播入口只指向紧邻的下一集。下一集仍在待验列表时，播放页和详情页都可以点「解析第 N 集」。快捷按钮和选集列表共用一次等待。停止等待会终止浏览器轮询，已提交的验播任务仍可继续。自动连播仅播放紧邻且已验的分集。
- MP4 走现有直链或同站媒体地址。HLS 打包只处理同源、无保护、完整的标准 TS 点播分片。支持直接写文件时流式保存，其他浏览器内存回退上限 160 MB。下载不会将第三方视频入库。
- 收起下载面板后可以继续打包。开启自动连播且本集先播完时，打包成功后再换集。取消下载、打包失败、重播本集或关闭自动连播会取消这次换集。手动切换页面时会请求确认，离开后中止未完成的打包。

备份使用 SQLite 在线备份接口或停写后保存完整 users 目录，存放到限制访问的位置。不要只复制运行中的主库文件，也不要提交账号库、订阅、密钥或恢复码。回滚使用旧 Compose 配置及版本，仅重建 Web，保留 users 和采集库。

在已构建 Web 的仓库根目录运行 `python3 scripts/check_community.py`。该脚本使用本地临时用户库、模拟目录和无声测试片，分别测试桌面与移动视口。Chromium 合成 PushEvent 检查通知显示，真实厂商转发及手机系统通知需另行验收。

### 锁屏测试和订阅排查

请用持久化的正常浏览器窗口。iOS 和 iPadOS 需将网站添加到主屏幕，再从图标打开并登录。在账号页点「开启推送」，按系统提示选择允许。无痕上下文即使报告通知权限已授予，仍可能拒绝 PushManager 订阅。开发回环地址使用项目 HTTPS 地址作为 VAPID 联系地址。只按浏览器返回的地址发往已知厂商，Chromium 的 jmt17.google.com 仅接受 /fcm/send/ 下的订阅，不会改写到正式 FCM。

在已订阅的设备点「30 秒后测试通知」，随后锁屏。任务仅发到当前会话，常规等待 30 至 45 秒。服务端限制每账号每小时 5 次，切换订阅或退出会取消排队中的测试，状态保留 10 分钟。推送服务接收、设备调用通知、用户点开分别记录。前两者都不能证明手机锁屏可见，需在手机上核对时间和文案。不要把订阅 URL、VAPID 私钥、会话和恢复码放入工单。

支持系统文件选择器的浏览器会优先直接写文件。取消选择后如需小体积离线包，可单独点「改用浏览器下载」，上限 160 MB。取消本身不会触发另一次下载。

## 扩充全站日漫目录

### 发行版本与来源复核

`tools/import/archive_editions.json` 按 Bangumi 和 AniList 编号、日文原名、发行年、双方分类、对照库标题和正篇数登记核实过的差异。只有唯一关联仍成立时才采用。单独发行、沿用系列累计号的电影或 OVA 还要核实首映年、唯一正篇、章节 ID 和片长。保留 Bangumi 的原始章号，站内使用第一集。电视季度不套用这条规则。

`archive_aliases.json` 的译名限定到扩充目录中的单部作品、双方编号、年份和话数。模糊检索仅辅助人工复核。快车、金鹰和速播的日漫和电影分类使用 `archive_only`，不参与旧榜绑定。同站多个未绑定版本同时命中时留待核对。网页来源要求详情页标题、年份、日本地区及完整正篇组一致。AGE 要校验原名、类型、播放页选集和线路。樱花和动漫巴士要核实详情 ID、分组、路径序号与播放页当前集。

目录匹配、候选入库和实际发布分开统计。候选必须关联 Bangumi 正篇，仍需通过站点播放环境的跨域解码、拖动与时长检查。复用同一清单主机或已确认共用分片服务器的入口不补作第二条线。暂停的来源和媒体主机仍受原有开关限制。后台批量预取 768 个集号，逐集领取前重查，近十分钟内至少有四个样本的来源参与耗时排序。前台点播不等待这一批完成。

### 归档与隔离预演

从 [Bangumi Archive](https://github.com/bangumi/Archive) 的发布页取归档和 SHA-256。使用 [bangumi-data](https://github.com/bangumi-data/bangumi-data) 关联原名与站点编号，[Anime Offline Database](https://github.com/manami-project/anime-offline-database) 核对载体、制作地、话数与片长，可选 [Rensetsu](https://github.com/rensetsu/db.bangumi.rensetsu-xingxi) 的 Bangumi 制作地区表。保存各版本和摘要。遵守各数据源许可，私有核验文件不进入站点或 Git。

先备份 PostgreSQL、现有发布包、配置和账号库。从数据库按 position 导出 directory_title.catalog 数组为 previous.json，另存当前网页的 popular.json。仅在隔离还原库运行预演。下面的数据库地址通过本机环境设置，避免在日志打印。

```sh
cd tools/import
python3 archive_catalog.py official.zip mapping.json aod.json previous.json popular.json batch \
  --sha256 "$ARCHIVE_SHA256" --date "$JAPAN_DATE" --regions bangumi_min.json
python3 discovery.py batch/catalog.json subjects.ndjson official.zip batch/discovery.json \
  --previous "$OLD_DISCOVERY"
DATABASE_URL="$ARCHIVE_DATABASE_URL" python3 archive_apply.py batch \
  --previous "$PREVIOUS_COUNT" --staging-database expverified
```

subjects.ndjson 取自同一压缩包的 subject.jsonlines。缺少完整季内号的作品可用 `--episodes` 传入完整的官方分页缓存，文件名为作品编号加 `.json.gz`。正篇 ID、累计号、季内号和话数都必须一致。无可靠年份的作品不进入播放。扩容复用站内原来源，按同年日本正片及完整分组匹配。验播使用现有解析器，限制到新增作品。不要把整库备份、来源候选或私有媒体记录放在公开目录。

在独立目标还原库运行 `python3 archive_release.py batch --previous "$PREVIOUS_COUNT" --minimum-lines "$VERIFIED_MIN"`。数据源取 ARCHIVE_DATABASE_URL，目标取 DATABASE_URL。默认回滚，序列可能前进。确认旧编号、三榜、来源开关及旧线路均保持后，再在空白还原副本加 `--commit` 测试完整切换。只对通过同一作品、章节和来源版本校验的无签名 HLS 迁移验播记录。变更过的来源默认使事务回滚，显式的 `--max-stale` 只允许跳过相应数量，不覆盖。

正式发布先暂停采集及解析写入，保留切换前的数据库快照、旧版发布目录和配置。与验收一致地提交并核对业务计数。网页只部署 batch/popular.json、batch/discovery.json 和选中条目的封面。恢复采集及解析后验收数字短链、旧地址 308、搜索、选集和播放。若事务失败，保留旧包。提交后要回滚时先暂停写入，备份现状，将切换前快照恢复到独立数据库并核对，再切换数据库和发布版本。保留两套库，账号库继续使用原路径。
