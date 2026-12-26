import {expect, test} from "bun:test";
import {adjacentEpisode, resumeEpisode} from "../app/lib/library";
import {currentSeason, localDay, scheduleInfo, timeLabel, weekStart} from "../app/lib/schedule";

const seconds = (iso:string)=>Date.parse(iso)/1000;
const thursday = seconds("2026-12-24T14:00:00Z");
const first = seconds("2026-10-01T14:00:00Z");
const airing = {beginAt:first, weeklyAt:first};
const week = 86400*7;

test("按日本季度、北京时间处理跨日和周一零点",()=>{
  const midnight = seconds("2026-12-20T16:00:00Z");
  expect(localDay(midnight-1)).toBe(7);
  expect(localDay(midnight)).toBe(1);
  expect(weekStart(thursday)).toBe(midnight);
  expect(timeLabel(thursday)).toBe("22:00");
  expect(currentSeason(seconds("2026-12-31T15:00:00Z"))).toBe("2027-Q1");
});

test("周表不超出开播和结束时间，缺失结束日期不跨季续排",()=>{
  expect(scheduleInfo(airing,thursday)).toMatchObject({weekday:4,slot:thursday,season:"2026-Q4",status:"airing"});
  expect(scheduleInfo(airing,first-week)).toMatchObject({status:"upcoming",slot:undefined});
  expect(scheduleInfo({...airing,endAt:thursday-1},thursday)).toMatchObject({status:"finished",slot:undefined});
  expect(scheduleInfo(airing,thursday+2*week)).toMatchObject({status:undefined,slot:undefined});
  expect(scheduleInfo({...airing,endAt:thursday+3*week},thursday+2*week).slot).toBe(thursday+2*week);
  expect(scheduleInfo({beginAt:first},thursday).slot).toBeUndefined();
});

test("续播与上下集仅指向相邻的可播集，完播不重播原集或跳过缺集",()=>{
  const last = {key:"1",time:12,updated:0,ended:true};
  expect(resumeEpisode(["1","2"],last)).toEqual({key:"2",resume:true});
  expect(resumeEpisode(["1","3"],last)).toEqual({key:undefined,resume:false});
  expect(resumeEpisode(["1","3"],{...last,key:"3",ended:false})).toEqual({key:"3",resume:true});
  expect(resumeEpisode([],last)).toEqual({key:undefined,resume:false});
  expect(adjacentEpisode(["1","3"],"3",-1)).toBeUndefined();
  expect(adjacentEpisode(["1","2"],"2",-1)).toBe("1");
});

test("详情页优先续看原集或紧邻的下一集，待验时保留解析目标",()=>{
  const last = {key:"1",time:12,updated:0,ended:true};
  expect(resumeEpisode(["1","3"],last,["2"])).toEqual({key:"2",resume:true});
  expect(resumeEpisode(["3"],last,["2"])).toEqual({key:"2",resume:true});
  expect(resumeEpisode(["2","3"],last,["1"])).toEqual({key:"2",resume:true});
  expect(resumeEpisode(["3"],last,["4"])).toEqual({key:undefined,resume:false});
  const partial = {...last,ended:false};
  expect(resumeEpisode(["2"],partial,["1"])).toEqual({key:"1",resume:true});
  expect(resumeEpisode(["1"],partial,["2"])).toEqual({key:"1",resume:true});
  expect(resumeEpisode(["2"],partial,["3"])).toEqual({key:undefined,resume:false});
});

test("无历史时优先首集，没有入口时不创建虚构集号",()=>{
  expect(resumeEpisode(["2"],undefined,["1"])).toEqual({key:"1",resume:false});
  expect(resumeEpisode(["1"],undefined,["2"])).toEqual({key:"1",resume:false});
  expect(resumeEpisode([],undefined,["3"])).toEqual({key:undefined,resume:false});
  expect(resumeEpisode([])).toEqual({key:undefined,resume:false});
});
