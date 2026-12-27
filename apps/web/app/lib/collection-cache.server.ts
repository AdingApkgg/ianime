// 仅用于不含用户信息的公开列表。播放详情、分集和线路不走这里。
export function collectionCache<T>(load:()=>Promise<T>, offline:()=>T, now=Date.now) {
  const fresh = 12_000, refreshLimit = 30_000, errorLimit = 90_000;
  let cached:{at:number; rows:T}|undefined;
  let loading:Promise<T>|undefined;
  let retryAt = 0;

  function refresh() {
    if (!loading) {
      loading=load().then(rows=>{
        cached={at:now(),rows};
        retryAt=0;
        return rows;
      }).catch((err:unknown)=>{
        if (!(err instanceof Response) || err.status<500) {
          cached=undefined;
          throw err;
        }
        const time=now();
        if (cached && time>=cached.at && time-cached.at<errorLimit) {
          // 接口短暂故障时限制重试频率，不能把旧数据的保存时间向后推。
          retryAt=time+5_000;
          return cached.rows;
        }
        return offline();
      }).finally(()=>{loading=undefined;});
    }
    return loading;
  }

  return async function read() {
    const time=now();
    if (cached && time>=cached.at) {
      const age=time-cached.at;
      if (age<fresh || (age<errorLimit && time<retryAt)) return cached.rows;
      if (age<refreshLimit) {
        // 当前请求直接返回，后续请求共享同一次刷新。非服务端故障会清空缓存。
        if (!loading) void refresh().catch(()=>console.warn("目录刷新失败，下次访问时重新读取"));
        return cached.rows;
      }
    }
    return refresh();
  };
}
