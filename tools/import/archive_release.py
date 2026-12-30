"""从验收库一次性追加新目录和线路。目录号只追加，分集按站内 slug 和集号重建外键。"""
import argparse
import json
import os
from pathlib import Path
import time

import psycopg

import archive_apply
import provider_feed
import source_index

# 仅传输本批的发布字段，不传供应商游标、任务租约、角色、用户和管理设置。
# 临时表沿用目标实例的字段类型。两个数据库的序列分配可以完全不同。
BATCH = {
    "bangumi_schedule": ("subject_id,anilist_id,origin,checked_at,next_at,last_error",
                         "JOIN directory_title d USING(subject_id)"),
    "bangumi_chapter": ("id,subject_id,kind,number,ep,name,name_cn,air_date,seconds,episode_id,state",
                        "JOIN directory_title d USING(subject_id)"),
    "anime_source": ("id,kind,name,slug,enabled,interval_minutes,rule_name,playback_probe",
                     "JOIN directory_title d USING(slug)"),
    "source_binding": ("source_id,provider,external_id,anilist_id,bound_at,last_indexed",
                       "JOIN anime_source a ON a.id=x.source_id JOIN directory_title d ON d.slug=a.slug"),
    "provider_item": ("provider,external_id,title,year,revision",
                      "JOIN source_binding b USING(provider,external_id) JOIN anime_source a ON a.id=b.source_id "
                      "JOIN directory_title d ON d.slug=a.slug"),
    "series": ("id,slug,title,synopsis,year,tags,artwork,published,source_id,credit,homepage,anilist_id,country_code",
               "JOIN directory_title d USING(slug)"),
    "episode": ("id,series_id,episode_key,sort_order,label,title,synopsis,thumbnail,duration_seconds,published",
                "JOIN series s ON s.id=x.series_id JOIN directory_title d ON d.slug=s.slug"),
    "source_candidate": ("source_id,episode_id,revision,descriptor,active,retry_at,resolved_at,attempts,last_error",
                         "JOIN anime_source a ON a.id=x.source_id JOIN directory_title d ON d.slug=a.slug"),
    "playback_line": ("episode_id,name,priority,manifest,quality,enabled,origin,provider,available,expires_at",
                      "JOIN anime_source a ON a.id=x.provider JOIN directory_title d ON d.slug=a.slug"),
    "import_job": ("source_id,episode_key,title,state,attempts,updated_at,revision,episode_id",
                   "JOIN anime_source a ON a.id=x.source_id JOIN directory_title d ON d.slug=a.slug"),
}


def one(db, query, params=()):
    return db.execute(query, params).fetchone()[0]


def require(valid, message):
    if not valid:
        raise ValueError(message)


def transfer(src, db, previous):
    total = {}
    for name, (columns, join) in BATCH.items():
        selected = ",".join("x."+col for col in columns.split(","))
        db.execute(f"CREATE TEMP TABLE new_{name} ON COMMIT DROP AS SELECT {columns} FROM {name} WITH NO DATA")
        sql = f"COPY (SELECT {selected} FROM {name} x {join} WHERE d.position>%s) TO STDOUT (FORMAT BINARY)"
        with src.cursor() as r, db.cursor() as w:
            with r.copy(sql, (previous,)) as source, w.copy(f"COPY new_{name} FROM STDIN (FORMAT BINARY)") as dest:
                buf = bytearray()
                for chunk in source:
                    buf.extend(chunk)
                    if len(buf) >= 524288:
                        dest.write(bytes(buf))
                        buf.clear()
                if buf:
                    dest.write(bytes(buf))
        if name in ("source_candidate", "import_job"):
            db.execute(f"CREATE UNIQUE INDEX ON new_{name}(source_id,episode_id)")
        elif name == "anime_source":
            db.execute("CREATE UNIQUE INDEX ON new_anime_source(id)")
        db.execute(f"ANALYZE new_{name}")
        total[name] = one(db, f"SELECT count(*) FROM new_{name}")
    return total


