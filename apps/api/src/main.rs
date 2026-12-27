mod admin;
mod chapters;
mod demand;

use axum::{
    Json, Router,
    extract::{Path, State},
    http::StatusCode,
    routing::{get, post},
};
use demand::IndexedCount;
use serde::Serialize;
use sqlx::{FromRow, PgPool, postgres::PgPoolOptions};
use std::{env, error::Error};
use tower_http::services::ServeDir;
use utoipa::{OpenApi, ToSchema};

#[derive(Serialize, FromRow, ToSchema)]
struct Series {
    slug: String,
    title: String,
    synopsis: String,
    year: i32,
    tags: Vec<String>,
    artwork: String,
    episode_count: i64,
    latest_episode: i32,
    season_name: Option<String>,
    total_episodes: Option<i32>,
    next_air_at: Option<i64>,
    credit: Option<String>,
    homepage: Option<String>,
    license_url: Option<String>,
}

#[derive(Serialize, FromRow, ToSchema)]
struct Episode {
    episode_key: String,
    label: String,
    title: String,
    synopsis: String,
    thumbnail: String,
    duration_seconds: i32,
}

#[derive(Serialize, ToSchema)]
struct Detail {
    series: Series,
    episodes: Vec<Episode>,
}

#[derive(Serialize, FromRow, ToSchema)]
struct PlaybackLine {
    id: i32,
    asset_key: Option<String>,
    byte_length: Option<i64>,
    name: String,
    quality: String,
    manifest: String,
    origin: Option<String>,
    license_url: Option<String>,
}

#[derive(OpenApi)]
#[openapi(
    paths(
        catalog,
        detail,
        playback,
        chapters::list,
        demand::indexed,
        demand::pending,
        demand::resolve
    ),
    components(schemas(Series, Episode, Detail, PlaybackLine, IndexedCount, chapters::Chapter))
)]
struct Spec;

fn unavailable(error: sqlx::Error) -> StatusCode {
    eprintln!("database error: {error}");
    StatusCode::SERVICE_UNAVAILABLE
}

async fn health(State(pool): State<PgPool>) -> Result<(), StatusCode> {
    sqlx::query("SELECT 1")
        .execute(&pool)
        .await
        .map_err(unavailable)?;
    Ok(())
}

#[utoipa::path(get, path = "/api/v1/series", responses((status = 200, body = [Series]), (status = 503)))]
async fn catalog(State(pool): State<PgPool>) -> Result<Json<Vec<Series>>, StatusCode> {
    // 先按作品汇总可播分集，避免每一集都带上完整简介和季度信息参与分组。
    sqlx::query_as::<_, Series>(
        "SELECT s.*, c.episode_count, c.latest_episode,
                w.season_name, w.total_episodes, w.next_air_at
         FROM (
             SELECT series_id, count(*) AS episode_count, max(sort_order) AS latest_episode,
                    max(id) AS last_id
             FROM playable_episode GROUP BY series_id
         ) c JOIN series s ON s.id=c.series_id
         LEFT JOIN season_watch w ON w.anilist_id=s.anilist_id
         ORDER BY c.last_id DESC",
    )
    .fetch_all(&pool)
    .await
    .map(Json)
    .map_err(unavailable)
}

#[utoipa::path(get, path = "/api/v1/series/{slug}",
    params(("slug" = String, Path)),
    responses((status = 200, body = Detail), (status = 404), (status = 503)))]
async fn detail(
    State(pool): State<PgPool>,
    Path(slug): Path<String>,
) -> Result<Json<Detail>, StatusCode> {
    let mut tx = pool.begin().await.map_err(unavailable)?;
    sqlx::query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    let series = sqlx::query_as::<_, Series>(
        "SELECT s.*, count(e.id) AS episode_count, max(e.sort_order) AS latest_episode,
                w.season_name, w.total_episodes, w.next_air_at
         FROM series s JOIN playable_episode e ON e.series_id = s.id
         LEFT JOIN season_watch w ON w.anilist_id=s.anilist_id
         WHERE s.slug = $1 GROUP BY s.id, w.anilist_id",
    )
    .bind(&slug)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::NOT_FOUND)?;
    let episodes = sqlx::query_as::<_, Episode>(
        "SELECT e.* FROM playable_episode e JOIN series s ON e.series_id = s.id
         WHERE s.slug = $1 ORDER BY e.sort_order",
    )
    .bind(&slug)
    .fetch_all(&mut *tx)
    .await
    .map_err(unavailable)?;
    tx.commit().await.map_err(unavailable)?;
    Ok(Json(Detail { series, episodes }))
}

