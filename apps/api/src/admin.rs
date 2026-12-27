use crate::unavailable;
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, Query, Request, State},
    http::{StatusCode, header},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use serde::Deserialize;
use serde_json::Value;
use sqlx::PgPool;
use subtle::ConstantTimeEq;

pub fn router(secret: String) -> Router<PgPool> {
    Router::new()
        .route("/overview", get(overview))
        .route("/stats", get(stats))
        .route("/control", post(control))
        .layer(DefaultBodyLimit::max(4096))
        .route_layer(middleware::from_fn_with_state(secret, authorize))
}

async fn authorize(State(secret): State<String>, request: Request, next: Next) -> Response {
    let token = request
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
        .unwrap_or("");
    let mut response = if bool::from(secret.as_bytes().ct_eq(token.as_bytes())) {
        next.run(request).await
    } else {
        StatusCode::UNAUTHORIZED.into_response()
    };
    response
        .headers_mut()
        .insert(header::CACHE_CONTROL, "no-store".parse().unwrap());
    response
}

// 早期版本的异常消息可能带 URL、查询签名或请求参数。只展示已知类别。
fn error_label(error: &str) -> &'static str {
    match error {
        "SSLError" | "SSLCertVerificationError" => "TLS 证书或连接异常",
        "TimeoutError" | "ConnectTimeout" | "ReadTimeout" => "连接超时",
        "ConnectionError" | "ProxyError" => "无法连接上游",
        "视频时长不符" | "同集版本时长不符，需人工确认" => "时长不符",
        "跨站播放或视频解码失败" | "分集解码记录无效" => "媒体解码失败",
        "视频解码或跳转超时" => "解码或跳转超时",
        "媒体域名暂停验播" => "媒体域名冷却中",
        "WebView 播放页加载失败" => "播放页加载失败",
        "未发现公开媒体" | "未识别到正片入口" => "未找到正片",
        "与已有来源重复，未找到可用的独立线路"
        | "媒体地址已用于另一集或另一线路"
        | "同集媒体地址重复" => "重复媒体",
        "临时线路已过期或即将过期" | "临时线路缺少有效的到期时间" => {
            "临时线路有效期异常"
        }
        _ if error.contains("HTTP 401") => "HTTP 401",
        _ if error.contains("HTTP 403") => "HTTP 403",
        _ if error.contains("HTTP 429") => "HTTP 429",
        _ if error.contains("HTTP 503") => "HTTP 503",
        _ => "其他错误",
    }
}

fn report(mut data: Value) -> Json<Value> {
    for field in ["providers", "failures", "sources", "jobs"] {
        if let Some(rows) = data.get_mut(field).and_then(Value::as_array_mut) {
            for row in rows {
                if let Some(Value::String(error)) = row.get_mut("last_error") {
                    *error = error_label(error).to_owned();
                }
            }
        }
    }
    Json(data)
}