def validate_snapshot(src, rows, media, previous):
    extra, entries = archive_apply.check_batch(rows, media, previous)
    actual = src.execute("SELECT catalog,media FROM directory_title WHERE position>%s ORDER BY position",
                         (previous,)).fetchall()
    require(len(actual) == len(extra), "验收库和文件数量不同")
    for row, (catalog, item) in zip(extra, actual):
        require(row == catalog and media.get(str(row.get("anilist"))) == item,
                "验收库目录或身份与文件不同")
    require(sorted(entries) == src.execute("""SELECT chart,rank,slug FROM chart_entry
            WHERE snapshot_id=(SELECT max(id) FROM chart_snapshot) ORDER BY chart,rank""").fetchall(),
            "验收库原三榜有变")


def eligible(db):
    # 一次匹配只绑定一个版本。核验期间站点更新了详情的，留给下一轮增量处理。
    cfgs = {p["id"]:p for p in provider_feed.load_providers() if p["kind"]=="maccms"}
    for pid, rule, enabled, kind in db.execute("""SELECT DISTINCT b.provider,a.rule_name,a.enabled,a.kind
            FROM new_anime_source a JOIN new_source_binding b ON b.source_id=a.id"""):
        require(pid in cfgs and cfgs[pid]["rule"] == rule and enabled and kind == "maccms",
                "来源开关或规则发生变动")
    db.execute("""CREATE TEMP TABLE accepted ON COMMIT DROP AS
        SELECT b.*,a.slug,a.rule_name FROM new_source_binding b
        JOIN new_anime_source a ON a.id=b.source_id
        JOIN new_provider_item i USING(provider,external_id)
        JOIN provider_item p USING(provider,external_id)
        JOIN provider_cursor pc USING(provider)
        LEFT JOIN source_binding old USING(provider,external_id)
        WHERE p.status='unmatched' AND old.source_id IS NULL AND p.revision=i.revision
          AND p.title=i.title AND p.year=i.year AND (pc.paused_until IS NULL OR pc.paused_until<=now())""")
    db.execute("CREATE UNIQUE INDEX ON accepted(source_id)")
    db.execute("CREATE UNIQUE INDEX ON accepted(slug,rule_name)")
    db.execute("ANALYZE accepted")
    return one(db, "SELECT count(*) FROM accepted")


