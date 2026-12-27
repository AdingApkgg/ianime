// 公开索引只返回待解析集号和数量。候选地址和原始请求参数始终留在采集端。
use crate::unavailable;
use axum::{
    Json,
    extract::{Path, State},
    http::StatusCode,
};
use serde::Serialize;
use sqlx::{FromRow, PgPool};
use utoipa::ToSchema;

// 目录和点播必须命中同一条可领取的候选，不能借同集另一个来源的审核结果排队。
macro_rules! eligible {
    () => {
        concat!(
            " c.active AND a.enabled AND (",
            include_str!("../../../tools/import/candidate_mode.sql"),
            ") IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM playback_line l
                WHERE l.episode_id=c.episode_id AND l.provider=c.source_id AND NOT l.enabled
            ) "
        )
    };
}

// 合并 indexed_episode 的发布条件和版本检查，避免逐集查两次候选。
// 已限定为已发布的日本动画，能否播放只需检查同集的有效线路。
macro_rules! waiting {
    () => {
        concat!(
            " FROM episode e JOIN series s ON s.id=e.series_id
              WHERE s.published AND e.published AND s.country_code='JP' AND s.anilist_id IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM playable_line l WHERE l.episode_id=e.id)
              AND EXISTS (SELECT 1 FROM source_candidate c JOIN anime_source a ON a.id=c.source_id
                          WHERE c.episode_id=e.id AND a.slug=s.slug AND ",
            eligible!(),
            ") "
        )
    };
}

#[derive(Serialize, FromRow, ToSchema)]
pub(crate) struct IndexedCount {
    slug: String,
    pending: i64,
}

#[utoipa::path(get, path = "/api/v1/indexed",
    responses((status = 200, body = [IndexedCount]), (status = 503)))]
pub(crate) async fn indexed(
    State(pool): State<PgPool>,
) -> Result<Json<Vec<IndexedCount>>, StatusCode> {
    sqlx::query_as(concat!(
        "SELECT s.slug, count(*) AS pending",
        waiting!(),
        " GROUP BY s.slug ORDER BY s.slug"
    ))
    .fetch_all(&pool)
    .await
    .map(Json)
    .map_err(unavailable)
}

#[utoipa::path(get, path = "/api/v1/series/{slug}/indexed",
    params(("slug" = String, Path)),
    responses((status = 200, body = [String]), (status = 503)))]
pub(crate) async fn pending(
    State(pool): State<PgPool>,
    Path(slug): Path<String>,
) -> Result<Json<Vec<String>>, StatusCode> {
    sqlx::query_scalar(concat!(
        "SELECT e.episode_key",
        waiting!(),
        " AND s.slug=$1 ORDER BY e.sort_order"
    ))
    .bind(slug)
    .fetch_all(&pool)
    .await
    .map(Json)
    .map_err(unavailable)
}

#[utoipa::path(post, path = "/api/v1/series/{slug}/episodes/{key}/resolve",
    params(("slug" = String, Path), ("key" = String, Path)),
    responses((status = 202, description = "等待采集器验播"),
              (status = 204, description = "已有可用线路"),
              (status = 404), (status = 429), (status = 503)))]
