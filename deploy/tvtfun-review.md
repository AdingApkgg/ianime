# TvTFun 的资源组织与 iAnime 采集对照

2026-12-27（UTC+8）抽查 13 部日本动画。iAnime 按**播出目录、每集的来源记录、播放器线路、解析结果**分别处理，跨来源比对时使用 Bangumi 章节身份。

## 线路 3 对应哪个源

复查[芙莉莲](https://tvtfun.net/anime/400602)、[哆啦A梦](https://tvtfun.net/anime/18692)、[疾风传](https://tvtfun.net/anime/2782)等 12 部公开详情页的原始来源名，得到以下组合。第一轮摘要过滤掉了带间隔号的名称。第二轮保留这些字符，逐条对照了 `sources`。柯南详情页第二次请求超时，未计入下表。

| 页面标签 lineName | 播放器 playerName | 来源 name | 正篇来源记录 |
| --- | --- | --- | ---: |
| 线路2 | 线路3 | 电影天堂·dyttm3u8 | 1,788 |
| 线路1 | AGE | age·age_tt | 300 |

[电影天堂采集帮助](https://dyttzy4.tv/help/)也使用 `dyttm3u8`。以上能确认样本标注的来源。播放器数字是站内命名，实际分片所在 CDN 可能随作品和时间变化。没有通过要求验证的观看页取流。

iAnime 直接采集电影天堂的公开日本动漫目录与 `dyttm3u8` 组，以及 AGE 的公开日本动画列表和普通播放组。抽查中 AGE 的 TT 组有访问限制，仅在可直接使用的其他组中解析。两个入口指向同一上游时，不能作为独立备线。站点新接入、章节对齐、播放器验播分别统计。

## 公开页面能确认什么

| 环节 | 观察 | 边界 |
| --- | --- | --- |
| 发现条目 | [站点地图](https://tvtfun.net/sitemap.xml) 的 5 份动画目录共 4,505 条链接，提取到 4,430 个不同的纯数字作品路径。这些目录没有逐条 `lastmod`。 | 这是站点对外发布的目录。不能据此推断后台如何发现新番，数字路径也不能单独证明作品相同。 |
| 近期更新 | [番剧库按更新排序](https://tvtfun.net/anime?order=updatedAt) 的两次首页快照相隔约 200 秒，各有 24 项，重合 1 项。重合项时间有变，带来源的集数都是 8。 | 时间能提示需要复查。时间变化、集数不变，都无法判断某集是否换了片源。 |
| 作品身份 | 13 部详情页都给出作品级 `bangumiId`。页面还区分 `airingStatus`、`episodeCount`、`playableEpisodeCount`、`latestPlayableEpisodeNumber`。 | 已播、已收录、有来源、最末话号要分开。例见[蜡笔小新](https://tvtfun.net/anime/24823)，29 项有来源，末话号 1366。 |
| 章节身份 | 正篇条目包含 `bangumiSubjectId`、章节级 `bangumiId`、`number`、`type`、日期、片长及 `sources`。按 [Bangumi 章节类型](https://github.com/bangumi/Archive) 将正篇与 SP、OP、ED 分开。 | 章节字段可能为空，时长可能缺失。不能根据列表位置补号。 |
| 来源和解析 | 每条来源分别标识播放线路、播放器、播放方式和健康信息。13 部样本的正篇来源均标为 `external`，`requiresResolve=true`，详情页未给出可直接使用的媒体地址。 | 这是播放前还要解析的证据。没有找到公开的后台采集源码，无法确认上游供给协议、抓取频率、解析发生在哪一端，或是否自建缓存。 |

[KazumiRules 的 TvTFun 规则](https://github.com/Predidit/KazumiRules/blob/main/TvTFun.json) 在本次核对时为 1.3。它按关键词搜索，取作品 slug，再从观看页的列表读取章节，使用 WebView。它描述的是第三方客户端如何读取 TvTFun。不能把它当成 TvTFun 采集上游的实现。本次遵循 [robots.txt](https://tvtfun.net/robots.txt)，只读站点地图、公共列表和页面，不请求其 API、管理后台或媒体。

## 资源记录不等于独立线路

样本覆盖[芙莉莲第一季](https://tvtfun.net/anime/400602)、[第二季](https://tvtfun.net/anime/515759)、[哆啦A梦 2005](https://tvtfun.net/anime/18692)、[蜡笔小新](https://tvtfun.net/anime/24823)、[齐木楠雄的灾难](https://tvtfun.net/anime/181354)、[百鬼夜行抄](https://tvtfun.net/anime/627137)、[乌龙派出所](https://tvtfun.net/anime/2166)、[鲁邦三世 第二期](https://tvtfun.net/anime/36359)、[我们这一家](https://tvtfun.net/anime/40388)、[Keroro 军曹](https://tvtfun.net/anime/1849)、[名侦探柯南](https://tvtfun.net/anime/899)、[火影忍者疾风传](https://tvtfun.net/anime/2782)和[命运石之门](https://tvtfun.net/anime/10380)。长篇占比较高，不能将比例外推到全站。

- 公开页面返回 4,552 个正篇条目，2,907 个带来源。4,658 条来源中，播放器名 `AGE` 有 300 条，`线路3` 有 4,358 条。后者的播放类型标为 HLS。播放器名不能证明实际提供方。
- 有 1,539 项挂了至少两条来源记录。按每集不同的 `playbackLineId` 去重，仅剩 74 项有多个线路标识。就算标识不同，也还没有验证上游、媒体主机或路径是否独立。
- 例如《哆啦A梦》294 项挂了 662 条记录，全部使用同一线路标识。《名侦探柯南》1,285 项各有两条记录，每项的两个线路标识都相同。
- 4,658 条对外健康状态均为 `unknown`。其中 1 条有检查时间和 HTTP 502，其余未给出检查时间。不能据此判断后台是否另有验播，也不能直接发布。

## 完整播放清单

[《哆啦A梦》第 72 话](https://www.tv-asahi.co.jp/doraemon/story/0083/)和[第 125 话](https://www.tv-asahi.co.jp/doraemon_2017/story/0148/)是单个故事。第 213、220 话各包含两个故事。后两话要验证前后两份来源入口和完整清单，播放器只接收一份连续的 VOD 索引。前后篇之间保留时间戳重置标志。节目里的插入段必须同时符合上游明确标记、两端边界、分片时长序列和地址摘要。遇到密钥、签名参数、异站跳转或未知标签，生成器会停止。

运行 `python3 tools/import/edition_playlists.py 快照目录 新索引目录`。快照按 `lzizy-64564-来源序号.json.gz` 命名，包含入口地址的 SHA-256 摘要 `entry`、实际媒体清单的地址 `base` 与文本 `playlist`。发布前与当前来源记录逐项核对。快照、生成索引均留在私有发布环境，不进 Git。打包时指定 `IANIME_EDITIONS` 或复用上一版通过验收的 `web/build/client/media/editions`。发布要核对目录摘要并实测跨段播放及片尾拖动。合并话的索引地址属于具体站点，迁移域名时要重新核验。

《我们这一家》的两份发行版在约五分钟处相差 19.066 秒。HLS.js 读取到对应插入段的完整分片序列和边界后，按节目时间记录进度和换线。原播放清单和签名保持不变。只有浏览器原生 HLS 的环境仍使用原线路时间。

## 按 Bangumi 章节 ID 核对

独立读取 [Bangumi 公开章节接口](https://github.com/bangumi/api/blob/master/open-api/v0.yaml) 的正篇分页，共 5,270 条。逐作品检查总数、分页、类型和章节 ID 唯一性。以作品 ID 和章节 ID 连接两份快照，再比较公开话号。2,907 个带来源的条目中，153 个没有章节 ID，其余 2,754 个都匹配到同一作品的正篇，显示话号都等于 `sort`。其中 235 个的 `sort` 和 `ep` 不同。

| 场景 | 样本 | 处理 |
| --- | --- | --- |
| 跨季累计 | 《芙莉莲》第二季[首话](https://bgm.tv/ep/1575936)的 `sort=29`、`ep=1`。疾风传有来源的 496–720 对应季内 276–500。 | 保留两种编号。按章节 ID 对齐，来源使用哪种编号要有证据，不能从首个有源条目算偏移。 |
| 目录重号 | 《蜡笔小新》两个不同的正篇 ID [494840](https://bgm.tv/ep/494840) 和 [494841](https://bgm.tv/ep/494841) 都标为 823，随后是 825。站点样本只保留前一个 823。 | 保留两个原始 ID，隔离歧义话号，不能顺移后续分集。 |
| 版本混杂 | 《齐木楠雄的灾难》标注 24 话，返回 120 个正篇条目，后 96 个没有章节 ID。 | 继续区分 24 话放送版与 120 条短篇，不能取前 24 条代替整话。 |
| 日期冲突 | 《哆啦A梦》2005 版第 23 话，Bangumi 与 TvTFun 都标 11 月 14 日，[电视台同标题记录](https://www.tv-asahi.co.jp/doraemon//story/0026/)是 11 月 4 日。 | 共享同一错误的日期不能作为两份独立证明。日期只辅助核对，禁止按日期重排。 |

## 拆分版与合集中出现的同号

《柯南》[日版 235](https://www.conanpedia.com/zh-hans/TV235) 是酒窖案，拆分版在 254。[日版 327](https://www.conanpedia.com/zh-hans/TV327) 是赤马案的解决篇，拆分版在 352。核对日文标题、剧情、章节 ID 和来源入口后分别登记。海外版新增集数时只容许完整编号延长，新增集不能沿用上一次偏移。

《火影忍者疾风传》[第 483 话](https://bgm.tv/ep/674482) 的累计号为 703。暴风的 720 集合集仍由前作持有原绑定，派生记录只允许前 220 集之后的区间。再按季内号、累计号及入口摘要限定到复核过的单话。

## 在 iAnime 的落点

1. **保留来源增量。** [目录游标](../tools/import/source_index.py#L153)继续分开跑历史和最近更新，MacCMS 支持小时窗口时沿用。列表时间变化只触发详情复查，按单集稳定入口及版本变化更新候选。不能只靠首页或最末话号发现回填。
2. **补充分集身份。** 在[现有作品绑定](../apps/api/migrations/0007_source_directory.sql#L35)之后、[按数字话号归组](../tools/import/source_index.py#L342)之前，用独立章节表保存作品 ID、章节 ID、类型、累计号和季内号。章节 ID 与原始分集位置分开。保留站内 episode ID、续播记录与评论归属。来源没有章节 ID 时，已复核的版本映射继续生效，歧义项仅供复查。
3. **保留候选和发布的边界。** 同站同集多个入口继续归到[同一候选](../tools/import/source_index.py#L452)。[版本校验](../tools/import/episode_match.py#L95)和[验播](../tools/import/resolve_worker.py#L431)继续执行。按页面记录数或播放器名统计独立双线会虚高。

TvTFun 只用于目录对照。实际的[章节同步](../tools/import/bangumi_episodes.py)、[来源解析](../tools/import/online_sources.py)和[错序版本校验](../tools/import/chapter_editions.py)均直接在 iAnime 执行。章节 ID、季内号、累计号、来源原始位置和播放组摘要分别校验。新版本需再次验证真实片长和跳转解码，保留已有站内分集 ID。
