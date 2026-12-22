-- 采集开关与实际播放资格分开。保留上次成功的解码证据，不存请求头或页面内容。
ALTER TABLE anime_source
    ADD COLUMN rule_indexed boolean,
    ADD COLUMN playback_probe jsonb;
