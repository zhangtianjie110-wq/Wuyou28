'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function setup(blocked=false){
  const handlers={},saved={},timers=new Map();let id=0,clock=100;
  const window={addEventListener:(name,fn)=>handlers[name]=fn};window.parent=window;
  const context={window,document:{addEventListener(){},visibilityState:'visible'},URL,Date,Blob,
    location:new URL('https://example.test/combination/condition-analysis.html?password=secret'),
    localStorage:{getItem:()=>null,setItem:(key,value)=>{if(blocked)throw Error('blocked');saved[key]=value;}},
    performance:{now:()=>clock},setTimeout:fn=>{timers.set(++id,fn);return id;},clearTimeout:id=>timers.delete(id)};
  vm.createContext(context);vm.runInContext(fs.readFileSync('webapp/static/performance.js','utf8'),context);
  return {context,metrics:context.WebsitePerformance,handlers,saved,timers,tick:n=>clock+=n};
}
test('records bounded sanitized events, computes p95 and finishes a span only once',()=>{
  const {metrics:m,handlers,saved,tick}=setup();
  const finish=m.start('backtest','combination-backtest');tick(350);finish('ok',{polls:2,secret:'private'});finish('error');
  assert.equal(m.snapshot().recent.length,1);assert.equal(m.snapshot().recent[0].duration_ms,350);
  assert.equal(m.endpoint('occurrences.json?key=private&password=secret'),'/combination/occurrences.json');
  assert.equal(m.endpoint('https://other.test/api/login'),'other');
  assert.equal(m.endpoint('occurrences.json?key=private','https://example.test/combination/condition-analysis.html'),'/combination/occurrences.json');
  for(let i=1;i<=250;i++)m.record('request','/api/login',i,'http-error',{status:503,body:'password'});
  const snap=m.snapshot();assert.equal(snap.recent.length,200);assert.equal(snap.summary[0].p95_ms,240);
  handlers.pagehide();assert.ok(!JSON.stringify(saved).includes('password'));assert.ok(!JSON.stringify(saved).includes('private'));
  snap.recent[0].outcome='changed';assert.notEqual(m.snapshot().recent[0].outcome,'changed');
});
test('disabled storage cannot break request flow; iframe shares parent recorder',()=>{
  const {metrics:m,handlers,context}=setup(true);m.record('route','trends',2);assert.doesNotThrow(handlers.pagehide);
  const childHandlers={},child={window:{parent:context,addEventListener:(name,fn)=>childHandlers[name]=fn}};
  vm.createContext(child);vm.runInContext(fs.readFileSync('webapp/static/performance.js','utf8'),child);
  assert.equal(child.WebsitePerformance,m);
  childHandlers.error();assert.equal(m.snapshot().recent.at(-1).kind,'script-error');
});
test('network spans distinguish invalid JSON, HTTP errors, timeout and cancellation without retries',async()=>{
  const {context,metrics:m}=setup();Object.assign(context,{AbortController,setTimeout,clearTimeout});
  vm.runInContext(fs.readFileSync('webapp/static/network.js','utf8'),context);
  const request=context.WebsiteNetwork.requestJSON;
  context.fetch=async()=>({ok:false,status:403,json:async()=>({detail:'private error'})});await request('/api/account?secret=x');
  context.fetch=async()=>({ok:true,status:200,json:async()=>{throw Error('private body');}});
  await assert.rejects(request('/api/account'),/服务响应不完整/);
  let calls=0;context.fetch=async(url,options)=>{calls++;return new Promise((resolve,reject)=>{
    if(options.signal.aborted)reject(Error('cancel'));else options.signal.addEventListener('abort',()=>reject(Error('timeout')));
  });};
  await assert.rejects(request('/api/login',{method:'POST',body:'secret'},5));
  const abort=new AbortController(),pending=request('/api/account',{signal:abort.signal});abort.abort();await assert.rejects(pending);
  assert.equal(calls,2);
  assert.deepEqual(Array.from(m.snapshot().recent,e=>e.outcome),['http-error','invalid-json','timeout','cancelled']);
  assert.ok(!JSON.stringify(m.snapshot()).includes('private'));assert.ok(!JSON.stringify(m.snapshot()).includes('secret'));
});
