use crate::unavailable;
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, Query, Request, State},
    http::{StatusCode, header},
    middleware::{self, Next},
    response::Response,
    routing::{get, post},
};
use serde::Deserialize;
use serde_json::Value;
use sqlx::PgPool;
use subtle::ConstantTimeEq;

pub fn router(secret: String) -> Router<PgPool> {
    Router::new()
        .route("/overview", get(overview))
        .route("/control", post(control))
        .layer(DefaultBodyLimit::max(4096))
        .route_layer(middleware::from_fn_with_state(secret, authorize))
}

async fn authorize(
    State(secret): State<String>,
    request: Request,
    next: Next,
) -> Result<Response, StatusCode> {
    let token = request
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
        .unwrap_or("");
    if !bool::from(secret.as_bytes().ct_eq(token.as_bytes())) {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let mut response = next.run(request).await;
    response
        .headers_mut()
        .insert(header::CACHE_CONTROL, "no-store".parse().unwrap());
    Ok(response)
}

// 仅返回运营使用的字段，原始地址、请求参数与鉴权值不进入管理页面。
#[derive(Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
struct Filter {
    q: String,
    page: u32,
    ep: u32,
    sources: u32,
}

async fn overview(
    State(pool): State<PgPool>,
    Query(filter): Query<Filter>,
) -> Result<Json<Value>, StatusCode> {
    if filter.q.len() > 256 {
        return Err(StatusCode::BAD_REQUEST);
    }
    sqlx::query_scalar::<_, Value>(include_str!("overview.sql"))
        .bind(filter.q.trim())
        .bind(i64::from(filter.page.saturating_sub(1)))
        .bind(i64::from(filter.ep.saturating_sub(1)))
        .bind(i64::from(filter.sources.saturating_sub(1)))
        .fetch_one(&pool)
        .await
        .map(Json)
        .map_err(unavailable)
}

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
enum Action {
    Source { id: String, enabled: bool },
    Sync { id: String },
    Series { id: i32, enabled: bool },
    Episode { id: i32, enabled: bool },
    Line { id: i32, enabled: bool },
}

async fn control(
    State(pool): State<PgPool>,
    Json(action): Json<Action>,
) -> Result<StatusCode, StatusCode> {
    let result = match action {
        Action::Source { id, enabled } => {
            sqlx::query("UPDATE anime_source SET enabled=$2, next_run_at=now() WHERE id=$1")
                .bind(id)
                .bind(enabled)
                .execute(&pool)
                .await
        }
        Action::Sync { id } => {
            sqlx::query(
                "WITH item AS (
                     UPDATE provider_item p SET status='new', retry_at=now()
                     FROM source_binding b JOIN anime_source a ON a.id=b.source_id
                     WHERE b.source_id=$1 AND a.enabled AND p.provider=b.provider
                       AND p.external_id=b.external_id RETURNING p.provider
                 )
                 UPDATE provider_cursor c SET next_head_at=now()
                 FROM item i WHERE c.provider=i.provider",
            )
            .bind(id)
            .execute(&pool)
            .await
        }
        Action::Series { id, enabled } => {
            sqlx::query("UPDATE series SET published=$2 WHERE id=$1")
                .bind(id)
                .bind(enabled)
                .execute(&pool)
                .await
        }
        Action::Episode { id, enabled } => {
            sqlx::query("UPDATE episode SET published=$2 WHERE id=$1")
                .bind(id)
                .bind(enabled)
                .execute(&pool)
                .await
        }
        Action::Line { id, enabled } => {
            sqlx::query("UPDATE playback_line SET enabled=$2 WHERE id=$1")
                .bind(id)
                .bind(enabled)
                .execute(&pool)
                .await
        }
    }
    .map_err(unavailable)?;
    if result.rows_affected() == 0 {
        return Err(StatusCode::NOT_FOUND);
    }
    Ok(StatusCode::NO_CONTENT)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[sqlx::test]
    async fn overview_is_paged_and_sync_targets_the_binding(pool: PgPool) -> sqlx::Result<()> {
        sqlx::raw_sql(include_str!("../fixtures/demo.sql"))
            .execute(&pool)
            .await?;
        sqlx::raw_sql(
            "INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes)
             SELECT 'src-'||n,'maccms','测试','sea-train',true,60 FROM generate_series(1,25) n;
             INSERT INTO provider_cursor(provider,next_head_at)
             VALUES ('p',now()+interval '1 day');
             INSERT INTO provider_item(provider,external_id,title,revision,payload,status,retry_at)
             SELECT 'p',n::text,'海风列车','v1','{}','bound',now()+interval '1 day'
             FROM generate_series(1,2) n;
             INSERT INTO source_binding(source_id,provider,external_id,anilist_id)
             VALUES ('src-1','p','1',123);",
        )
        .execute(&pool)
        .await?;
        let db = || State(pool.clone());
        let sync = |id: &str| Json(Action::Sync { id: id.to_owned() });
        let data = overview(db(), Query(Filter::default())).await.unwrap().0;
        assert_eq!(data["sources"].as_array().unwrap().len(), 24);
        assert_eq!(data["source_count"], 25);
        let query = Filter {
            q: "列车".into(),
            sources: 2,
            ..Default::default()
        };
        let page = overview(db(), Query(query)).await.unwrap().0;
        assert_eq!(page["sources"].as_array().unwrap().len(), 1);
        assert_eq!(page["catalog"][0]["episode_count"], 2);
        assert_eq!(
            control(db(), sync("src-2")).await,
            Err(StatusCode::NOT_FOUND)
        );
        assert_eq!(
            control(db(), sync("src-1")).await,
            Ok(StatusCode::NO_CONTENT)
        );
        let ready: Vec<String> = sqlx::query_scalar(
            "SELECT external_id FROM provider_item JOIN provider_cursor USING(provider)
             WHERE status='new' AND retry_at<=now() AND next_head_at<=now()",
        )
        .fetch_all(&pool)
        .await?;
        assert_eq!(ready, ["1"]);
        sqlx::query("UPDATE anime_source SET enabled=false")
            .execute(&pool)
            .await?;
        assert_eq!(
            control(db(), sync("src-1")).await,
            Err(StatusCode::NOT_FOUND)
        );
        Ok(())
    }
}
