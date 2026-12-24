# MacCMS V10 的采集与播放设计对照

建议保留 iAnime 的作品级永久绑定和按集验播，优先借鉴 MacCMS 的接口兼容与增量查询。以下对照基于官方 [v2026.1000.4059](https://github.com/magicblack/maccms10/releases/tag/v2026.1000.4059) 对应的 [f29bb61](https://github.com/magicblack/maccms10/commit/f29bb61e052af248241871a06f30d4d751708a00)。源码描述的是接口能力。下文另列旧目录的实际命中情况。

## 一条作品如何到达播放器

| 环节 | MacCMS V10 | iAnime 的取舍 |
| --- | --- | --- |
| 取数与翻页 | [供给接口](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/api/controller/Provide.php#L41-L130) 支持分类、站内 ID、最近若干小时和分页。默认按更新时间倒序。列表只给摘要，`detail` 与 `videolist` 返回详情。[采集端](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L331-L369) 将非列表请求转为 `videolist`，用总数和页大小复算页数。 | [按源扫描](../tools/import/source_index.py#L152-L232) 已分开维护历史页和最近更新页，数据同游标一起提交。保留这套恢复机制。 |
| 绑定与查重 | [分类绑定](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L372-L384) 把来源标识和远端分类号映射到本地分类。入库前[移除远端作品 ID](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L636-L654)，再按 [inrule](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L755-L792) 组合片名、年份、地区等条件，条件为空可回退到片名。 | 同名重制、上下半季容易串作。保留 [日漫身份校验](../tools/import/identity.py#L155-L190) 和 [来源条目唯一绑定](../apps/api/migrations/0007_source_directory.sql#L35-L45)。[追更](../tools/import/source_index.py#L354-L402) 复用已绑定 ID，发现冲突冻结入口，保留旧验播记录。 |
| 分组与更新 | [导入时](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L812-L852) 按播放器编码筛选，本地未配置的编码会被跳过。[二次更新](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L939-L1030) 受字段规则和锁定状态约束。新组追加，同编码组可整组替换或按分集字符串合并去重。 | 同集换签会产生不同字符串，整组替换又可能丢失暂缺的集。[候选按来源和集更新](../tools/import/source_index.py#L280-L338)，[验播发布时复核版本、租约和媒体路径](../tools/import/resolve_worker.py#L215-L238)。 |
| 选集与播放 | [组装播放表](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common.php#L3016-L3073) 时按启用状态和排序配置展示播放组，保留原组号 `sid`。[组内序号](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common.php#L3098-L3118) 为 `nid`。控制器据此[取当前和下一条地址、选择播放器](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/controller/All.php#L847-L899)。 | 组内第二条可能是第 3 集。iAnime 应继续按明确集号对齐，再按[独立来源](../tools/import/resolve_worker.py#L23-L53)计数。[播放器](../apps/web/app/components/player.tsx#L53-L135) 对同文件镜像可沿用缓冲，异构线路按时间点恢复。 |

MacCMS 的地址字段通常用 `$$$` 分组、`#` 分集，单集格式为 `标签$地址`，还可在末尾加 `$播放器编码` 覆盖当前组的播放器。[单集拆分](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common.php#L3098-L3118) 还允许缺标签时按位置命名。iAnime 对缺号、倒序、夹杂预告的列表应继续拒绝按位置猜集数。

## 已兼容的接口变体

- [官方详情接口筛选多组](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/api/controller/Provide.php#L184-L213) 时，`vod_play_from` 可用逗号连接，`vod_play_url` 仍用 `$$$` 分组。[iAnime](../tools/import/provider_feed.py#L178-L222) 按原顺序配对。缺组、空组、重复编码、混用组名分隔符或分隔符重叠时拒绝整条映射。
- 分集第三字段只在地址没有查询串、编码已在同一条目中声明时生效。查询串中的 `$` 按原文保留，避免截断签名。仍只接受带明确集号的 HTTPS HLS 或 MP4 直链，已确认的单集作品可使用正片标签。
- [MacCMS 采集端](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L385-L403) 还识别以播放器编码为键、分集串为值的 `dl` 对象。iAnime [先按键序展开](../tools/import/provider_feed.py#L103-L142)再算修订摘要，数据库仍保存原有两个播放字段。两套表示冲突时跳过该条目。

旧目录中有 **47,795 条**带 `vod_play_url` 的记录。聚合查询没有命中逗号分隔组名或可识别的分集第三字段。现有证据不支持把这两种变体归为旧目录缺集的主因。旧库只保存标准播放字段，无法据此判断原始响应中 `dl` 的使用比例。

## 按源启用小时增量

先对同一分类比较普通请求与带 `h` 的 [MacCMS 详情请求](../tools/import/provider_feed.py#L331-L354)，核对返回条目的更新时间、页数和空结果。确认源站确实按小时过滤后，在 [providers.json](../tools/import/providers.json) 的对应来源设置 `"incremental_hours": true`。电影分类默认继承，可在 `film` 内单独设为 `false`。未启用的来源和 HTML 站点沿用原策略。历史回填、快照重放、迟到记录的末页补查都不带 `h`。

- [首次追更及每隔 24 小时](../tools/import/source_index.py#L118-L151)从最新页开始，不限时间。若目录够长，至少检查前四页，之后遇到已有且未变化的日漫页才停。历史目录由独立的回填任务覆盖。
- 其余轮次将距上次成功扫描**开始时刻**的小时数向上取整，再多取一小时。间隔 10 分钟用 `h=2`，间隔 125 分钟用 `h=4`。窗口内即使一页全是旧记录或被地区过滤，也继续读到末页。合法空结果计为成功。
- [续跑](../tools/import/source_index.py#L188-L232)时重算窗口长度，复查上次末页的原始 ID 顺序和更新时间。仅扩大 `h` 或总页数变化可以继续，边界移动或原后续页消失则回到首页。每次任务最多推进四个最新页，续跑另查一次边界。若源站连续改序导致整轮 24 小时仍未完成，重新执行不带 `h` 的复查。
- 首次使用时由采集进程建立 `provider_head_window`，不改 Rust 迁移。每页与来源条目一起提交。进行中的 `started_at` 和 `next_page` 用于恢复，完成后 `started_at` 置空，`last_success_at` 更新为整轮开始时间，`hours` 保留该轮参数，无时间限制时为空。失败不推进成功时间，遵守来源暂停。响应格式错误等暂停结束再用普通目录复查。

[接口测试](../tools/import/test_provider_feed.py)覆盖开关、参数和原始页摘要。[数据库回归](../tools/import/test_source_index.py)覆盖跨页同时间戳、失败后扩窗、翻页漂移、空响应、每日复查、事务回滚及来源暂停。实时分页接口没有快照保证，未更新时间且长期停留在旧页的改动仍可能漏收。

## 管理后台

在 `/dash/anime` 登录后查看「采集与验播」。页面通过带管理令牌的 `GET /api/admin/stats` 读取统计，页面可见时每 45 秒更新。按来源 ID 可查回填进度、增量窗口、绑定、候选、失败、暂停和双线贡献。未启用小时窗口的来源继续显示按页增量。

候选按入口统计。全站可播按已发布的日本动画分集去重，排除停用、失效或过期的线路。独立双线还要核对不同来源站、媒体主机和媒体路径。同一站的电影分类、分集条目和镜像不能重复计数。失败列表展示下次可重试时间。

单独收录的 OAD 用 `provider_aliases.json` 的 `target_episode` 标记目标集号。仅在外部 ID、作品、源站年份、总集数和单条入口都复核通过时绑定。

如果正片播放表包含独立特别篇，使用 `parent_anilist` 核对正片绑定，`special_label` 严格匹配该话的原始标签。外部 ID 按 `正片ID:special:特别篇的Bangumi编号` 单独登记，保留正片来源和集号。标签消失或组内重复时暂停该候选。分集时长以 Bangumi 记录为依据，例如[续・终物语第六集](https://bgm.tv/subject/233926/ep)为 32 分 12 秒。

iKun 的 HLS 验播允许从 `bfikuncdn.com` 清单请求 `kkzycdn.com:65` 的 HTTPS TS 分片。采集入口保持默认 HTTPS 端口，解析和验播均保留公网地址检查与证书校验。
