'use strict';
// Shared responsive layout for the desktop website, phone website and Mini App.
// Clear only the retired installed monitor's worker and offline caches.
void (async()=>{
 try{
  if('serviceWorker'in navigator){
   const scope=new URL('/static/mobile-monitor-app/',location.href).href;
   const registrations=await navigator.serviceWorker.getRegistrations();
   await Promise.all(registrations.filter(r=>r.scope===scope).map(r=>r.unregister()));
  }
  if('caches'in window){
   const names=await caches.keys();
   await Promise.all(names.filter(n=>n.startsWith('w28-monitor-')).map(n=>caches.delete(n)));
  }
 }catch(_){/* Retry on the next visit; login and favorites are untouched. */}
})();
(()=>{
 const material=document.getElementById('mobile-material');
 if(new URLSearchParams(location.search).get('mobile')==='1'){if(material)material.disabled=true;return;}
 document.documentElement.dataset.desktopMobile='1';
 document.documentElement.dataset.homeBalance='2';
 if(material)return;
 const link=document.createElement('link');link.id='mobile-material';link.rel='stylesheet';
 link.href='/static/mobile-material.css?v=20261121-web-r1';link.media='(max-width:767px)';
 document.head.append(link);
})();
