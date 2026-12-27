-- 同一快照下分开统计目录条目、候选入口和分集。仅汇总字段可离开查询。
WITH published AS (
    SELECT e.id, e.series_id, s.anilist_id, s.slug
    FROM episode e JOIN series s ON s.id=e.series_id
    WHERE s.published AND e.published AND s.country_code='JP' AND s.anilist_id IS NOT NULL
), candidates AS (
    SELECT c.id, c.source_id, c.episode_id, b.provider, c.resolved_at, c.requested_at,
           regexp_replace(lower(coalesce(a.rule_name,b.provider)),'-film$','') AS site,
           c.last_error, c.retry_at, c.attempts, c.lease_until>now() AS working,
           CASE WHEN c.last_error IS NOT NULL OR c.attempts>0 THEN 'failed'
                WHEN c.resolved_at IS NOT NULL THEN 'passed' ELSE 'untested' END AS result
    FROM source_candidate c
    JOIN source_binding b ON b.source_id=c.source_id
    JOIN anime_source a ON a.id=c.source_id AND a.enabled
    JOIN published e ON e.id=c.episode_id AND e.slug=a.slug AND e.anilist_id=b.anilist_id
    WHERE c.active AND NOT EXISTS (
        SELECT 1 FROM playback_line l
        WHERE l.episode_id=c.episode_id AND l.provider=c.source_id AND NOT l.enabled
    )
), live AS (
    -- 暂停采集不下架既有线路。旧线路没有绑定时沿用采集器的规则名/来源 ID。
    SELECT l.episode_id, l.quality, lower(coalesce(b.provider,a.rule_name,l.provider)) AS owner,
           regexp_replace(lower(coalesce(a.rule_name,b.provider,l.provider)),'-film$','') AS site,
           lower(substring(l.manifest FROM '^https://([^/:?#]+)')) AS host,
           split_part(split_part(l.manifest,'?',1),'#',1) AS media
    FROM playable_line l JOIN published e ON e.id=l.episode_id
    LEFT JOIN source_binding b ON b.source_id=l.provider
    LEFT JOIN anime_source a ON a.id=l.provider
), independent AS (
    -- 只在通过独立性检查的两条线路之间判断。第三条恰好是站外播放器时不能算成必须站外点播。
    SELECT x.episode_id, x.owner,
           bool_or(x.quality='HLS' AND y.quality='HLS') AS hls_pair,
           bool_or(x.quality<>'EMBED' AND y.quality<>'EMBED') AS direct_pair
    FROM live x JOIN live y ON y.episode_id=x.episode_id AND x.owner<>y.owner AND x.site<>y.site
                              AND x.host<>y.host AND x.media<>y.media
    GROUP BY x.episode_id, x.owner
), playable AS (
    SELECT DISTINCT l.episode_id, i.episode_id IS NOT NULL AS dual, i.dual_hls, i.dual_embed_required
    FROM live l LEFT JOIN (
        SELECT episode_id, bool_or(hls_pair) AS dual_hls, NOT bool_or(direct_pair) AS dual_embed_required
        FROM independent GROUP BY episode_id
    ) i USING (episode_id)
), by_episode AS (
    SELECT episode_id, count(DISTINCT site) AS origins,
           bool_or(result='failed') AS failed, bool_or(resolved_at IS NOT NULL) AS resolved,
           bool_or(working) AS working, bool_or(requested_at IS NOT NULL) AS requested
    FROM candidates GROUP BY episode_id
), coverage AS (
    SELECT e.series_id, a.origins, a.working, a.requested, l.dual, l.dual_hls, l.dual_embed_required,
           CASE WHEN l.episode_id IS NOT NULL THEN 'playable'
                WHEN a.failed THEN 'failed'
                WHEN a.resolved THEN 'stale' ELSE 'untested' END AS state
    FROM published e LEFT JOIN by_episode a ON a.episode_id=e.id
    LEFT JOIN playable l ON l.episode_id=e.id
    WHERE a.episode_id IS NOT NULL OR l.episode_id IS NOT NULL
), totals AS (
    SELECT count(*) AS episodes, count(DISTINCT series_id) AS shows,
           count(*) FILTER (WHERE origins>0) AS indexed,
           count(*) FILTER (WHERE origins>=2) AS multi_candidate,
           count(*) FILTER (WHERE state='untested') AS untested,
           count(*) FILTER (WHERE state='failed') AS failed,
           count(*) FILTER (WHERE state='stale') AS stale,
           count(*) FILTER (WHERE state='playable') AS playable,
           count(DISTINCT series_id) FILTER (WHERE state='playable') AS playable_shows,
           count(*) FILTER (WHERE dual) AS dual,
           count(*) FILTER (WHERE dual_hls) AS dual_hls,
           count(*) FILTER (WHERE dual_embed_required) AS dual_embed_required,
           count(*) FILTER (WHERE working) AS working,
           count(*) FILTER (WHERE requested) AS requested
    FROM coverage
), items AS (
    SELECT provider, count(*) AS records,
           count(*) FILTER (WHERE status='new') AS pending,
           count(*) FILTER (WHERE status='unmatched') AS unmatched,
           count(*) FILTER (WHERE status='conflict') AS conflicts,
           count(*) FILTER (WHERE status='retry') AS retrying
    FROM provider_item GROUP BY provider
), bindings AS (
    SELECT b.provider, count(*) AS bindings,
           count(*) FILTER (WHERE a.enabled) AS enabled, max(b.last_indexed) AS indexed_at
    FROM source_binding b JOIN anime_source a ON a.id=b.source_id GROUP BY b.provider
), checks AS (
    SELECT provider, count(*) AS candidates,
           count(*) FILTER (WHERE result='untested') AS untested,
           count(*) FILTER (WHERE result='failed') AS failed,
           count(*) FILTER (WHERE result='passed') AS passed,
           max(resolved_at) AS last_pass_at
    FROM candidates GROUP BY provider
), contribution AS (
    SELECT l.owner, count(DISTINCT l.episode_id) AS playable,
           count(DISTINCT i.episode_id) AS dual
    FROM live l LEFT JOIN independent i USING (episode_id,owner) GROUP BY l.owner
), providers AS (
    SELECT p.provider, p.next_page, p.head_page, p.next_head_at, p.backfill_finished_at,
           $1::jsonb -> p.provider AS head_window,
           p.paused_until, p.last_error, p.checked_at, b.indexed_at, c.last_pass_at,
           coalesce(m.records,0) AS records, coalesce(m.pending,0) AS pending,
           coalesce(m.unmatched,0) AS unmatched, coalesce(m.conflicts,0) AS conflicts,
           coalesce(m.retrying,0) AS retrying,
           coalesce(b.bindings,0) AS bindings, coalesce(b.enabled,0) AS enabled,
           coalesce(c.candidates,0) AS candidates, coalesce(c.untested,0) AS untested,
           coalesce(c.failed,0) AS failed, coalesce(c.passed,0) AS passed,
           coalesce(v.playable,0) AS playable, coalesce(v.dual,0) AS dual
    FROM provider_cursor p LEFT JOIN items m USING(provider)
    LEFT JOIN bindings b USING(provider) LEFT JOIN checks c USING(provider)
    LEFT JOIN contribution v ON v.owner=lower(p.provider)
), recent AS (
    -- resolved_at 是当前修订最后一次成功的时间。刷新失败不会清空它。
    SELECT * FROM (
        SELECT DISTINCT ON (provider,episode_id) provider,episode_id,source_id,resolved_at
        FROM candidates WHERE resolved_at IS NOT NULL
        ORDER BY provider,episode_id,resolved_at DESC,id DESC
    ) checks
    ORDER BY resolved_at DESC,episode_id DESC,provider LIMIT 12
), failures AS (
    SELECT provider,episode_id,last_error,retry_at,attempts
    FROM candidates WHERE result='failed' AND NOT coalesce(working,false)
    ORDER BY retry_at,id LIMIT 12
)
SELECT jsonb_build_object(
    'as_of', now(), 'coverage', (SELECT to_jsonb(t) FROM totals t),
    'providers', coalesce((SELECT jsonb_agg(to_jsonb(p) ORDER BY p.playable DESC,p.provider)
                           FROM providers p), '[]'),
    'recent', coalesce((SELECT jsonb_agg(jsonb_build_object(
        'provider',r.provider,'title',s.title,'slug',s.slug,'label',e.label,
        'resolved_at',r.resolved_at,'dual',coalesce(l.dual,false),
        'height',CASE WHEN jsonb_typeof(probe->'height')='number' THEN probe->'height' END,
        'frames',CASE WHEN jsonb_typeof(probe->'frames')='number' THEN probe->'frames' END,
        'live',EXISTS (SELECT 1 FROM live v WHERE v.episode_id=e.id AND v.owner=lower(r.provider))
    ) ORDER BY r.resolved_at DESC,r.episode_id DESC,r.provider)
        FROM recent r JOIN episode e ON e.id=r.episode_id JOIN series s ON s.id=e.series_id
        LEFT JOIN playable l ON l.episode_id=e.id
        JOIN anime_source a ON a.id=r.source_id
        LEFT JOIN LATERAL (
            SELECT value AS probe FROM jsonb_array_elements(
                CASE WHEN jsonb_typeof(a.playback_probe)='array' THEN a.playback_probe ELSE '[]' END
            ) WHERE value->>'episode'=e.episode_key LIMIT 1
        ) evidence ON true), '[]'),
    'failures', coalesce((SELECT jsonb_agg(jsonb_build_object(
        'provider',f.provider,'title',s.title,'slug',s.slug,'label',e.label,
        'last_error',f.last_error,'attempts',f.attempts,'retry_at',f.retry_at
    ) ORDER BY f.retry_at,f.episode_id,f.provider)
        FROM failures f JOIN episode e ON e.id=f.episode_id JOIN series s ON s.id=e.series_id), '[]')
)
