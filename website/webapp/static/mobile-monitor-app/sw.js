'use strict';
// Migration only: retire the previous PWA without touching website sessions.
const LEGACY_PATH='/static/mobile-monitor-app/';
self.addEventListener('install',event=>event.waitUntil(self.skipWaiting()));
self.addEventListener('activate',event=>event.waitUntil((async()=>{
 const names=await caches.keys();
 await Promise.all(names.filter(name=>name.startsWith('w28-monitor-')).map(name=>caches.delete(name)));
 await self.clients.claim();
 await self.registration.unregister();
 const windows=await self.clients.matchAll({type:'window',includeUncontrolled:true});
 for(const client of windows){
  const url=new URL(client.url);
  if(url.origin===self.location.origin&&url.pathname.startsWith(LEGACY_PATH)){
   await client.navigate(LEGACY_PATH+'index.html').catch(()=>{});
  }
 }
})()));
// No fetch cache, push handler, notification, API request, or business write.
