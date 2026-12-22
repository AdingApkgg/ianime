ALTER TABLE anime_source DROP CONSTRAINT anime_source_kind_check;
ALTER TABLE anime_source
    ADD CONSTRAINT anime_source_kind_check CHECK (kind IN ('archive','maccms','kazumi')),
    ADD COLUMN rule_name text,
    ADD COLUMN rule_version text,
    ADD COLUMN search_mode text,
    ADD COLUMN chapter_mode text,
    ADD COLUMN rule_digest text;

ALTER TABLE series
    ADD COLUMN anilist_id integer UNIQUE CHECK (anilist_id > 0),
    ADD COLUMN country_code text CHECK (country_code = 'JP');

-- 保留旧条目供管理端核对。仅通过产地校验的作品进入正式目录。
CREATE OR REPLACE VIEW playable_episode AS
SELECT e.* FROM episode e JOIN series s ON e.series_id = s.id
WHERE e.published AND s.published AND (
    (s.country_code = 'JP' AND s.anilist_id IS NOT NULL) OR
    (s.source_id IS NULL AND s.slug = 'sea-train' AND current_setting('ianime.demo',true) = 'on')
) AND EXISTS (
    SELECT 1 FROM playback_line l WHERE l.episode_id=e.id AND l.enabled AND l.available
);
