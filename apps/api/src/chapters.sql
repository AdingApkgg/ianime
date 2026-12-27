-- 同时核对目录和已发布的日本动画身份。先在同一作品的所有有效正篇中排除重号。
WITH chapters AS (
    SELECT c.*, s.id AS series_id,
           $2::jsonb -> c.id::text AS checked_date,
           count(*) OVER (PARTITION BY c.ep) AS local_count,
           count(*) OVER (PARTITION BY c.number) AS number_count
    FROM directory_title d
    JOIN series s ON s.slug=d.slug AND s.published AND s.country_code='JP'
    JOIN bangumi_schedule b ON b.subject_id=d.subject_id AND b.anilist_id=s.anilist_id
    JOIN bangumi_chapter c ON c.subject_id=b.subject_id
    WHERE d.slug=$1 AND d.slug='bgm-'||d.subject_id
      AND d.media @> jsonb_build_object('id',b.anilist_id,'countryOfOrigin','JP','isAdult',false)
      AND c.kind=0 AND c.state<>'withdrawn'
), dated AS (
    SELECT c.*,
           CASE WHEN checked_date -> 0 = to_jsonb(ep)
                  AND checked_date -> 1 = to_jsonb(number)
                  AND checked_date ->> 2 = to_char(air_date, 'YYYY-MM-DD')
                THEN (checked_date ->> 3)::date
                ELSE air_date END AS broadcast_day
    FROM chapters c
)
SELECT c.id AS chapter_id, c.ep::text AS episode_key, c.number::int AS number,
       coalesce(nullif(trim(c.name_cn),''),trim(c.name)) AS title,
       to_char(c.broadcast_day,'YYYY-MM-DD') AS air_date
FROM dated c
WHERE c.local_count=1 AND c.number_count=1 AND c.ep>0
  AND c.number BETWEEN 1 AND 99999 AND c.number=trunc(c.number)
  AND (c.broadcast_day IS NULL OR c.broadcast_day <= (now() AT TIME ZONE 'Asia/Tokyo')::date)
  AND (
    (c.state='matched' AND EXISTS (
        SELECT 1 FROM episode e WHERE e.id=c.episode_id AND e.series_id=c.series_id
          AND e.published AND e.episode_key=c.ep::text AND e.sort_order=c.ep
    ))
    -- 允许展示尚无站内记录的标准章节。不能借目录重新显示被隐藏或已改号的站内分集。
    OR (c.state='ready' AND c.episode_id IS NULL AND NOT EXISTS (
        SELECT 1 FROM episode e WHERE e.series_id=c.series_id
          AND (e.episode_key=c.ep::text OR e.sort_order=c.ep)
    ))
  )
ORDER BY c.ep
