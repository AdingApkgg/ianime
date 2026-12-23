# MacCMS V10 的采集与播放设计对照

建议保留 iAnime 的作品级永久绑定和按集验播，优先借鉴 MacCMS 的接口兼容与增量查询。以下对照基于官方 [v2026.1000.4059](https://github.com/magicblack/maccms10/releases/tag/v2026.1000.4059) 对应的 [f29bb61](https://github.com/magicblack/maccms10/commit/f29bb61e052af248241871a06f30d4d751708a00)。源码描述的是接口能力。下文另列旧目录的实际命中情况。

## 一条作品如何到达播放器

| 环节 | MacCMS V10 | iAnime 的取舍 |
| --- | --- | --- |
| 取数与翻页 | [供给接口](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/api/controller/Provide.php#L41-L130) 支持分类、站内 ID、最近若干小时和分页。默认按更新时间倒序。列表只给摘要，`detail` 与 `videolist` 返回详情。[采集端](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L331-L369) 将非列表请求转为 `videolist`，用总数和页大小复算页数。 | [按源扫描](../tools/import/source_index.py#L89-L142) 已分开维护历史页和最近更新页，数据同游标一起提交。保留这套恢复机制。 |
| 绑定与查重 | [分类绑定](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L372-L384) 把来源标识和远端分类号映射到本地分类。入库前[移除远端作品 ID](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L636-L654)，再按 [inrule](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L755-L792) 组合片名、年份、地区等条件，条件为空可回退到片名。 | 同名重制、上下半季容易串作。保留 [日漫身份校验](../tools/import/identity.py#L155-L190) 和 [来源条目唯一绑定](../apps/api/migrations/0007_source_directory.sql#L35-L45)。[追更](../tools/import/source_index.py#L233-L275) 复用已绑定 ID，发现冲突冻结入口，保留旧验播记录。 |
| 分组与更新 | [导入时](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L812-L852) 按播放器编码筛选，本地未配置的编码会被跳过。[二次更新](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L939-L1030) 受字段规则和锁定状态约束。新组追加，同编码组可整组替换或按分集字符串合并去重。 | 同集换签会产生不同字符串，整组替换又可能丢失暂缺的集。[候选按来源和集更新](../tools/import/source_index.py#L206-L227)，[验播发布时复核版本、租约和媒体路径](../tools/import/resolve_worker.py#L215-L238)。 |
| 选集与播放 | [组装播放表](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common.php#L3016-L3073) 时按启用状态和排序配置展示播放组，保留原组号 `sid`。[组内序号](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common.php#L3098-L3118) 为 `nid`。控制器据此[取当前和下一条地址、选择播放器](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/controller/All.php#L847-L899)。 | 组内第二条可能是第 3 集。iAnime 应继续按明确集号对齐，再按[独立来源](../tools/import/resolve_worker.py#L23-L53)计数。[播放器](../apps/web/app/components/player.tsx#L53-L135) 对同文件镜像可沿用缓冲，异构线路按时间点恢复。 |

MacCMS 的地址字段通常用 `$$$` 分组、`#` 分集，单集格式为 `标签$地址`，还可在末尾加 `$播放器编码` 覆盖当前组的播放器。[单集拆分](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common.php#L3098-L3118) 还允许缺标签时按位置命名。iAnime 对缺号、倒序、夹杂预告的列表应继续拒绝按位置猜集数。

## 已兼容的接口变体

- [官方详情接口筛选多组](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/api/controller/Provide.php#L184-L213) 时，`vod_play_from` 可用逗号连接，`vod_play_url` 仍用 `$$$` 分组。[iAnime](../tools/import/provider_feed.py#L169-L212) 按原顺序配对。缺组、空组、重复编码、混用组名分隔符或分隔符重叠时拒绝整条映射。
- 分集第三字段只在地址没有查询串、编码已在同一条目中声明时生效。查询串中的 `$` 按原文保留，避免截断签名。仍只接受带明确集号的 HTTPS HLS 或 MP4 直链，已确认的单集作品可使用正片标签。
- [MacCMS 采集端](https://github.com/magicblack/maccms10/blob/f29bb61e052af248241871a06f30d4d751708a00/application/common/model/Collect.php#L385-L403) 还识别以播放器编码为键、分集串为值的 `dl` 对象。iAnime [先按键序展开](../tools/import/provider_feed.py#L98-L137)再算修订摘要，数据库仍保存原有两个播放字段。两套表示冲突时跳过该条目。

旧目录中有 **47,795 条**带 `vod_play_url` 的记录。聚合查询没有命中逗号分隔组名或可识别的分集第三字段。现有证据不支持把这两种变体归为旧目录缺集的主因。旧库只保存标准播放字段，无法据此判断原始响应中 `dl` 的使用比例。

## 后续优先级

1. **P1 缩小追更范围。** [请求层](../tools/import/provider_feed.py#L321-L332) 已支持 `h`，当前扫描没有传入。按源验证时间过滤是否生效，再按上次成功时间加重叠窗口拉取，保留历史游标和周期性补扫。先回放跨页同时间戳、延迟更新、宕机恢复，确认无漏集再切换。对不支持时间过滤的来源沿用原策略。
2. **P2 展示每个来源的处理结果。** 分开记录发现播放组数、有效集号、候选集、验播成功集、双来源可播集。用同一部番中甲组有 1、3 集，乙组有 1、2 集的样本验收。两组均通过验播且来源独立时，只有第 1 集达到双线路。
