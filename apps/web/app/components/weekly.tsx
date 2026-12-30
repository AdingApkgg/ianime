import {seriesPath} from "../lib/urls";
import {Posters} from "./posters";
import {Crumbs} from "./discovery";
import { Link, useSearchParams } from "react-router";
import { CalendarDays, ChevronRight } from "lucide-react";
import { useState } from "react";
import { localDay, timeLabel, weekStart, weekdays } from "../lib/schedule";
import type { weeklyEntries } from "../lib/popular.server";

type Entries = ReturnType<typeof weeklyEntries>;
type ScheduleProps = {items:Entries; now:number};

function dateLabel(start:number, day:number) {
  return new Date((start+(day-1)*86400+8*3600)*1000).toISOString().slice(5,10).replace("-","/");
}

function ScheduleItems({items}:{items:Entries}) {
  return items.map(item=>
    <Link key={item.slug} to={seriesPath(item)} className="slot" title={item.title}>
      <time>{timeLabel(item.slot)}</time>
      <img src={item.poster} loading="lazy" referrerPolicy="no-referrer" alt=""/>
      <span>{item.title}</span>
      <small>{item.episodes ? "可看 "+item.episodes+" 集" : item.pending ? "待解析" : "查看详情"}</small>
    </Link>);
}

export function WeeklyPanel({items,now}:ScheduleProps) {
  const today = localDay(now);
  const [selected,setDay] = useState(today);

  const dayItems = items.filter(s=>s.weekday===selected);
  return <section className="week-panel">
    <div className="section-title"><CalendarDays size={21}/><h2>每周放送</h2>
      <Link className="sort ml-auto" to="/schedule">完整放送表 <ChevronRight size={16}/></Link>
    </div>
    <div className="week-tabs" role="group" aria-label="选择放送日">
      {weekdays.map((day,i)=><button key={day} aria-pressed={selected===i+1}
        aria-label={day} onClick={()=>setDay(i+1)}>{today===i+1 ? "今天" : day}
        <small>{items.filter(item=>item.weekday===i+1).length+" 部"}</small></button>)}
    </div>
    <div aria-live="polite" className="week-covers">
      <Posters items={dayItems.slice(0,3)}/>
      {!dayItems.length && <p>这天暂无已收录的周播排期</p>}
    </div>
    {dayItems.length>3 && <Link className="sort" to={"/schedule?d="+(selected%7)}>查看当天全部 {dayItems.length} 部</Link>}
  </section>;
}

export function FullWeek({items,now,unknown}:ScheduleProps & {unknown:number}) {
  const today = localDay(now);
  const start = weekStart(now);
  const [params]=useSearchParams();
  const day=params.get("d")??"";
  const selected=/^[0-6]$/.test(day)?Number(day)||7:today;
  return <div className="wrap full-week">
    <Crumbs title="放送表"/>
    <div className="section-title"><CalendarDays/><h1>本周放送表</h1>
      <Link className="sort ml-auto" to="/?season=current">当季新番 <ChevronRight size={16}/></Link>
    </div>
    <p className="week-note">{dateLabel(start,1)} – {dateLabel(start,7)} · 北京时间 · 按周播规则预计，实际放送和站内更新可能有变动。</p>
    <div className="week-tabs week-links">{weekdays.map((label,i)=>
      <Link key={label} to={"/schedule?d="+((i+1)%7)} preventScrollReset aria-current={i+1===selected?"page":undefined}>
        {i+1===today?"今天":label}<small>{items.filter(s=>s.weekday===i+1).length} 部</small>
      </Link>)}</div>
    <div className="week-days">
      {weekdays.map((day,i)=>{
        const daily = items.filter(item=>item.weekday===i+1);
        return <section key={day} data-active={selected===i+1} className={today===i+1 ? "today":""}>
          <h2>{day} <span>{dateLabel(start,i+1)}</span>{today===i+1 && <b>今天</b>}</h2>
          {daily.length ? <ScheduleItems items={daily}/> : <p>暂无已收录的周播排期</p>}
        </section>;
      })}
    </div>
    {unknown>0 && <p className="week-note">另有 {unknown} 部连载番剧暂无本周固定排期。<Link to="/?status=airing">查看连载</Link></p>}
  </div>;
}