def catalog_index(db, previous):
    n = db.execute("""INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes,rule_name)
        SELECT a.id,a.kind,a.name,a.slug,a.enabled,a.interval_minutes,a.rule_name
        FROM new_anime_source a JOIN accepted b ON b.source_id=a.id""").rowcount
    db.execute("""INSERT INTO source_binding(source_id,provider,external_id,anilist_id,bound_at,last_indexed)
        SELECT source_id,provider,external_id,anilist_id,bound_at,last_indexed FROM accepted""")
    updated = db.execute("""UPDATE provider_item p SET status='bound',error=NULL FROM accepted b
        JOIN new_provider_item i USING(provider,external_id)
        WHERE p.provider=b.provider AND p.external_id=b.external_id AND p.status='unmatched'
          AND p.title=i.title AND p.year=i.year AND p.revision=i.revision""").rowcount
    require(updated == n, "来源详情已被其他采集任务修改")
    db.execute("""INSERT INTO bangumi_schedule(subject_id,anilist_id,origin,checked_at,next_at,last_error)
        SELECT b.* FROM new_bangumi_schedule b JOIN directory_title d USING(subject_id)
        WHERE d.position>%s AND (d.media->>'id')::int=b.anilist_id""", (previous,))
    db.execute("""INSERT INTO series(slug,title,synopsis,year,tags,artwork,published,source_id,credit,
            homepage,anilist_id,country_code)
        SELECT s.slug,s.title,s.synopsis,s.year,s.tags,s.artwork,true,
            coalesce(own.source_id,fallback.source_id),s.credit,s.homepage,s.anilist_id,'JP'
        FROM new_series s JOIN directory_title d ON d.slug=s.slug
        JOIN (SELECT slug,anilist_id,min(source_id) AS source_id FROM accepted GROUP BY slug,anilist_id)
            fallback ON fallback.slug=s.slug AND fallback.anilist_id=s.anilist_id
        LEFT JOIN accepted own ON own.source_id=s.source_id AND own.slug=s.slug
        WHERE d.position>%s AND s.year=(d.catalog->>'year')::int AND s.country_code='JP'
          AND (d.media->>'id')::int=s.anilist_id AND s.published ORDER BY d.position""", (previous,))
    db.execute("""INSERT INTO episode(series_id,episode_key,sort_order,label,title,synopsis,thumbnail,
            duration_seconds,published)
        SELECT s.id,e.episode_key,e.sort_order,e.label,e.title,e.synopsis,e.thumbnail,e.duration_seconds,true
        FROM new_episode e JOIN new_series t ON t.id=e.series_id JOIN series s ON s.slug=t.slug
        JOIN directory_title d ON d.slug=s.slug WHERE d.position>%s AND e.published
          AND e.episode_key=e.sort_order::text AND e.sort_order>0
          AND e.duration_seconds=(d.media->'_seconds'->>(e.sort_order-1))::int
        ORDER BY d.position,e.sort_order""", (previous,))
    db.execute("""CREATE TEMP TABLE mapped ON COMMIT DROP AS
        SELECT x.id AS old,e.id AS eid,s.slug,s.anilist_id,e.sort_order,e.duration_seconds,d.subject_id
        FROM new_episode x JOIN new_series t ON t.id=x.series_id JOIN series s ON s.slug=t.slug
        JOIN directory_title d ON d.slug=s.slug JOIN episode e ON e.series_id=s.id
        WHERE d.position>%s AND e.sort_order=x.sort_order AND e.episode_key=x.episode_key""", (previous,))
    db.execute("CREATE UNIQUE INDEX ON mapped(old)")
    db.execute("CREATE UNIQUE INDEX ON mapped(eid)")
    db.execute("ANALYZE mapped")
    db.execute("""INSERT INTO bangumi_chapter(id,subject_id,kind,number,ep,name,name_cn,air_date,seconds,episode_id,state)
        SELECT c.id,c.subject_id,c.kind,c.number,c.ep,c.name,c.name_cn,c.air_date,c.seconds,m.eid,
               CASE WHEN c.state='matched' AND m.eid IS NULL THEN 'ready' ELSE c.state END
        FROM new_bangumi_chapter c JOIN directory_title d ON d.subject_id=c.subject_id
        LEFT JOIN mapped m ON c.episode_id=m.old AND c.subject_id=m.subject_id AND c.ep=m.sort_order
        WHERE d.position>%s""", (previous,))
    return n

def import_candidates(db):
    # 对每一条候选完整比对来源、作品、章节 ID、季内号、累计号及正篇状态。
    count = one(db, """SELECT count(*) FROM new_source_candidate c JOIN accepted b ON b.source_id=c.source_id""")
    inserted = db.execute("""INSERT INTO source_candidate(source_id,episode_id,revision,descriptor,active,
                              retry_at,attempts,last_error)
        SELECT c.source_id,m.eid,c.revision,c.descriptor,true,
               CASE WHEN c.resolved_at IS NULL THEN c.retry_at ELSE now() END,c.attempts,c.last_error
        FROM new_source_candidate c JOIN accepted b ON c.source_id=b.source_id
        JOIN mapped m ON m.old=c.episode_id AND m.slug=b.slug AND m.anilist_id=b.anilist_id
        JOIN bangumi_chapter r ON r.episode_id=m.eid AND r.subject_id=m.subject_id
        WHERE c.active AND r.state='matched' AND r.kind=0 AND r.ep=m.sort_order
          AND c.descriptor->'chapter'=jsonb_build_object(
            'subject',r.subject_id,'chapter',r.id,'sort',r.number,'ep',r.ep)
          AND jsonb_array_length(c.descriptor->'links')>0
        ORDER BY m.eid,(c.descriptor->>'priority')::int,c.source_id""").rowcount
    require(inserted == count, "候选缺少已校验的分集或来源")
    require(not one(db, """SELECT EXISTS (SELECT 1 FROM mapped m WHERE NOT EXISTS(
        SELECT 1 FROM source_candidate c WHERE c.episode_id=m.eid AND c.active))"""), "新增集缺少入口")
    return inserted


