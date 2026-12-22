-- 只在显式执行 --seed-demo 时写入。重跑不覆盖已有条目或恢复已下架的线路。
BEGIN;
INSERT INTO series (slug, title, synopsis, year, tags, artwork, published)
VALUES ('sea-train', '海风列车', '夏天的最后一趟列车，沿着海岸线驶向远方。穿过橘色的晚霞，下一站是繁星亮起的海岬。', 2026, ARRAY['治愈', '旅行', '原创短篇'], '/art/sunset.webp', true)
ON CONFLICT (slug) DO NOTHING;

INSERT INTO episode (series_id, episode_key, sort_order, label, title, synopsis, thumbnail, duration_seconds, published)
SELECT s.id, ep.key, ep.pos, ep.label, ep.title, ep.synopsis, ep.art, 24, true
FROM series s CROSS JOIN (VALUES
    ('1', 1, '第 1 集', '落日站台', '汽笛声响起，列车驶过洒满余晖的海面。', '/art/sunset.webp'),
    ('2', 2, '第 2 集', '星夜海岬', '入夜后，海岬的灯塔为末班车点亮归途。', '/art/night.webp')
) AS ep(key, pos, label, title, synopsis, art)
WHERE s.slug = 'sea-train'
ON CONFLICT (series_id, episode_key) DO NOTHING;

INSERT INTO playback_line (episode_id, name, priority, manifest, quality)
SELECT e.id, '线路 ' || l.pos, l.pos, '/media/sea-train/' || e.episode_key || '/' || l.dir || '/index.m3u8', l.quality
FROM episode e JOIN series s ON s.id = e.series_id
CROSS JOIN (VALUES (1, 'a', '720P'), (2, 'b', '480P')) AS l(pos, dir, quality)
WHERE s.slug = 'sea-train' AND e.episode_key IN ('1','2')
ON CONFLICT (episode_id, name) DO NOTHING;
COMMIT;
