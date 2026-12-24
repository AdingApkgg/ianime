const DAY = 86400;
const WEEK = DAY * 7;
const BEIJING = 8 * 3600;
const JAPAN = 9 * 3600;

export type Schedule = {
  beginAt?:number; endAt?:number; weeklyAt?:number;
  platforms?:string[]; format?:string;
};

// 季度按日本首播日期划分，周历统一按北京时间，从周一开始。
export function currentSeason(seconds = Date.now()/1000) {
  const date = new Date((seconds + JAPAN)*1000);
  return date.getUTCFullYear()+"-Q"+(1 + Math.floor(date.getUTCMonth()/3));
}

export const weekdays = ["周一","周二","周三","周四","周五","周六","周日"];
export function localDay(seconds:number) {
  return new Date((seconds+BEIJING)*1000).getUTCDay() || 7;
}
export function timeLabel(seconds:number) {
  return new Date((seconds+BEIJING)*1000).toISOString().slice(11,16);
}
export function weekStart(now:number) {
  return (Math.floor((now+BEIJING)/DAY) + 1 - localDay(now))*DAY - BEIJING;
}

export function scheduleInfo(row:Schedule, now:number) {
  const {beginAt,endAt,weeklyAt} = row;
  const season = beginAt != null ? currentSeason(beginAt) : undefined;
  // 部分周播作品没有完结日期，只在首播季度推算，避免让旧番无限连载。
  const inRun = endAt != null ? now < endAt : weeklyAt != null && season===currentSeason(now);
  const status = beginAt == null ? undefined : beginAt > now ? "upcoming" as const :
    endAt != null && endAt <= now ? "finished" as const : inRun ? "airing" as const : undefined;
  const weekday = weeklyAt != null ? localDay(weeklyAt) : undefined;
  let slot:number|undefined;
  if (weeklyAt != null && beginAt != null) {
    const start = weekStart(now);
    const at = weeklyAt + Math.ceil((start-weeklyAt)/WEEK)*WEEK;
    if (at >= weeklyAt && at >= beginAt && (endAt != null ? at < endAt : currentSeason(at)===season))
      slot = at;
  }
  return {season, status, weekday, slot};
}
