//! 按需提供 Bangumi 的正篇编号。片源、发布和解析资格仍由原有接口判断。
use crate::unavailable;
use axum::{
    Json,
    extract::{Path, State},
    http::StatusCode,
};
use serde::Serialize;
use sqlx::{FromRow, PgPool};
use std::sync::LazyLock;
use utoipa::ToSchema;

// 和采集器共用一份放送日核对表。只把当前作品的记录交给查询。
static BROADCAST_DATES: LazyLock<serde_json::Result<serde_json::Value>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../tools/import/broadcast_dates.json"))
});

#[derive(Serialize, FromRow, ToSchema)]
pub(crate) struct Chapter {
    chapter_id: i32,
    episode_key: String,
    number: i32,
    title: String,
    air_date: Option<String>,
}

#[utoipa::path(get, path = "/api/v1/series/{slug}/chapters",
    params(("slug" = String, Path)),
    responses((status = 200, body = [Chapter]), (status = 503)))]
pub(crate) async fn list(
    State(pool): State<PgPool>,
    Path(slug): Path<String>,
) -> Result<Json<Vec<Chapter>>, StatusCode> {
    let mut tx = pool.begin().await.map_err(unavailable)?;
    sqlx::query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    // 章节表由采集器独立初始化。没有运行过采集的安装也能使用正常的选集和播放接口。
    let installed = sqlx::query_scalar::<_, bool>(
        "SELECT to_regclass('bangumi_chapter') IS NOT NULL
            AND to_regclass('bangumi_schedule') IS NOT NULL",
    )
    .fetch_one(&mut *tx)
    .await
    .map_err(unavailable)?;
    let rows = if installed {
        let dates = BROADCAST_DATES
            .as_ref()
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        sqlx::query_as::<_, Chapter>(include_str!("chapters.sql"))
            .bind(&slug)
            .bind(dates.get(slug.as_str()))
            .fetch_all(&mut *tx)
            .await
            .map_err(unavailable)?
    } else {
        Vec::new()
    };
    tx.commit().await.map_err(unavailable)?;
    Ok(Json(rows))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[sqlx::test]
    async fn calendar_is_scoped_and_does_not_replace_corrected_upstream_dates(
        pool: PgPool,
    ) -> sqlx::Result<()> {
        sqlx::raw_sql(
            r#"CREATE TABLE bangumi_schedule(subject_id int PRIMARY KEY, anilist_id int);
               CREATE TABLE bangumi_chapter(id int PRIMARY KEY, subject_id int, kind int,
                 number numeric, ep int, name text, name_cn text, air_date date, episode_id int, state text);
               INSERT INTO series(slug,title,year,synopsis,artwork,published,country_code,anilist_id)
               VALUES ('bgm-2782','测试',2007,'','',true,'JP',1735);
               INSERT INTO directory_title(slug,position,subject_id,catalog,media)
               VALUES ('bgm-2782',1,2782,'{}','{"countryOfOrigin":"JP","isAdult":false,"id":1735}');
               INSERT INTO bangumi_schedule VALUES (2782,1735);
               INSERT INTO bangumi_chapter VALUES
                 (24607,2782,0,362,142,'','','2009-01-07',NULL,'ready'),
                 (593521,2782,0,664,444,'','','2015-01-14',NULL,'ready');"#,
        )
        .execute(&pool)
        .await?;
        let read = || list(State(pool.clone()), Path("bgm-2782".to_owned()));
        let items = read().await.unwrap().0;
        assert_eq!(items.len(), 2);
        assert_eq!(items[0].air_date.as_deref(), Some("2010-01-07"));
        assert_eq!(items[1].air_date.as_deref(), Some("2016-01-14"));
        let future = sqlx::query_as::<_, Chapter>(include_str!("chapters.sql"))
            .bind("bgm-2782")
            .bind(serde_json::json!({"24607": [142, 362, "2009-01-07", "2999-01-01"]}))
            .fetch_all(&pool)
            .await?;
        assert_eq!(future.len(), 1);
        assert_eq!(future[0].chapter_id, 593521);
        assert_eq!(future[0].air_date.as_deref(), Some("2015-01-14"));
        sqlx::raw_sql(
            "UPDATE bangumi_chapter SET number=361 WHERE ep=142;
             UPDATE bangumi_chapter SET air_date='2016-01-15' WHERE ep=444;",
        )
        .execute(&pool)
        .await?;
        let updated = read().await.unwrap().0;
        assert_eq!(updated[0].air_date.as_deref(), Some("2009-01-07"));
        assert_eq!(updated[1].air_date.as_deref(), Some("2016-01-15"));
        Ok(())
    }

    #[sqlx::test]
    async fn guide_separates_missing_hidden_and_ambiguous_chapters(
        pool: PgPool,
    ) -> sqlx::Result<()> {
        let read = || list(State(pool.clone()), Path("bgm-99".to_owned()));
        assert!(read().await.unwrap().0.is_empty());
        sqlx::raw_sql(
            r#"CREATE TABLE bangumi_schedule(subject_id int PRIMARY KEY, anilist_id int);
               CREATE TABLE bangumi_chapter(id int PRIMARY KEY, subject_id int, kind int,
                 number numeric, ep int, name text, name_cn text, air_date date, episode_id int, state text);
               INSERT INTO series(slug,title,year,synopsis,artwork,published,country_code,anilist_id)
               VALUES ('bgm-99','测试',2024,'','',true,'JP',123);
               INSERT INTO directory_title(slug,position,subject_id,catalog,media)
               VALUES ('bgm-99',1,99,'{}','{"countryOfOrigin":"JP","isAdult":false,"id":123}');
               INSERT INTO bangumi_schedule VALUES (99,123);
               INSERT INTO episode(series_id,episode_key,sort_order,label,title,synopsis,thumbnail,
                   duration_seconds,published)
               SELECT id,n::text,n,'','','','',1420,n<>3 FROM series,generate_series(1,4)n WHERE n<>2;
               INSERT INTO bangumi_chapter
               SELECT 100+n,99,0,28+n,n,'原題',CASE WHEN n=1 THEN '译名' ELSE '' END,
                      date '2024-01-01',e.id,CASE WHEN e.id IS NULL THEN 'ready' ELSE 'matched' END
               FROM generate_series(1,11)n LEFT JOIN episode e ON e.sort_order=n;
               UPDATE bangumi_chapter SET episode_id=(SELECT id FROM episode WHERE sort_order=1) WHERE ep=4;
               UPDATE bangumi_chapter SET number=32.5 WHERE ep=5;
               UPDATE bangumi_chapter SET air_date=current_date+7 WHERE ep=6;
               UPDATE bangumi_chapter SET state='reference' WHERE ep=7;
               UPDATE bangumi_chapter SET state='conflict' WHERE ep=8;
               UPDATE bangumi_chapter SET state='withdrawn' WHERE ep=9;
               INSERT INTO bangumi_chapter VALUES
                 (200,99,1,29,1,'','','2024-02-01',NULL,'reference'),
                 (201,99,0,30,2,'','','2024-02-01',NULL,'withdrawn'),
                 (202,99,0,41,10,'','','2024-02-01',NULL,'conflict'),
                 (203,99,0,39,12,'','','2024-02-01',NULL,'ready');"#,
        )
        .execute(&pool)
        .await?;
        let items = read().await.unwrap().0;
        assert_eq!(items.len(), 2);
        assert_eq!(items[0].chapter_id, 101);
        assert_eq!(items[0].episode_key, "1");
        assert_eq!(items[0].number, 29);
        assert_eq!(items[0].title, "译名");
        assert_eq!(items[1].episode_key, "2");
        assert_eq!(items[1].title, "原題");
        assert_eq!(items[1].air_date.as_deref(), Some("2024-01-01"));
        for change in [
            "UPDATE series SET published=false",
            "UPDATE series SET published=true,country_code=NULL",
            "UPDATE series SET country_code='JP',anilist_id=456",
            "UPDATE series SET anilist_id=123; UPDATE directory_title SET media=media-'isAdult'",
        ] {
            sqlx::raw_sql(change).execute(&pool).await?;
            assert!(read().await.unwrap().0.is_empty());
        }
        Ok(())
    }
}
