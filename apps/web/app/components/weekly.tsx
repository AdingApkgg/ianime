import { Link } from "react-router";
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
    <Link key={item.slug} to={"/anime/"+item.slug} className="slot" title={item.title}>
      <time>{timeLabel(item.slot)}</time>
      <img src={item.poster} loading="lazy" referrerPolicy="no-referrer" alt=""/>
      <span>{item.title}</span>
      <small>{item.episodes ? "可看 "+item.episodes+" 集" : item.pending ? "待解析" : "查看详情"}</small>
    </Link>);
}

export function WeeklyPanel({items,now}:ScheduleProps) {
  const today = localDay(now);
  const [selected,setDay] = useState(today);
  const dates = weekStart(now);
  const dayItems = items.filter(s=>s.weekday===selected);
  return <section className="week-panel">
    <div className="section-title"><CalendarDays size={21}/><h2>每周放送</h2>
      <Link className="sort ml-auto" to="/weekly">完整放送表 <ChevronRight size={16}/></Link>
    </div>
    <div className="week-tabs" role="group" aria-label="选择放送日">
      {weekdays.map((day,i)=><button key={day} aria-pressed={selected===i+1}
        aria-label={day} onClick={()=>setDay(i+1)}>{today===i+1 ? "今天" : day}
        <small>{dateLabel(dates,i+1)}</small></button>)}
    </div>
    <div aria-live="polite" className="week-list">
      <ScheduleItems items={dayItems}/>
      {!dayItems.length && <p>这天暂无已收录的周播排期</p>}
    </div>
    <p className="week-note">预计放送时间为北京时间，站内更新以可看集数为准。</p>
  </section>;
}

export function FullWeek({items,now}:ScheduleProps) {
  const today = localDay(now);
  const start = weekStart(now);
  return <div className="wrap full-week">
    <div className="section-title"><CalendarDays/><h1>本周放送表</h1>
      <Link className="sort ml-auto" to="/library?season=current">当季新番 <ChevronRight size={16}/></Link>
    </div>
    <p className="week-note">{dateLabel(start,1)} – {dateLabel(start,7)} · 北京时间 · 按周播规则预计，实际放送和站内更新可能有变动。</p>
    <div className="week-days">
      {weekdays.map((day,i)=>{
        const daily = items.filter(item=>item.weekday===i+1);
        return <section key={day} className={today===i+1 ? "today":""}>
          <h2>{day} <span>{dateLabel(start,i+1)}</span>{today===i+1 && <b>今天</b>}</h2>
          {daily.length ? <ScheduleItems items={daily}/> : <p>暂无已收录的周播排期</p>}
        </section>;
      })}
    </div>
  </div>;
}