def publish_verified(db):
    # 暂时签名、未通过实播以及只有可访问清单的地址不随版本复制，仍按需解析。
    db.execute("""CREATE TEMP TABLE live ON COMMIT DROP AS
        SELECT l.*,m.eid,c.resolved_at,c.retry_at,probe.value AS evidence
        FROM new_playback_line l JOIN new_anime_source a ON a.id=l.provider
        JOIN accepted b ON b.source_id=a.id JOIN mapped m ON l.episode_id=m.old AND m.slug=b.slug
        JOIN new_source_candidate c ON c.source_id=a.id AND c.episode_id=m.old
        JOIN new_import_job j ON j.episode_id=m.old AND j.source_id=a.id AND j.episode_key=m.sort_order::text
        CROSS JOIN LATERAL jsonb_array_elements(a.playback_probe) AS probe
        WHERE l.enabled AND l.available AND l.expires_at IS NULL AND l.quality='HLS'
          AND l.origin='https://bgm.tv/subject/'||m.subject_id AND left(l.manifest,8)='https://'
          AND position('?' IN l.manifest)=0 AND position('#' IN l.manifest)=0
          AND c.active AND c.resolved_at IS NOT NULL AND c.last_error IS NULL AND j.state='ready'
          AND j.updated_at>now()-interval '12 hours'
          AND probe.value->>'mode'='direct' AND probe.value->>'episode'=m.sort_order::text
          AND (probe.value->>'height')::int>0 AND (probe.value->>'frames')::int>=2
          AND abs((probe.value->>'duration')::numeric-m.duration_seconds)<=greatest(45,m.duration_seconds*0.08)
          AND EXISTS(SELECT 1 FROM jsonb_array_elements(c.descriptor->'links') AS link
                     WHERE link->>1=l.manifest AND a.name||' · '||(link->>0)=l.name)""")
    db.execute("CREATE UNIQUE INDEX ON live(manifest)")
    db.execute("CREATE UNIQUE INDEX ON live(eid,provider)")
    db.execute("ANALYZE live")
    require(not one(db, """SELECT EXISTS (SELECT 1 FROM live l JOIN playback_line p
                    ON split_part(split_part(p.manifest,'?',1),'#',1)=l.manifest)"""),
            "已发布作品占用相同地址")
    lines = db.execute("""INSERT INTO playback_line(episode_id,name,priority,manifest,quality,enabled,origin,
                                                     provider,available,expires_at)
        SELECT eid,name,priority,manifest,quality,enabled,origin,provider,available,expires_at FROM live""").rowcount
    saved = db.execute("""INSERT INTO import_job(source_id,episode_key,title,state,attempts,updated_at,
                                                 revision,episode_id)
        SELECT j.source_id,j.episode_key,j.title,j.state,j.attempts,j.updated_at,j.revision,l.eid
        FROM live l JOIN new_import_job j ON j.episode_id=l.episode_id AND j.source_id=l.provider""").rowcount
    require(saved == lines, "验播记录和线路数不符")
    db.execute("""UPDATE anime_source a SET playback_probe=t.probes FROM
        (SELECT provider,jsonb_agg(evidence ORDER BY (evidence->>'episode')::int) AS probes
         FROM live GROUP BY provider) t WHERE a.id=t.provider""")
    saved = db.execute("""UPDATE source_candidate c SET resolved_at=l.resolved_at,retry_at=l.retry_at
        FROM live l WHERE c.source_id=l.provider AND c.episode_id=l.eid""").rowcount
    require(saved == lines, "候选与实播记录不符")
    return lines


