CREATE TABLE anime_source (
    id text PRIMARY KEY CHECK (id ~ '^[a-z0-9-]+$'),
    kind text NOT NULL CHECK (kind IN ('archive','maccms')),
    name text NOT NULL,
    slug text NOT NULL,
    enabled boolean NOT NULL DEFAULT false,
    interval_minutes integer NOT NULL CHECK (interval_minutes BETWEEN 10 AND 43200),
    next_run_at timestamptz NOT NULL DEFAULT now(),
    last_poll_at timestamptz,
    last_run_at timestamptz,
    last_finish_at timestamptz,
    last_error text
);

ALTER TABLE series
    ADD COLUMN source_id text UNIQUE REFERENCES anime_source(id),
    ADD COLUMN credit text,
    ADD COLUMN homepage text,
    ADD COLUMN license_url text;
ALTER TABLE playback_line
    ADD COLUMN origin text,
    ADD COLUMN license_url text,
    ADD COLUMN provider text REFERENCES anime_source(id),
    ADD COLUMN asset_key text,
    ADD COLUMN byte_length bigint CHECK (byte_length > 0),
    ADD COLUMN available boolean NOT NULL DEFAULT true;

-- 已发布版本和正在处理的版本分开记，重试失败时旧版仍可用。
CREATE TABLE import_job (
    source_id text NOT NULL REFERENCES anime_source(id),
    episode_key text NOT NULL,
    title text NOT NULL,
    state text NOT NULL CHECK (state IN ('pending','running','ready','failed')),
    attempts integer NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now(),
    last_error text,
    revision text,
    episode_id integer REFERENCES episode(id),
    PRIMARY KEY(source_id, episode_key)
);

CREATE INDEX import_job_updated ON import_job(updated_at DESC);

CREATE OR REPLACE VIEW playable_episode AS
SELECT e.* FROM episode e JOIN series s ON e.series_id = s.id
WHERE e.published AND s.published AND EXISTS (
    SELECT 1 FROM playback_line l WHERE l.episode_id=e.id AND l.enabled AND l.available
);
