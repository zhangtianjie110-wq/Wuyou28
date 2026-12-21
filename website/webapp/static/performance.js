'use strict';
globalThis.WebsitePerformance=(()=>{
  try{if(window.parent!==window&&window.parent.WebsitePerformance){
    const shared=window.parent.WebsitePerformance,path=globalThis.location?.pathname;
    const context=path==='/combination/condition-analysis.html'?'combination-backtest':path==='/combination/auto-simulation.html'?'combination-analysis':'other';
    window.addEventListener('error',()=>shared.record('script-error',context,0,'error'));
    window.addEventListener('unhandledrejection',()=>shared.record('unhandled-rejection',context,0,'error'));
    return shared;
  }}catch(_error){}
  const key='wuyou28:performance:v1',limit=200;
  const names=new Set(['document','module','route','backtest','request','script-error','unhandled-rejection','strategy-refresh']);
  const outcomes=new Set(['ok','http-error','network','timeout','cancelled','invalid-json','error','superseded','login-required','vip-required','unavailable']);
  const routes=new Set(['trends','omissions','combination-analysis','combination-backtest','profile','vip']);
  const endpoints=new Set(['/api/session','/api/login','/api/register','/api/account','/api/account/profile','/api/overview','/api/draws','/api/trends','/api/public/overview','/api/public/draws','/api/public/trends','/api/combination-favorites','/api/auto-simulation','/combination/conditions.json','/combination/occurrences.json','/combination/history.json']);
  const modules=new Set(['account','vip-payment-client','vip-page']);
  let events=[],flushTimer=null;
  const now=()=>globalThis.performance?.now?.()??Date.now();
  function endpoint(url,base=location.href){try{const parsed=new URL(url,base);return parsed.origin===location.origin&&endpoints.has(parsed.pathname)?parsed.pathname:'other';}catch(_error){return 'other';}}
  function clean(value){
    if(!value||!names.has(value.kind)||!outcomes.has(value.outcome))return null;
    const duration=Number(value.duration_ms);
    if(!Number.isFinite(duration)||duration<0||duration>86400000)return null;
    const context=routes.has(value.context)||modules.has(value.context)||endpoints.has(value.context)?value.context:'other';
    const at=Number(value.at);
    return {at:Number.isFinite(at)&&at>0?at:Date.now(),kind:value.kind,context,outcome:value.outcome,duration_ms:Math.round(duration*10)/10,
      status:Number.isInteger(value.status)&&value.status>=100&&value.status<=599?value.status:0,
      polls:Number.isInteger(value.polls)&&value.polls>=0?Math.min(value.polls,100000):0};
  }
  function flush(){clearTimeout(flushTimer);flushTimer=null;try{localStorage.setItem(key,JSON.stringify(events));}catch(_error){}}
  try{const saved=JSON.parse(localStorage.getItem(key)||'[]');if(Array.isArray(saved))events=saved.slice(-limit).map(clean).filter(Boolean);}catch(_error){}
  function record(kind,context,duration_ms,outcome='ok',extra={}){
    try{const event=clean({...extra,at:Date.now(),kind,context,duration_ms,outcome});if(!event)return;events.push(event);events=events.slice(-limit);if(!flushTimer)flushTimer=setTimeout(flush,2000);}catch(_error){}
  }
  function start(kind,context){const started=now();let done=false;return (outcome='ok',extra={})=>{if(done)return;done=true;record(kind,context,now()-started,outcome,extra);};}
  function snapshot(){
    const groups=new Map();
    for(const e of events){const name=e.kind+':'+e.context;if(!groups.has(name))groups.set(name,[]);groups.get(name).push(e);}
    return {version:1,limit,recent:events.map(e=>({...e})),summary:[...groups].map(([name,rows])=>{
      const times=rows.map(e=>e.duration_ms).sort((a,b)=>a-b);
      return {name,count:rows.length,failures:rows.filter(e=>!['ok','cancelled','superseded'].includes(e.outcome)).length,p95_ms:times[Math.ceil(times.length*.95)-1],max_ms:times.at(-1)};
    })};
  }
  function download(){const blob=new Blob([JSON.stringify(snapshot(),null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='wuyou28-performance.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  window.addEventListener('pagehide',flush);
  document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='hidden')flush();});
  window.addEventListener('load',()=>{setTimeout(()=>{
    const nav=globalThis.performance?.getEntriesByType?.('navigation')?.[0];
    if(nav)record('document','document',nav.loadEventEnd||now());
  },0);},{once:true});
  window.addEventListener('error',()=>record('script-error','other',0,'error'));
  window.addEventListener('unhandledrejection',()=>record('unhandled-rejection','other',0,'error'));
  return {record,start,endpoint,snapshot,download};
})();
