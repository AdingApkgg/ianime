CREATE TABLE series (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9-]+$'),
    title text NOT NULL,
    synopsis text NOT NULL,
    year integer NOT NULL,
    tags text[] NOT NULL DEFAULT '{}',
    artwork text NOT NULL,
    published boolean NOT NULL DEFAULT false
);

CREATE TABLE episode (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    series_id integer NOT NULL REFERENCES series(id),
    episode_key text NOT NULL CHECK (episode_key ~ '^[a-z0-9-]+$'),
    sort_order integer NOT NULL,
    label text NOT NULL,
    title text NOT NULL,
    synopsis text NOT NULL,
    thumbnail text NOT NULL,
    duration_seconds integer NOT NULL CHECK (duration_seconds > 0),
    published boolean NOT NULL DEFAULT false,
    UNIQUE (series_id, episode_key),
    UNIQUE (series_id, sort_order)
);

CREATE TABLE playback_line (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    episode_id integer NOT NULL REFERENCES episode(id),
    name text NOT NULL,
    priority integer NOT NULL,
    manifest text NOT NULL CHECK (manifest ~ '^(https://|/media/)'),
    quality text NOT NULL,
    enabled boolean NOT NULL DEFAULT true,
    UNIQUE (episode_id, name),
    UNIQUE (episode_id, manifest)
);

CREATE VIEW playable_episode AS
SELECT e.* FROM episode e
JOIN series s ON e.series_id = s.id
WHERE e.published AND s.published AND EXISTS (
    SELECT 1 FROM playback_line l WHERE l.episode_id = e.id AND l.enabled
);