pub(crate) async fn resolve(
    State(pool): State<PgPool>,
    Path((slug, key)): Path<(String, String)>,
) -> Result<StatusCode, StatusCode> {
    // 只有点击已收录分集才能触发排队。不接受 URL、规则、来源 ID 或客户端指定的优先级。
    if key.starts_with('0') || key.is_empty() || !key.bytes().all(|b| b.is_ascii_digit()) {
        return Err(StatusCode::NOT_FOUND);
    }
    let mut tx = pool.begin().await.map_err(unavailable)?;
    // 串行化入队和容量检查。锁在提交时释放，不跨越外部网络请求或解码。
    sqlx::query("SELECT pg_advisory_xact_lock(1095649613, 1)")
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    let (ready, accepted) = sqlx::query_as::<_, (bool, bool)>(concat!(
        "WITH target AS (
             SELECT e.id, EXISTS (SELECT 1 FROM playable_episode p WHERE p.id=e.id) AS ready
             FROM episode e JOIN series s ON s.id=e.series_id
             WHERE s.slug=$1 AND e.episode_key=$2
         ), eligible AS (
             SELECT c.id, c.requested_at, c.lease_until
             FROM target t JOIN indexed_episode e ON e.id=t.id
             JOIN source_candidate c ON c.episode_id=t.id
             JOIN anime_source a ON a.id=c.source_id AND a.slug=$1
             WHERE NOT t.ready AND ",
        eligible!(),
        "), queued AS (
             UPDATE source_candidate c SET requested_at=now()
             FROM eligible e
             WHERE c.id=e.id AND c.requested_at IS NULL AND c.active AND c.retry_at<=now()
               AND (c.lease_until IS NULL OR c.lease_until<=now())
               AND (SELECT count(DISTINCT episode_id) FROM source_candidate
                    WHERE active AND requested_at IS NOT NULL)<32
             RETURNING c.id
         )
         SELECT t.ready, EXISTS (SELECT 1 FROM queued)
            OR EXISTS (SELECT 1 FROM eligible WHERE requested_at IS NOT NULL OR lease_until>now())
         FROM target t WHERE t.ready OR EXISTS (SELECT 1 FROM eligible)"
    ))
    .bind(slug)
    .bind(key)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::NOT_FOUND)?;
    tx.commit().await.map_err(unavailable)?;
    Ok(if ready {
        StatusCode::NO_CONTENT
    } else if accepted {
        StatusCode::ACCEPTED
    } else {
        StatusCode::TOO_MANY_REQUESTS
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[sqlx::test]
    async fn waiting_requires_a_published_japanese_episode(pool: PgPool) -> sqlx::Result<()> {
        sqlx::raw_sql(include_str!("../fixtures/demo.sql"))
            .execute(&pool)
            .await?;
        sqlx::raw_sql(
            "UPDATE playback_line SET available=false;
             INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes)
                VALUES ('catalog-a','maccms','A','sea-train',true,60),
                       ('catalog-b','maccms','B','sea-train',true,60);
             INSERT INTO source_candidate(source_id,episode_id,revision,descriptor)
                SELECT a.id,e.id,'v1','{}'::jsonb FROM episode e CROSS JOIN anime_source a;",
        )
        .execute(&pool)
        .await?;
        let db = || State(pool.clone());
        let slug = || Path("sea-train".to_owned());
        for change in [
            "UPDATE series SET country_code='JP', anilist_id=NULL",
            "UPDATE series SET country_code=NULL, anilist_id=123",
            "UPDATE series SET country_code='JP', published=false",
            "UPDATE series SET published=true; UPDATE episode SET published=false",
        ] {
            sqlx::raw_sql(change).execute(&pool).await?;
            assert!(indexed(db()).await.unwrap().0.is_empty());
            assert!(pending(db(), slug()).await.unwrap().0.is_empty());
        }
        sqlx::query("UPDATE episode SET published=true WHERE episode_key='2'")
            .execute(&pool)
            .await?;
        let counts = indexed(db()).await.unwrap().0;
        assert_eq!(counts.len(), 1);
        assert_eq!(counts[0].pending, 1);
        assert_eq!(pending(db(), slug()).await.unwrap().0, ["2"]);
        Ok(())
    }

    #[sqlx::test]
    async fn reordered_series_only_queue_the_reviewed_source(pool: PgPool) -> sqlx::Result<()> {
        sqlx::raw_sql(include_str!("../fixtures/demo.sql"))
            .execute(&pool)
            .await?;
        sqlx::raw_sql(
            "UPDATE series SET country_code='JP', anilist_id=3545, slug='bgm-2166';
             UPDATE playback_line SET expires_at=now() WHERE episode_id IN
                (SELECT id FROM episode WHERE episode_key='2');
             INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes)
                VALUES ('old','kazumi','重排版','bgm-2166',true,60),
                       ('new','maccms','放送版','bgm-2166',true,60);
             INSERT INTO source_candidate(source_id,episode_id,revision,descriptor)
                SELECT a.id, e.id,repeat('b',64),'{}'::jsonb FROM episode e CROSS JOIN anime_source a;",
        )
        .execute(&pool)
        .await?;
        let db = || State(pool.clone());
        let slug = || Path("bgm-2166".to_owned());
        let key = |ep: &str| Path(("bgm-2166".to_owned(), ep.to_owned()));
        assert!(indexed(db()).await.unwrap().0.is_empty());
        assert!(pending(db(), slug()).await.unwrap().0.is_empty());
        assert_eq!(resolve(db(), key("1")).await, Ok(StatusCode::NO_CONTENT));
        assert_eq!(resolve(db(), key("2")).await, Err(StatusCode::NOT_FOUND));
        sqlx::query(
            "UPDATE source_candidate SET descriptor=jsonb_build_object(
                'chapter', jsonb_build_object('subject',2166,'ep',2,'chapter',118),
                'edition', jsonb_build_object('chapter',118,'signature',repeat('c',64)),
                'source_numbers', jsonb_build_object('hls',1)) WHERE source_id='new'",
        )
        .execute(&pool)
        .await?;
        assert_eq!(indexed(db()).await.unwrap().0[0].pending, 1);
        assert_eq!(pending(db(), slug()).await.unwrap().0, ["2"]);
        assert_eq!(resolve(db(), key("2")).await, Ok(StatusCode::ACCEPTED));
        let queued: Vec<String> = sqlx::query_scalar(
            "SELECT source_id FROM source_candidate WHERE requested_at IS NOT NULL",
        )
        .fetch_all(&pool)
        .await?;
        assert_eq!(queued, ["new"]);
        Ok(())
    }

    #[sqlx::test]
    async fn demand_is_coalesced_and_respects_publication(pool: PgPool) -> sqlx::Result<()> {
        sqlx::raw_sql(include_str!("../fixtures/demo.sql"))
            .execute(&pool)
            .await?;
        sqlx::raw_sql(
            "UPDATE series SET country_code='JP', anilist_id=123;
             UPDATE playback_line SET expires_at=now() WHERE episode_id IN
                (SELECT id FROM episode WHERE episode_key='2');
             INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes)
                VALUES ('test-source','kazumi','测试','sea-train',true,60),
                       ('hidden-line','kazumi','线路已禁用','sea-train',true,60);
             UPDATE playback_line SET enabled=false,provider='hidden-line' WHERE priority=2;
             INSERT INTO source_candidate(source_id,episode_id,revision,descriptor)
                SELECT a.id, e.id,repeat('a',64),'{}'::jsonb FROM episode e CROSS JOIN anime_source a;",
        )
        .execute(&pool)
        .await?;
        let db = || State(pool.clone());
        let slug = || Path("sea-train".to_owned());
        let key = |ep: &str| Path(("sea-train".to_owned(), ep.to_owned()));
        assert_eq!(indexed(db()).await.unwrap().0[0].pending, 1);
        assert_eq!(pending(db(), slug()).await.unwrap().0, ["2"]);
        assert_eq!(resolve(db(), key("1")).await, Ok(StatusCode::NO_CONTENT));
        assert_eq!(resolve(db(), key("3")).await, Err(StatusCode::NOT_FOUND));
        for _ in 0..2 {
            assert_eq!(resolve(db(), key("2")).await, Ok(StatusCode::ACCEPTED));
        }
        let count: i64 = sqlx::query_scalar(
            "SELECT count(*) FROM source_candidate WHERE requested_at IS NOT NULL",
        )
        .fetch_one(&pool)
        .await?;
        assert_eq!(count, 1);
        assert!(crate::playback(db(), key("2")).await.is_err());
        sqlx::query(
            "UPDATE source_candidate SET requested_at=NULL,retry_at=now()+interval '1 hour'",
        )
        .execute(&pool)
        .await?;
        assert_eq!(
            resolve(db(), key("2")).await,
            Ok(StatusCode::TOO_MANY_REQUESTS)
        );
        sqlx::query("UPDATE anime_source SET enabled=false WHERE id='test-source'")
            .execute(&pool)
            .await?;
        assert_eq!(resolve(db(), key("2")).await, Err(StatusCode::NOT_FOUND));
        assert!(pending(db(), slug()).await.unwrap().0.is_empty());
        sqlx::raw_sql("UPDATE anime_source SET enabled=true; UPDATE series SET published=false")
            .execute(&pool)
            .await?;
        assert_eq!(resolve(db(), key("1")).await, Err(StatusCode::NOT_FOUND));
        assert_eq!(resolve(db(), key("2")).await, Err(StatusCode::NOT_FOUND));
        assert!(indexed(db()).await.unwrap().0.is_empty());
        Ok(())
    }
}
