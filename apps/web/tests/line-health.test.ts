import { expect, test, spyOn } from "bun:test";
import { hlsBudgets, manifestPolicy, nextLine, recordLine, switchOnError, withoutForbiddenRetry,
  slowFragment, watchDelivery } from "../app/lib/line-health";
import type { Line } from "../app/lib/library";

function line(host: string, id: number): Line {
  return {id, name: host, quality: "HLS", manifest: `https://${host}/${id}.m3u8?token=private`};
}

test("站外备线不挤掉可续播的直连，即使直连上次失败", () => {
  const external = {...line("player.bilibili.com",1),quality:"EMBED"};
  const direct = line("direct-video.invalid",2);
  recordLine(direct,true);
  recordLine(external,false);
  expect(nextLine([external,direct])).toBe(1);
  expect(nextLine([external,direct], new Set([1]))).toBe(0);
  expect(nextLine([external])).toBe(0);
  expect(nextLine([external],new Set([0]))).toBe(-1);
});

test("茅台仅在有已审外嵌且没有其他直连时检查慢片，手选仍允许等待", () => {
  const mt = line("vodcnd14.sbjxc.com", 11);
  expect(watchDelivery(mt,false,false,true)).toBeTrue();
  expect(watchDelivery(mt,true,false,true)).toBeFalse();
  expect(watchDelivery(mt,false,true,true)).toBeFalse();
  expect(watchDelivery(mt,false,false,false)).toBeFalse();
  expect(watchDelivery(line("vodcnd14.sbjxc.com.invalid",1),false,false,true)).toBeFalse();
  expect(watchDelivery({...mt,quality:"MP4"},false,false,true)).toBeFalse();
  expect(watchDelivery({...mt,alternateCut:true},false,false,true)).toBeFalse();
});

test("清单、首片和拖动分开计时，正常缓冲与即将完成的分片不提前换线", () => {
  const sample = {loaded:105979,total:1635424,loading:{start:5000,first:6000,end:0},aborted:false};
  expect(slowFragment(7999,12999,sample)).toBeFalse();
  expect(slowFragment(11000,16000,sample)).toBeTrue();
  expect(slowFragment(11000,16000,{...sample,loaded:1500000})).toBeFalse();
  expect(slowFragment(11000,16000,{...sample,loading:{...sample.loading,start:14000}})).toBeFalse();
  expect(slowFragment(11000,16000,{...sample,loading:{...sample.loading,end:14500}})).toBeFalse();
  expect(slowFragment(9000,16000,{...sample,aborted:true})).toBeFalse();
  expect(slowFragment(11000,16000,{...sample,total:0})).toBeFalse();
  expect(slowFragment(11000,16000,{...sample,loaded:0,total:0})).toBeTrue();
  expect(slowFragment(8000,12000)).toBeFalse();
  expect(slowFragment(12000,18000)).toBeTrue();
  // 上一片传得慢，但播放头刚前进过，不能因预缓冲慢而中断播放。
  expect(slowFragment(800,38000,sample)).toBeFalse();
});

test("有备线时保留快速切换，手选和最后一条线路给冷清单留足时间", () => {
  expect(hlsBudgets(false, true)).toEqual({firstByte:4500, manifest:6000, startup:8000, stall:9000});
  for (const budget of [hlsBudgets(true, true), hlsBudgets(false, false), hlsBudgets(true, false)]) {
    expect(budget.firstByte).toBeGreaterThan(16500);
    expect(budget.manifest).toBeGreaterThanOrEqual(budget.firstByte);
    expect(budget.startup).toBeGreaterThan(budget.manifest);
    expect(budget.stall).toBeLessThan(budget.startup);
  }
});

test("清单只在手选或最后直连超时后重试一次，HTTP 错误和快速备线均不重试", () => {
  for (const manual of [true, false]) for (const another of [true, false]) {
    const budget = hlsBudgets(manual, another);
    const policy = manifestPolicy(budget).default;
    expect(policy.errorRetry).toBeNull();
    expect(policy.maxTimeToFirstByteMs).toBe(budget.firstByte);
    expect(policy.maxLoadTimeMs).toBe(budget.manifest);
    if (manual || !another) expect(policy.timeoutRetry?.maxNumRetry).toBe(1);
    else expect(policy.timeoutRetry).toBeNull();
  }
});

test("清单失败立即换线，播放中的普通分片错误交给 HLS 恢复", () => {
  for (const detail of ["manifestLoadError", "manifestLoadTimeOut", "manifestParsingError", "levelLoadError"]) {
    expect(switchOnError(false, detail, false)).toBeTrue();
  }
  expect(switchOnError(false, "fragLoadError", false)).toBeFalse();
  expect(switchOnError(false, "levelLoadError", true)).toBeFalse();
  expect(switchOnError(true, "fragLoadError", true)).toBeTrue();
});

test("首播和拖动后遇到明确的 403 立即换线，字幕和普通网络波动不误判", () => {
  for (const ready of [false,true]) {
    for (const details of ["manifestLoadError","levelLoadError","fragLoadError","keyLoadError","audioTrackLoadError"]) {
      expect(switchOnError(false, details, ready, {response:{code:403}})).toBeTrue();
      expect(switchOnError(false, details, ready, {networkDetails:{status:403}})).toBeTrue();
    }
    expect(switchOnError(false, "fragLoadError", ready, {response:{code:403},frag:{type:"subtitle"}})).toBeFalse();
    expect(switchOnError(false, "subtitleTrackLoadError", ready, {response:{code:403}})).toBeFalse();
    expect(switchOnError(false, "fragLoadError", ready, {response:{code:0}})).toBeFalse();
    expect(switchOnError(false, "fragLoadError", ready, {response:{code:503}})).toBeFalse();
  }
});

