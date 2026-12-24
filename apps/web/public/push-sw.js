self.addEventListener("push",event=>{
  let note;
  try {note=event.data.json();} catch {note={};}
  const url=/^\/anime\/[a-z0-9-]+\/\d+(#comments)?$/.test(note.url)?note.url:"/account";
  event.waitUntil(self.registration.showNotification("iAnime",{
    body:note.title||"你有新消息",icon:"/mark.svg",tag:"ianime-"+note.id,data:url,
  }));
});
self.addEventListener("notificationclick",event=>{
  event.notification.close();
  const url=new URL(event.notification.data,self.location.origin);
  if(url.origin===self.location.origin)event.waitUntil(self.clients.openWindow(url.href));
});