#[utoipa::path(get, path = "/api/v1/series/{slug}/episodes/{key}/lines",
    params(("slug" = String, Path), ("key" = String, Path)),
    responses((status = 200, body = [PlaybackLine]), (status = 404), (status = 503)))]
async fn playback(
    State(pool): State<PgPool>,
    Path((slug, key)): Path<(String, String)>,
) -> Result<Json<Vec<PlaybackLine>>, StatusCode> {
    let lines = sqlx::query_as::<_, PlaybackLine>(
        "SELECT l.id, l.asset_key, l.byte_length, l.name, l.quality, l.manifest, l.origin, l.license_url FROM playable_line l
         JOIN playable_episode e ON l.episode_id = e.id
         JOIN series s ON e.series_id = s.id
         WHERE s.slug = $1 AND e.episode_key = $2
         ORDER BY l.priority, l.id",
    )
    .bind(slug)
    .bind(key)
    .fetch_all(&pool)
    .await
    .map_err(unavailable)?;
    if lines.is_empty() {
        return Err(StatusCode::NOT_FOUND);
    }
    Ok(Json(lines))
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn Error>> {
    let action = env::args().nth(1);
    if action.as_deref() == Some("--openapi") {
        println!("{}", Spec::openapi().to_pretty_json()?);
        return Ok(());
    }
    let demo = env::var("IANIME_TEST_DEMO").as_deref() == Ok("1");
    let pool = PgPoolOptions::new()
        .after_connect(move |conn, _| {
            Box::pin(async move {
                if demo {
                    sqlx::query("SET ianime.demo = 'on'").execute(conn).await?;
                }
                Ok(())
            })
        })
        .max_connections(8)
        .connect(&env::var("DATABASE_URL")?)
        .await?;
    sqlx::migrate!().run(&pool).await?;
    match action.as_deref() {
        Some("--seed-demo") => {
            sqlx::raw_sql(include_str!("../fixtures/demo.sql"))
                .execute(&pool)
                .await?;
            return Ok(());
        }
        Some(_) => return Err("expected --openapi, --seed-demo, or no argument".into()),
        None => (),
    }

    let mut app = Router::new()
        .route("/health", get(health))
        .route("/api/openapi.json", get(|| async { Json(Spec::openapi()) }))
        .route("/api/v1/series", get(catalog))
        .route("/api/v1/indexed", get(demand::indexed))
        .route("/api/v1/series/{slug}", get(detail))
        .route("/api/v1/series/{slug}/chapters", get(chapters::list))
        .route("/api/v1/series/{slug}/indexed", get(demand::pending))
        .route(
            "/api/v1/series/{slug}/episodes/{key}/resolve",
            post(demand::resolve),
        )
        .route("/api/v1/series/{slug}/episodes/{key}/lines", get(playback));
    if let Ok(secret) = env::var("IANIME_ADMIN_TOKEN") {
        if secret.len() < 32 || !secret.bytes().all(|c| c.is_ascii_graphic()) {
            return Err(
                "IANIME_ADMIN_TOKEN must contain at least 32 printable ASCII characters".into(),
            );
        }
        app = app.nest("/api/admin", admin::router(secret));
    }
    if let Ok(directory) = env::var("MEDIA_DIR") {
        app = app.nest_service("/media", ServeDir::new(directory));
    }
    let bind = env::var("API_BIND").unwrap_or_else(|_| "127.0.0.1:8080".into());
    let listener = tokio::net::TcpListener::bind(&bind).await?;
    println!("ianime API listening on {bind}");
    axum::serve(listener, app.with_state(pool))
        .with_graceful_shutdown(async {
            let _ = tokio::signal::ctrl_c().await;
        })
        .await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[sqlx::test]
    async fn catalog_separates_episode_count_latest_number_and_added_order(
        pool: PgPool,
    ) -> sqlx::Result<()> {
        sqlx::raw_sql(include_str!("../fixtures/demo.sql"))
            .execute(&pool)
            .await?;
        sqlx::raw_sql(
            "UPDATE series SET country_code='JP', anilist_id=1;
             UPDATE episode SET sort_order=9 WHERE episode_key='2';
             INSERT INTO series (slug,title,synopsis,year,artwork,published,country_code,anilist_id)
                VALUES ('new-show','test','',2026,'',true,'JP',2);
             INSERT INTO season_watch (anilist_id,native_title,season_year,season,season_name,
                                       aired,total_episodes,finished)
                VALUES (2,'test',2026,'FALL','2026年秋季',1,12,false);
             INSERT INTO episode (series_id,episode_key,sort_order,label,title,synopsis,
                                  thumbnail,duration_seconds,published)
                SELECT id,'1',1,'1','','','',600,true FROM series WHERE slug='new-show';
             INSERT INTO playback_line (episode_id,name,priority,manifest,quality)
                SELECT e.id,'test',0,'/media/test.m3u8','HLS'
                FROM episode e JOIN series s ON s.id=e.series_id WHERE s.slug='new-show';",
        )
        .execute(&pool)
        .await?;
        let Json(rows) = catalog(State(pool)).await.unwrap();
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[0].slug, "new-show");
        assert_eq!(rows[0].episode_count, 1);
        assert_eq!(rows[0].latest_episode, 1);
        assert_eq!(rows[0].total_episodes, Some(12));
        assert_eq!(rows[1].slug, "sea-train");
        assert_eq!(rows[1].episode_count, 2);
        assert_eq!(rows[1].latest_episode, 9);
        assert_eq!(rows[1].total_episodes, None);
        Ok(())
    }

    #[sqlx::test]
    async fn only_published_episodes_with_enabled_lines_are_visible(
        pool: PgPool,
    ) -> sqlx::Result<()> {
        let seed = include_str!("../fixtures/demo.sql");
        sqlx::raw_sql(seed).execute(&pool).await?;
        let state = || State(pool.clone());
        let key = || Path(("sea-train".into(), "1".into()));
        let slug = || Path("sea-train".into());
        assert!(catalog(state()).await.unwrap().0.is_empty());
        assert!(detail(state(), slug()).await.is_err());
        assert!(playback(state(), key()).await.is_err());
        sqlx::query("UPDATE series SET country_code='JP', anilist_id=1")
            .execute(&pool)
            .await?;
        sqlx::query("UPDATE playback_line SET enabled = false WHERE priority = 1")
            .execute(&pool)
            .await?;
        sqlx::raw_sql(seed).execute(&pool).await?;
        let Json(lines) = playback(state(), key()).await.unwrap();
        assert_eq!(lines.len(), 1);
        assert_eq!(lines[0].name, "线路 2");
        sqlx::query("UPDATE playback_line SET expires_at = now() WHERE enabled")
            .execute(&pool)
            .await?;
        assert!(playback(state(), key()).await.is_err());
        assert!(catalog(state()).await.unwrap().0.is_empty());
        sqlx::query("UPDATE playback_line SET expires_at = now() + interval '10 minutes'")
            .execute(&pool)
            .await?;
        assert_eq!(playback(state(), key()).await.unwrap().0.len(), 1);
        sqlx::query("UPDATE episode SET published = false WHERE episode_key = '1'")
            .execute(&pool)
            .await?;
        assert_eq!(
            playback(state(), key()).await.err(),
            Some(StatusCode::NOT_FOUND)
        );
        let Json(show) = detail(state(), slug()).await.unwrap();
        assert_eq!(show.series.episode_count, 1);
        assert_eq!(show.episodes[0].episode_key, "2");
        sqlx::query("UPDATE playback_line SET enabled = false")
            .execute(&pool)
            .await?;
        assert!(catalog(state()).await.unwrap().0.is_empty());
        assert_eq!(
            detail(state(), slug()).await.err(),
            Some(StatusCode::NOT_FOUND)
        );
        Ok(())
    }
}
