import { afterAll, expect, setSystemTime, test } from "bun:test";
import { online, parseRange } from "../online";

const line = (id:number, version="same") => ({
  id, name:"镜像"+id, quality:"1080P", byte_length:12, asset_key:"ia:"+version,
  manifest:"https://ia"+id+".us.archive.org/5/items/example/online.mp4",
});
const api = Bun.serve({hostname:"127.0.0.1",port:0,fetch:()=>Response.json([line(1),line(2,"other"),line(3)])});
const url = () => "https://watch.example/online/title/3/1/"+crypto.randomUUID()+".mp4";
afterAll(() => api.stop(true));

test("Range 头和后缀范围",()=>{
  expect(parseRange("bytes=-3",12)).toEqual({start:9,end:11});
  expect(parseRange("bytes=10-",12)).toEqual({start:10,end:11});
  for(const invalid of ["bytes=12-","bytes=5-3","bytes=-0","bytes=3-5,6-8"])
    expect(parseRange(invalid,12)).toBeNull();
});

test("主镜像中途断开后从精确偏移继续，不混入另一版本",async()=>{
  const calls:string[]=[];
  const fake = (async (source:string, init:RequestInit) => {
    const range=new Headers(init.headers).get("range")!;
    calls.push(new URL(source).hostname+" "+range);
    if (calls.length===1) {
      let first=true;
      const body=new ReadableStream({pull(c){
        if(first){first=false;c.enqueue(new TextEncoder().encode("234"));}
        else c.error(Error("disconnect"));
      }});
      return new Response(body,{status:206,headers:{"Content-Range":"bytes 2-9/12"}});
    }
    return new Response("56789",{status:206,headers:{"Content-Range":"bytes 5-9/12"}});
  }) as typeof fetch;
  const path=url();
  const res=await online(new Request(path,{headers:{Range:"bytes=2-9"}}),api.url.origin,fake);
  expect(res.status).toBe(206);
  expect(await res.text()).toBe("23456789");
  expect(calls).toEqual(["ia1.us.archive.org bytes=2-9","ia3.us.archive.org bytes=5-9"]);
  const status=await online(new Request(path+"?status"),api.url.origin);
  expect(await status.json()).toEqual({active:3,failures:1});
});

test("错误范围不能拼接，耗尽可用镜像后结束",async()=>{
  let calls=0;
  const fake=(async () => {
    calls++;
    return new Response("wrong",{status:206,headers:{"Content-Range":"bytes 0-4/12"}});
  }) as typeof fetch;
  const res=await online(new Request(url()),api.url.origin,fake);
  await expect(res.text()).rejects.toThrow();
  expect(calls).toBe(2);
});

test("主镜像停顿时，备用镜像在读超时前接续并取消慢连接",async()=>{
  const calls:string[]=[];
  let stopped=false;
  const fake = (async (_source:string, init:RequestInit) => {
    calls.push(new Headers(init.headers).get("range")!);
    if (calls.length===1) {
      const body=new ReadableStream({
        start(c){c.enqueue(new TextEncoder().encode("0123"));},
        cancel(){stopped=true;},
      });
      return new Response(body,{status:206,headers:{"Content-Range":"bytes 0-11/12"}});
    }
    return new Response("456789ab",{status:206,headers:{"Content-Range":"bytes 4-11/12"}});
  }) as typeof fetch;
  const res=await online(new Request(url()),api.url.origin,fake);
  expect(await res.text()).toBe("0123456789ab");
  expect(stopped).toBe(true);
  expect(calls).toEqual(["bytes=0-11","bytes=4-11"]);
},4000);

test("主备先后断流时只重连一次，仍从已送达的最后一个字节后开始",async()=>{
  const calls:string[]=[];
  const fake = (async (_source:string, init:RequestInit)=>{
    calls.push(new Headers(init.headers).get("range")!);
    const start=(calls.length-1)*4;
    return new Response("0123456789ab".slice(start,start+4),
      {status:206,headers:{"Content-Range":`bytes ${start}-11/12`}});
  }) as typeof fetch;
  const res=await online(new Request(url()),api.url.origin,fake);
  expect(await res.text()).toBe("0123456789ab");
  expect(calls).toEqual(["bytes=0-11","bytes=4-11","bytes=8-11"]);
});

test("低速时预热上限 8 MiB，断流从备用块中间开始，块尾继续正常请求",async()=>{
  const size=8*1024*1024+12;
  const largeApi=Bun.serve({hostname:"127.0.0.1",port:0,fetch:()=>
    Response.json([line(1),line(3)].map(l=>({...l,byte_length:size})))});
  const calls:string[]=[];
  const fake=(async (_source:string,init:RequestInit)=>{
    const range=new Headers(init.headers).get("range")!;
    calls.push(range);
    const headers={"Content-Range":range.replace("="," ")+"/"+size};
    if (calls.length===1) {
      setSystemTime(new Date(Date.now()+3000));
      let n=0;
      const body=new ReadableStream({async pull(c){
        if (n++===0) c.enqueue(new Uint8Array([0,1,2,3]));
        else if(n===2) {
          await Bun.sleep(15);
          c.enqueue(new Uint8Array([4,5]));
        } else c.error(Error("disconnect"));
      }});
      return new Response(body,{status:206,headers});
    }
    if (calls.length===2) {
      const bytes=new Uint8Array(8*1024*1024);
      bytes.set([4,5,6,7]);
      return new Response(bytes,{status:206,headers});
    }
    return new Response(new Uint8Array(8).fill(9),{status:206,headers});
  }) as typeof fetch;
  try {
    const res=await online(new Request(url()),largeApi.url.origin,fake);
    const got=new Uint8Array(await res.arrayBuffer());
    expect(got.length).toBe(size);
    expect([...got.slice(0,8)]).toEqual([0,1,2,3,4,5,6,7]);
    expect(got.at(-1)).toBe(9);
    expect(calls).toEqual(["bytes=0-8388619","bytes=4-8388611","bytes=8388612-8388619"]);
  } finally {
    setSystemTime();
    largeApi.stop(true);
  }
});
