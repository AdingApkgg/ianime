-- 解析器和点播 API 共用。c 是候选，a 是来源，e 是站内正篇。
-- 这几部同时存在分篇、合篇或重排版。旧队列的同名同号不能作为正篇凭据。
CASE
    WHEN a.slug NOT IN ('bgm-899','bgm-2166','bgm-40388','bgm-18692') THEN 'normal'
    WHEN 'bgm-' || (c.descriptor#>>'{chapter,subject}') = a.slug
     AND c.descriptor#>>'{chapter,ep}' = e.episode_key
     AND c.descriptor#>>'{chapter,chapter}' = c.descriptor#>>'{edition,chapter}'
     AND c.descriptor#>>'{edition,signature}' ~ '^[a-f0-9]{64}$'
     AND jsonb_typeof(c.descriptor->'source_numbers') = 'object'
        THEN 'reviewed'
    -- 仅允许给现有临时入口续签。发布事务再次锁定原行，核对同一媒体地址和线路名。
    -- 后台整库调度可一次构造临时线集合，避免对每个历史候选再扫描一次播放表。
    WHEN (c.episode_id,c.source_id) IN (
        SELECT prior.episode_id, prior.provider FROM playback_line prior
        WHERE prior.enabled AND prior.available AND prior.expires_at IS NOT NULL
    ) THEN 'renew'
END