async fn stats(State(pool): State<PgPool>) -> Result<Json<Value>, StatusCode> {
    let mut tx = pool.begin().await.map_err(unavailable)?;
    sqlx::query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    // 采集器按需创建窗口表。旧安装仅有目录分页游标，两种情况都能查看统计。
    let has_windows: bool =
        sqlx::query_scalar("SELECT to_regclass('provider_head_window') IS NOT NULL")
            .fetch_one(&mut *tx)
            .await
            .map_err(unavailable)?;
    let windows = if has_windows {
        sqlx::query_scalar::<_, Value>(
            "SELECT coalesce(jsonb_object_agg(provider,jsonb_build_object(
               'last_success_at',last_success_at, 'started_at',started_at, 'hours',hours,
               'next_page',next_page)), '{}') FROM provider_head_window",
        )
        .fetch_one(&mut *tx)
        .await
        .map_err(unavailable)?
    } else {
        serde_json::json!({})
    };
    // 统计扫描全部候选。关联分集、来源和作品时基数容易被低估，避免对每集重复扫描。
    sqlx::query("SET LOCAL enable_nestloop = off")
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    let data = sqlx::query_scalar::<_, Value>(include_str!("admin_stats.sql"))
        .bind(windows)
        .fetch_one(&mut *tx)
        .await
        .map_err(unavailable)?;
    tx.commit().await.map_err(unavailable)?;
    Ok(report(data))
}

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
        .map(report)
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
    async fn stats_count_public_episodes_once_and_keep_private_fields_out(
        pool: PgPool,
    ) -> sqlx::Result<()> {
        let db = || State(pool.clone());
        let empty = stats(db()).await.unwrap().0;
        assert_eq!(empty["coverage"]["episodes"], 0);
        assert_eq!(empty["providers"], serde_json::json!([]));
        sqlx::raw_sql(
            r#"INSERT INTO series(slug,title,year,synopsis,artwork,published,country_code,anilist_id)
               VALUES ('show','测试',2024,'','',true,'JP',123);
               INSERT INTO episode(series_id,episode_key,sort_order,label,title,synopsis,thumbnail,duration_seconds,published)
               SELECT id,n::text,n,'第'||n||'集','','','',1200,n<>7 FROM series,generate_series(1,8) n;
               INSERT INTO provider_cursor(provider,last_error,next_page)
               VALUES ('a','来源 HTTP 403 https://private.invalid',8),('b',NULL,1),('a-film',NULL,1),('off',NULL,1);
               INSERT INTO anime_source(id,name,slug,kind,enabled,interval_minutes,last_error,playback_probe)
               SELECT provider,provider,'show','maccms',provider<>'off',60,'https://private.invalid',
                      '[{"episode":1,"frames":7,"height":1080,"url":"private.invalid"}]'::jsonb FROM provider_cursor;
               INSERT INTO provider_item(provider,external_id,title,revision,payload,status)
               SELECT provider,'private.invalid','测试','1','{"url":"private.invalid"}','bound' FROM provider_cursor;
               INSERT INTO source_binding(source_id,provider,external_id,anilist_id)
               SELECT provider,provider,external_id,123 FROM provider_item;
               INSERT INTO provider_item(provider,external_id,title,revision,payload,status)
               VALUES ('a','2','未匹配','2','{}','unmatched'),('a','3','冲突','3','{}','conflict');
               INSERT INTO source_candidate(source_id,episode_id,revision,descriptor,active)
               SELECT a.id,e.id,'1','{"url":"private.invalid"}',NOT(a.id='b' AND e.sort_order=5)
               FROM anime_source a CROSS JOIN episode e
               WHERE (a.id IN ('a','b') AND e.sort_order<=7) OR (a.id='a-film' AND e.sort_order=3)
                     OR (a.id='off' AND e.sort_order=8);
               UPDATE source_candidate c SET
                    resolved_at=CASE WHEN e.sort_order IN (1,2,3,5) THEN now() END,
                    last_error=CASE WHEN e.sort_order=4 AND c.source_id='a' THEN 'https://private.invalid' END,
                    attempts=CASE WHEN e.sort_order=4 AND c.source_id='a' THEN 1 ELSE 0 END,
                    requested_at=CASE WHEN e.sort_order=6 THEN now() END,
                    lease_until=CASE WHEN e.sort_order=6 AND c.source_id='a' THEN now()+interval '1 minute' END
               FROM episode e WHERE e.id=c.episode_id;
               INSERT INTO playback_line(episode_id,name,priority,manifest,provider,quality,enabled,expires_at)
               SELECT e.id,name,1,'https://'||host||'.invalid/show/'||n||'?private.invalid='||name,
                      src,'1080p',enabled,CASE WHEN n=5 THEN now() END
               FROM (VALUES (1,'one','east','a',true),(1,'duplicate','east','a',true),
                            (1,'two','west','b',true),(2,'one','east','a',true),
                            (2,'same-host','east','b',true),(3,'one','east','a',true),
                            (3,'same-site','west','a-film',true),(3,'hidden','south','b',false),
                            (5,'expired','east','a',true),(7,'hidden-episode','west','b',true)
               ) v(n,name,host,src,enabled) JOIN episode e ON e.sort_order=v.n;"#,
        )
        .execute(&pool)
        .await?;
        let data = stats(db()).await.unwrap().0;
        let overview = overview(db(), Query(Filter::default())).await.unwrap().0;
        for response in [&data, &overview] {
            assert!(!response.to_string().contains("private.invalid"));
        }
        assert_eq!(
            data["coverage"],
            serde_json::json!({
                "episodes":6,"shows":1,"indexed":6,"multi_candidate":4,
                "playable":3,"playable_shows":1,"dual":1,"dual_hls":0,
                "dual_embed_required":0,"untested":1,
                "failed":1,"stale":1,"requested":1,"working":1
            })
        );
        let provider = &data["providers"][0];
        assert_eq!(provider["provider"], "a");
        assert!(provider["head_window"].is_null());
        assert_eq!(provider["last_error"], "HTTP 403");
        assert_eq!(provider["next_page"], 8);
        assert_eq!(provider["records"], 3);
        assert_eq!(provider["bindings"], 1);
        assert_eq!(provider["conflicts"], 1);
        assert_eq!(provider["candidates"], 6);
        assert_eq!(provider["passed"], 4);
        assert_eq!(provider["failed"], 1);
        assert_eq!(provider["untested"], 1);
        assert_eq!(provider["playable"], 3);
        assert_eq!(provider["dual"], 1);
        assert_eq!(data["recent"].as_array().unwrap().len(), 7);
        let probe = &data["recent"][6];
        assert_eq!(probe["height"], 1080);
        assert_eq!(probe["frames"], 7);
        assert_eq!(data["failures"][0]["last_error"], "其他错误");
        sqlx::raw_sql(
            "CREATE TABLE provider_head_window (
               provider text PRIMARY KEY, last_success_at timestamptz, started_at timestamptz,
               hours integer, next_page integer, boundary text
             );
             INSERT INTO provider_head_window VALUES
               ('a',now(),NULL,5,1,'private.invalid'),('b',now(),now(),9,3,'private.invalid');",
        )
        .execute(&pool)
        .await?;
        let with_windows = stats(db()).await.unwrap().0;
        assert!(!with_windows.to_string().contains("private.invalid"));
        let last = &with_windows["providers"][0]["head_window"];
        assert!(last["started_at"].is_null());
        assert_eq!(last["hours"], 5);
        let running = &with_windows["providers"][1]["head_window"];
        assert!(running["started_at"].is_string());
        assert_eq!(running["hours"], 9);
        assert_eq!(running["next_page"], 3);
        // 第 1 集有两条独立 HLS 和一个站外入口。第 2 集的两条 HLS 同主机，
        // 第 3 集只有同站镜像，均不能计入。过期线路和隐藏分集同样排除。
        sqlx::query(
            "UPDATE playback_line SET quality=CASE WHEN name='duplicate' THEN 'EMBED' ELSE 'HLS' END",
        )
        .execute(&pool)
        .await?;
        let mixed = stats(db()).await.unwrap().0;
        assert_eq!(mixed["coverage"]["dual"], 1);
        assert_eq!(mixed["coverage"]["dual_hls"], 1);
        assert_eq!(mixed["coverage"]["dual_embed_required"], 0);
        sqlx::query(
            "UPDATE playback_line SET enabled=false WHERE name='one'
             AND episode_id IN (SELECT id FROM episode WHERE sort_order=1)",
        )
        .execute(&pool)
        .await?;
        let embedded = stats(db()).await.unwrap().0;
        assert_eq!(embedded["coverage"]["dual"], 1);
        assert_eq!(embedded["coverage"]["dual_hls"], 0);
        assert_eq!(embedded["coverage"]["dual_embed_required"], 1);
        assert_eq!(embedded["providers"][0]["dual"], 1);
        sqlx::query("UPDATE series SET published=false")
            .execute(&pool)
            .await?;
        let hidden = stats(db()).await.unwrap().0;
        assert_eq!(hidden["coverage"]["episodes"], 0);
        assert_eq!(hidden["providers"][0]["candidates"], 0);
        assert_eq!(hidden["recent"], serde_json::json!([]));
        Ok(())
    }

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
