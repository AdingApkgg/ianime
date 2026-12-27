import {expect, test} from "bun:test";
import {collectionCache} from "../app/lib/collection-cache.server";

function fixture() {
  let time=0;
  const jobs:Array<ReturnType<typeof Promise.withResolvers<string>>>=[];
  const read=collectionCache(()=>{
    const job=Promise.withResolvers<string>();
    jobs.push(job);
    return job.promise;
  },()=>"offline",()=>time);
  return {read,jobs,at:(ms:number)=>{time=ms;}};
}

test("冷启动合并请求，短时命中不等待刷新，30 秒后等待同一轮结果", async()=>{
  const {read,jobs,at}=fixture();
  const pending=[read(),read()];
  expect(jobs).toHaveLength(1);
  jobs[0].resolve("first");
  expect(await Promise.all(pending)).toEqual(["first","first"]);
  at(11_999);
  expect(await read()).toBe("first");
  expect(jobs).toHaveLength(1);
  at(12_000);
  expect(await Promise.all(Array.from({length:20},read))).toEqual(Array(20).fill("first"));
  at(29_999);
  expect(await read()).toBe("first");
  at(30_000);
  const blocked=read();
  expect(jobs).toHaveLength(2);
  jobs[1].resolve("next");
  expect(await blocked).toBe("next");
  expect(await read()).toBe("next");
  expect(jobs).toHaveLength(2);
});

test("服务端故障短暂退避，反复失败也不能延长列表的 90 秒有效期", async()=>{
  const {read,jobs,at}=fixture();
  const cold=read();
  jobs[0].resolve("known");
  await cold;
  at(12_000);
  expect(await read()).toBe("known");
  jobs[1].reject(new Response(null,{status:503}));
  await Bun.sleep(0);
  at(16_999);
  expect(await read()).toBe("known");
  expect(jobs).toHaveLength(2);
  at(88_000);
  const old=read();
  jobs[2].reject(new Response(null,{status:500}));
  expect(await old).toBe("known");
  at(90_000);
  const expired=read();
  jobs[3].reject(new Response(null,{status:503}));
  expect(await expired).toBe("offline");
  const recovered=read();
  jobs[4].resolve("recovered");
  expect(await recovered).toBe("recovered");
});

test("初次不可用不缓存空结果，其他异常不当作目录离线", async()=>{
  const {read,jobs,at}=fixture();
  const cold=read();
  jobs[0].reject(new Response(null,{status:503}));
  expect(await cold).toBe("offline");
  const live=read();
  jobs[1].resolve("live");
  await live;
  at(31_000);
  const bad=read();
  const error=new Response(null,{status:403});
  jobs[2].reject(error);
  await expect(bad).rejects.toBe(error);
  const broken=read();
  jobs[3].reject(new Error("invalid data"));
  await expect(broken).rejects.toThrow("invalid data");
});
