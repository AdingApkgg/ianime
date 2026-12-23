-- 临时地址到期即从播放接口和目录消失。刷新失败保留管理端记录。
ALTER TABLE playback_line ADD COLUMN expires_at timestamptz;

CREATE VIEW playable_line AS
SELECT * FROM playback_line
WHERE enabled AND available AND (expires_at IS NULL OR expires_at > now());

CREATE OR REPLACE VIEW playable_episode AS
SELECT e.* FROM episode e JOIN series s ON e.series_id = s.id
WHERE e.published AND s.published AND (
    (s.country_code = 'JP' AND s.anilist_id IS NOT NULL) OR
    (s.source_id IS NULL AND s.slug = 'sea-train' AND current_setting('ianime.demo',true) = 'on')
) AND EXISTS (
    SELECT 1 FROM playable_line l WHERE l.episode_id=e.id
);
