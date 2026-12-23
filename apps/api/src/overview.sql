SELECT jsonb_build_object(
  'seasonal', COALESCE((
      SELECT jsonb_agg(to_jsonb(w) ORDER BY w.next_air_at, w.anilist_id) FROM season_watch w
  ), '[]'),
  'sources', COALESCE((
      SELECT jsonb_agg(to_jsonb(src) ORDER BY id) FROM anime_source src
  ), '[]'),
  'jobs', COALESCE((
      SELECT jsonb_agg(to_jsonb(j) ORDER BY j.updated_at DESC) FROM
        (SELECT * FROM import_job ORDER BY updated_at DESC LIMIT 100) j
  ), '[]'),
  'catalog', COALESCE((
    SELECT jsonb_agg(jsonb_build_object(
      'id', s.id, 'slug', s.slug, 'title', s.title, 'published', s.published,
      'source_id', s.source_id, 'anilist_id', s.anilist_id, 'country_code', s.country_code,
      'artwork', s.artwork, 'episodes', COALESCE((
        SELECT jsonb_agg(jsonb_build_object(
          'id', e.id, 'label', e.label, 'key', e.episode_key, 'title', e.title,
          'published', e.published, 'duration', e.duration_seconds,
          'lines', COALESCE((SELECT jsonb_agg(jsonb_build_object(
            'id', l.id, 'name', l.name, 'quality', l.quality, 'enabled', l.enabled,
            'available', l.available AND (l.expires_at IS NULL OR l.expires_at > now()), 'provider', l.provider
          ) ORDER BY l.priority, l.id) FROM playback_line l WHERE l.episode_id=e.id), '[]')
        ) ORDER BY e.sort_order) FROM episode e WHERE e.series_id=s.id
      ), '[]')
    ) ORDER BY s.id DESC) FROM series s
  ), '[]')
)