def apply(src, db, rows, media, previous, *, max_stale=0, minimum=1, commit=False):
    started = time.monotonic()
    with src.transaction(force_rollback=True), db.transaction(force_rollback=not commit):
        src.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        src.execute("SET LOCAL statement_timeout='120s'")
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute("SET LOCAL statement_timeout='120s'")
        db.execute("SET LOCAL work_mem='16MB'")
        require(src.info.dbname.startswith("exp") and src.info.dbname != db.info.dbname,
                "发布输入只能来自独立演练库")
        require(src.info.server_version//10000 == db.info.server_version//10000, "跨大版本不使用二进制传输")
        validate_snapshot(src, rows, media, previous)
        total = transfer(src, db, previous)
        print("snapshot", total, flush=True)
        # 正式切换时目录、采集与解析写入已暂停。旧版读请求仍可执行。
        db.execute("LOCK TABLE provider_item,source_binding,anime_source IN SHARE ROW EXCLUSIVE MODE")
        accepted = eligible(db)
        stale = total["source_binding"]-accepted
        require(accepted > 0 and 0 <= stale <= max_stale, f"来源变更数超过许可范围 {stale}")
        archive_apply.ensure_indexes(db)
        archive_apply.append_catalog(db, rows, media, previous)
        require(catalog_index(db, previous) == accepted, "来源数量不符")
        require(one(db, """SELECT count(*) FROM bangumi_schedule b JOIN directory_title d USING(subject_id)
                            WHERE d.position>%s""", (previous,)) == len(media), "分集目录数量不符")
        print("mapped", accepted, "elapsed", round(time.monotonic()-started, 2), flush=True)
        candidates = import_candidates(db)
        print("candidates", candidates, "elapsed", round(time.monotonic()-started, 2), flush=True)
        verified = publish_verified(db)
        require(verified >= minimum, f"可发布的实测线路不足 {verified}")
        counts = db.execute("""SELECT count(distinct m.slug),count(*),count(*) FILTER (WHERE v.n>0),
            count(*) FILTER (WHERE v.n>=2),count(distinct m.slug) FILTER (WHERE v.n>0)
            FROM mapped m LEFT JOIN (SELECT eid,count(*) AS n FROM live GROUP BY eid) v USING(eid)""").fetchone()
        result = dict(added=len(rows)-previous, matched=counts[0], episodes=counts[1], sources=accepted,
                      stale=stale, candidates=candidates, verified=verified, live_episodes=counts[2],
                      dual=counts[3], live_titles=counts[4], committed=commit)
    print("receipt", json.dumps(result), "elapsed", round(time.monotonic()-started, 2), flush=True)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--previous", type=int, required=True)
    p.add_argument("--max-stale", type=int, default=0, help="可跳过的已变化来源，默认遇变化整体回滚")
    p.add_argument("--minimum-lines", type=int, default=1)
    p.add_argument("--commit", action="store_true", help="提交到目标数据库，不提供此选项则仅做事务回滚演练")
    args = p.parse_args()
    rows = json.loads((args.folder/"catalog.json").read_bytes())
    media = json.loads((args.folder/"media.json").read_bytes())
    with psycopg.connect(os.environ["ARCHIVE_DATABASE_URL"], autocommit=True, connect_timeout=5) as src, \
            source_index.connect() as db:
        apply(src, db, rows, media, args.previous, max_stale=args.max_stale,
              minimum=args.minimum_lines, commit=args.commit)


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as exc:
        # 错误详情可能含有用户数据库连接地址或上游签名。
        raise SystemExit(f"发布失败 {exc.sqlstate} {type(exc).__name__} {exc.diag.message_primary}") from None
