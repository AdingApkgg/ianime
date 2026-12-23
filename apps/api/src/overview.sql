WITH shows AS (
    SELECT id,slug,title,published,source_id,anilist_id,country_code,artwork
    FROM series WHERE $1='' OR slug=$1 OR strpos(lower(title),lower($1))>0
), matching_sources AS (
    SELECT id FROM anime_source WHERE $1='' OR slug=$1 OR slug IN (SELECT slug FROM shows)
)
SELECT jsonb_build_object(
  'source_count', (SELECT count(*) FROM matching_sources),
  'show_count', (SELECT count(*) FROM shows),
  'seasonal', COALESCE((
      SELECT jsonb_agg(to_jsonb(w) ORDER BY w.next_air_at, w.anilist_id) FROM (
          SELECT w.*, (SELECT count(*) FROM playable_episode e WHERE e.series_id=s.id) AS ready
          FROM season_watch w LEFT JOIN shows s ON s.anilist_id=w.anilist_id
          WHERE $1='' OR s.id IS NOT NULL
          ORDER BY w.next_air_at,w.anilist_id LIMIT 100
      ) w
  ), '[]'),
  'sources', COALESCE((
      SELECT jsonb_agg(to_jsonb(src) ORDER BY id) FROM (
          SELECT a.*, b.provider, b.last_indexed, c.next_head_at, c.paused_until
          FROM anime_source a JOIN matching_sources m USING(id)
          LEFT JOIN source_binding b ON b.source_id=a.id
          LEFT JOIN provider_cursor c ON c.provider=b.provider
          ORDER BY a.id LIMIT 24 OFFSET $4::bigint*24
      ) src
  ), '[]'),
  'jobs', COALESCE((
      SELECT jsonb_agg(to_jsonb(j) ORDER BY j.updated_at DESC) FROM
        (SELECT * FROM import_job WHERE source_id IN (SELECT id FROM matching_sources)
         ORDER BY updated_at DESC LIMIT 40) j
  ), '[]'),
  'catalog', COALESCE((
    SELECT jsonb_agg(jsonb_build_object(
      'id', s.id, 'slug', s.slug, 'title', s.title, 'published', s.published,
      'source_id', s.source_id, 'anilist_id', s.anilist_id, 'country_code', s.country_code,
      'artwork', s.artwork, 'episode_count', (SELECT count(*) FROM episode WHERE series_id=s.id),
      'episodes', COALESCE((
        SELECT jsonb_agg(jsonb_build_object(
          'id', e.id, 'label', e.label, 'key', e.episode_key, 'title', e.title,
          'published', e.published, 'duration', e.duration_seconds,
          'lines', COALESCE((SELECT jsonb_agg(jsonb_build_object(
            'id', l.id, 'name', l.name, 'quality', l.quality, 'enabled', l.enabled,
            'available', l.available AND (l.expires_at IS NULL OR l.expires_at > now()), 'provider', l.provider
          ) ORDER BY l.priority, l.id) FROM playback_line l WHERE l.episode_id=e.id), '[]')
        ) ORDER BY e.sort_order) FROM (
            SELECT * FROM episode WHERE series_id=s.id ORDER BY sort_order LIMIT 24 OFFSET $3::bigint*24
        ) e
      ), '[]')
    ) ORDER BY s.id DESC) FROM (SELECT * FROM shows ORDER BY id DESC LIMIT 6 OFFSET $2::bigint*6) s
  ), '[]')
)
