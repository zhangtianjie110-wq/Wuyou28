'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const handlers={},deleted=[],navigated=[];
let claimed=false,unregistered=false,installed=false;
const base='https://phone.example/static/mobile-monitor-app/';
const context={URL,caches:{keys:async()=>['w28-monitor-old','desktop-assets','private-session-data'],delete:async name=>deleted.push(name)},
 self:{location:new URL(base+'sw.js'),addEventListener:(name,fn)=>handlers[name]=fn,
 skipWaiting:async()=>{installed=true;},registration:{unregister:async()=>{unregistered=true;}},
 clients:{claim:async()=>{claimed=true;},matchAll:async()=>[
  {url:base+'index.html',navigate:async url=>navigated.push(url)},
  {url:'https://phone.example/',navigate:async()=>assert.fail('Website must stay open')},
  {url:'https://other.example/static/mobile-monitor-app/',navigate:async()=>assert.fail('Foreign origin')}
 ]}}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/mobile-monitor-app/sw.js'),'utf8'),context);
async function event(name){let pending;handlers[name]({waitUntil:p=>pending=p});await pending;}
(async()=>{
 assert.deepEqual(Object.keys(handlers).sort(),['activate','install']);
 await event('install');await event('activate');
 assert(installed&&claimed&&unregistered);
 assert.deepEqual(deleted,['w28-monitor-old']);assert.deepEqual(navigated,['/static/mobile-monitor-app/index.html']);
 const webpageRemoved=[],webpageUnregistered=[];
 const webpage={URL,URLSearchParams,location:{href:'https://phone.example/',search:''},
  document:{getElementById:()=>({}),documentElement:{dataset:{}}},
  navigator:{serviceWorker:{getRegistrations:async()=>[
   {scope:base,unregister:async()=>webpageUnregistered.push(base)},
   {scope:'https://phone.example/',unregister:async()=>assert.fail('Unrelated website worker')}
  ]}},
  caches:{keys:async()=>['w28-monitor-old','desktop-assets','private-session-data'],delete:async name=>webpageRemoved.push(name)},
  window:{caches:{}}};
 vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/mobile-init.js'),'utf8'),webpage);
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(webpageRemoved,['w28-monitor-old']);assert.deepEqual(webpageUnregistered,[base]);
 console.log('PASS: retired PWA unregisters, removes only its own cache, preserves website/private data and has no fetch/push handlers');
})().catch(error=>{console.error(error);process.exitCode=1;});
