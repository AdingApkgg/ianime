CREATE INDEX playback_media_path ON playback_line ((split_part(split_part(manifest,'?',1),'#',1)));
CREATE INDEX source_binding_identity ON source_binding (anilist_id,provider);
CREATE INDEX provider_item_fresh ON provider_item (provider,retry_at) WHERE status IN ('new','retry');