test("403 禁止重试，其他响应仍遵守原有 HLS 加载策略", () => {
  const policy = {default:{maxTimeToFirstByteMs:3000, maxLoadTimeMs:5000, timeoutRetry:null,
    errorRetry:{maxNumRetry:3, retryDelayMs:500, maxRetryDelayMs:2000}}};
  const retry = withoutForbiddenRetry(policy).default.errorRetry!;
  const url = "https://cdn.invalid/frag.ts";
  expect(retry.shouldRetry!(retry,0,false,{url,code:403},true)).toBeFalse();
  expect(retry.shouldRetry!(retry,0,false,{url,code:503},true)).toBeTrue();
  expect(retry.shouldRetry!(retry,0,false,undefined,false)).toBeFalse();
  expect(policy.default.errorRetry).not.toHaveProperty("shouldRetry");
  const custom = withoutForbiddenRetry({default:{...policy.default,
    errorRetry:{...policy.default.errorRetry,shouldRetry:()=>false}}}).default.errorRetry!;
  expect(custom.shouldRetry!(custom,0,false,{url,code:503},true)).toBeFalse();
});

test("同会话不同集避开失败主机，手选恢复或过期后恢复原优先级", () => {
  const time = spyOn(Date, "now").mockReturnValue(1000);
  const a = line("first.invalid", 1);
  const next = [line("first.invalid", 2), line("backup.invalid", 3)];
  try {
    recordLine(a, true);
    expect(nextLine(next)).toBe(1);
    recordLine(next[0], false);
    expect(nextLine(next)).toBe(0);
    recordLine(a, true);
    time.mockReturnValue(301001);
    expect(nextLine(next)).toBe(0);
  } finally {
    recordLine(a, false);
    time.mockRestore();
  }
});

test("所有线路降权仍有兜底，每轮尝试有上限，字节镜像独立处理", () => {
  const lines = [line("primary.invalid", 1), line("secondary.invalid", 2)];
  try {
    recordLine(lines[0], true);
    expect(nextLine([lines[0]])).toBe(0);
    expect(nextLine([{...lines[0], asset_key:"file"}, lines[1]])).toBe(0);
    expect(nextLine(lines, new Set([1]))).toBe(0);
    recordLine(lines[1], true);
    expect(nextLine(lines)).toBe(0);
    expect(nextLine(lines, new Set([0]))).toBe(1);
    expect(nextLine(lines, new Set([0,1]))).toBe(-1);
  } finally {
    lines.forEach(item => recordLine(item, false));
  }
});

test("吉吉已知拒绝清单的主机仍可单独起播、手选或兜底", () => {
  const jj = line("svip.jijiplay14.com", 10);
  const backup = line("alternative.invalid", 11);
  const lines = [jj, backup];
  expect(nextLine(lines)).toBe(1);
  expect(nextLine([jj])).toBe(0);
  expect(nextLine(lines, new Set([1]))).toBe(0);
  expect(nextLine([line("svip.jijiplay14.com.example.invalid", 12), backup])).toBe(0);
  recordLine(jj, false);
  expect(nextLine([backup, line("svip.jijiplay14.com", 13)])).toBe(1);
  recordLine(jj, true);
  expect(nextLine(lines)).toBe(1);
  expect(nextLine(lines, new Set([0]))).toBe(1);
  expect(nextLine(lines, new Set([0, 1]))).toBe(-1);
});

test("切集沿用上次播放成功的主机，失败仅影响本机，其他备线保持顺序", () => {
  const lines = [line("one.invalid", 21), line("two.invalid", 22), line("three.invalid", 23)];
  recordLine(line("two.invalid", 20), false);
  expect(nextLine(lines)).toBe(1);
  recordLine(lines[0], true);
  expect(nextLine(lines)).toBe(1);
  recordLine(lines[1], true);
  expect(nextLine(lines)).toBe(2);
  expect(nextLine(lines, new Set([1, 2]))).toBe(0);
});

test("U 酷仅精确命中的主机降权，实际播放成功优先，失败后备线逐个可试", () => {
  const uk = line("ukzyvod3.ukubf5.com", 31);
  const other = line("ukzyvod4.ukubf5.com", 32);
  const third = line("third.invalid", 33);
  const lines = [uk,other,third];
  expect(nextLine(lines)).toBe(1);
  expect(nextLine([uk])).toBe(0);
  recordLine(uk,false);
  expect(nextLine([other,uk])).toBe(1);
  recordLine(uk,true);
  expect(nextLine(lines)).toBe(1);
  expect(nextLine(lines,new Set([0,1]))).toBe(2);
  expect(nextLine(lines,new Set([1,2]))).toBe(0);
  expect(nextLine(lines,new Set([0,1,2]))).toBe(-1);
});

test("已验证的其他入口先于同一网络均加载失败的两条备线", () => {
  const first = line("1080p.huyall.com", 41);
  const second = line("play.hhuus.com", 42);
  const independent = line("hn.bfvvs.com", 43);
  expect(nextLine([first, second, independent])).toBe(2);
  expect(nextLine([line("svip.jijiplay18.com", 44), first, independent])).toBe(2);
  expect(nextLine([line("v.gsuus.com", 45), first, independent])).toBe(2);
  expect(nextLine([line("svip.jijiplay19.com", 46), independent])).toBe(0);
  expect(nextLine([first, second])).toBe(0);
  recordLine(second, false);
  expect(nextLine([first, second, independent])).toBe(1);
  recordLine(second, true);
});
