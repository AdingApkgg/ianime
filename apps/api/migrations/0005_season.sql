-- 只保留已校验的日本动画条目。匹配失败的待追番不会进入公开目录。
CREATE TABLE season_watch (
    anilist_id integer PRIMARY KEY CHECK (anilist_id > 0),
    native_title text NOT NULL,
    season_year integer NOT NULL,
    season text NOT NULL CHECK (season IN ('WINTER','SPRING','SUMMER','FALL')),
    season_name text NOT NULL,
    aired integer NOT NULL CHECK (aired > 0),
    total_episodes integer CHECK (total_episodes >= aired),
    next_air_at bigint,
    finished boolean NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX season_watch_active ON season_watch(season_year,season) WHERE NOT finished;
