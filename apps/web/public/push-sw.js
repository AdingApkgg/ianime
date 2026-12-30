function receipt(proof,state) {
  if(!proof)return Promise.resolve();
  return fetch("/api/user/push-receipt",{method:"POST",credentials:"same-origin",
    headers:{"Content-Type":"application/json"},body:JSON.stringify({proof,state}),signal:AbortSignal.timeout(5000)})
    .catch(()=>{});
}
self.addEventListener("push",event=>{
  let note;
  try {note=event.data.json();} catch {note={};}
  const url=/^\/(?:anime\/)?[a-z0-9-]+\/[1-9]\d{0,5}(#comments)?$/.test(note.url)?note.url:"/account";
  event.waitUntil(self.registration.showNotification("iAnime",{
    body:note.title||"你有新消息",icon:"/mark.svg",tag:"ianime-"+note.id,data:{url,proof:note.proof},
  }).then(()=>receipt(note.proof,"shown")));
});
self.addEventListener("notificationclick",event=>{
  event.notification.close();
  const data=event.notification.data;
  const url=new URL(data?.url??data,self.location.origin);
  if(url.origin===self.location.origin)event.waitUntil(Promise.all([self.clients.openWindow(url.href),receipt(data?.proof,"opened")]));
});
