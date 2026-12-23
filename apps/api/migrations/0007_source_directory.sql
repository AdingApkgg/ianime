-- 只增加新表。现有番剧、分集、验播记录和后台开关原样保留。
CREATE TABLE provider_cursor (
    provider text PRIMARY KEY,
    next_page integer NOT NULL DEFAULT 1 CHECK (next_page >= 1),
    head_page integer NOT NULL DEFAULT 1 CHECK (head_page >= 1),
    next_head_at timestamptz NOT NULL DEFAULT now(),
    backfill_finished_at timestamptz,
    paused_until timestamptz,
    last_error text,
    checked_at timestamptz
);
CREATE TABLE directory_title (
    slug text PRIMARY KEY,
    position integer NOT NULL UNIQUE CHECK (position>0),
    subject_id integer NOT NULL UNIQUE,
    catalog jsonb NOT NULL,
    media jsonb,
    checked_at timestamptz
);
CREATE TABLE provider_item (
    provider text NOT NULL REFERENCES provider_cursor,
    external_id text NOT NULL,
    title text NOT NULL,
    year integer,
    revision text NOT NULL,
    payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'new'
       CHECK (status IN ('new','bound','unmatched','conflict','retry')),
    retry_at timestamptz NOT NULL DEFAULT now(),
    seen_at timestamptz NOT NULL DEFAULT now(),
    error text,
    PRIMARY KEY (provider,external_id)
);
CREATE INDEX provider_item_pending ON provider_item (provider,status,retry_at);
-- 一个源站条目只能绑定一部番。名称、译名或榜单位置改变均不得改绑。
CREATE TABLE source_binding (
    source_id text PRIMARY KEY REFERENCES anime_source,
    provider text NOT NULL,
    external_id text NOT NULL,
    anilist_id integer NOT NULL,
    bound_at timestamptz NOT NULL DEFAULT now(),
    last_indexed timestamptz,
    UNIQUE (provider,external_id),
    FOREIGN KEY (provider,external_id) REFERENCES provider_item
);
CREATE TABLE source_candidate (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id text NOT NULL REFERENCES anime_source,
    episode_id integer NOT NULL REFERENCES episode,
    revision text NOT NULL,
    descriptor jsonb NOT NULL,
    active boolean NOT NULL DEFAULT true,
    retry_at timestamptz NOT NULL DEFAULT now(),
    requested_at timestamptz,
    lease_until timestamptz,
    lease_id text,
    resolved_at timestamptz,
    attempts integer NOT NULL DEFAULT 0,
    last_error text,
    UNIQUE (source_id,episode_id)
);
CREATE INDEX candidate_demand ON source_candidate (requested_at) WHERE active AND requested_at IS NOT NULL;
CREATE INDEX candidate_episode ON source_candidate (episode_id) WHERE active;
CREATE INDEX candidate_background ON source_candidate (retry_at) WHERE active;
CREATE INDEX playback_provider_episode ON playback_line(provider,episode_id);
CREATE VIEW indexed_episode AS
SELECT e.* FROM episode e JOIN series s ON s.id=e.series_id
WHERE s.published AND e.published AND s.country_code='JP' AND s.anilist_id IS NOT NULL
AND EXISTS (
    SELECT 1 FROM source_candidate c JOIN anime_source a ON a.id=c.source_id
    WHERE c.episode_id=e.id AND c.active AND a.enabled AND a.slug=s.slug
    AND NOT EXISTS (SELECT 1 FROM playback_line l WHERE l.episode_id=e.id AND l.provider=c.source_id AND NOT l.enabled)
);
