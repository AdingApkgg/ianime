use crate::unavailable;
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, Request, State},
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
async fn overview(State(pool): State<PgPool>) -> Result<Json<Value>, StatusCode> {
    sqlx::query_scalar::<_, Value>(include_str!("overview.sql"))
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
            sqlx::query("UPDATE anime_source SET next_run_at=now() WHERE id=$1 AND enabled")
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
