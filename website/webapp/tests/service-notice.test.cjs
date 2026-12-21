const {test}=require('node:test');
const assert=require('node:assert/strict');
require('../static/service-notice.js');
const {message}=globalThis.ServiceNotice;
const now=Date.now(),data={status:{state:'online',captured_at:new Date(now).toISOString()}};
test('normal waiting stays quiet, offline/error/paused and stale data are distinct',()=>{
  assert.equal(message({...data,status:{...data.status,state:'waiting',draw_status:{expected:true}}},{now}), '');
  assert.match(message(data,{online:false,now}),/网络已断开/);
  assert.match(message(data,{failed:true,now}),/更新失败/);
  assert.match(message({...data,status:{...data.status,state:'paused'}},{now}),/已暂停/);
  assert.match(message(data,{now:now+181000}),/更新延迟/);
  assert.match(message(data,{now:now+46000,lastSuccess:now}),/更新延迟/);
});
test('admin reminder exposes check names without rendering server error strings',()=>{
  const text=message({...data,operations:{failed:['backup','disk'],error:'SECRET'}},{now});
  assert.match(text,/每日备份、磁盘空间/);assert.ok(!text.includes('SECRET'));
  assert.equal(message(data,{now}),'');
});
test('historical reconciliation stays in diagnostics without a global toast',()=>{
  const historical={...data,operations:{state:'degraded',failed:['settlements']}};
  assert.equal(message(historical,{now}),'');
  assert.deepEqual(historical.operations.failed,['settlements']);
  assert.match(message({...historical,operations:{failed:['settlements','disk']}},{now}),/磁盘空间需要检查/);
  assert.match(message(historical,{online:false,now}),/网络已断开/);
  assert.match(message({...historical,status:{...data.status,error:'sync failed'}},{now}),/开奖同步异常/);
});
test('timed cards suppress repeated polling, serialize sources and reset safely',t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  function element(){
    return {hidden:true,children:[],classList:{add(){},remove(){}},
      append(...nodes){this.children.push(...nodes);},
      replaceChildren(...nodes){this.children=nodes;},
      get firstElementChild(){return this.children[0];},
      set textContent(value){this.text=value;this.children=[];},
      get textContent(){return (this.text||'')+this.children.map(n=>n.textContent).join('');}};
  }
  const node=element(),saved={};
  for(const key of ['document','requestAnimationFrame','cancelAnimationFrame','getComputedStyle'])saved[key]=globalThis[key];
  Object.assign(globalThis,{document:{querySelector:()=>node,createElement:element},requestAnimationFrame:fn=>{fn();return 1;},cancelAnimationFrame(){},getComputedStyle:()=>({opacity:'0'})});
  const api=globalThis.ServiceNotice;
  try{
    api.reset();api.update({...data,operations:{failed:['settlements']}});
    assert.equal(node.hidden,true);
    api.update({...data,operations:{failed:['settlements','backup']}});
    assert.equal(node.hidden,false);assert.match(node.textContent,/每日备份/);assert.ok(!node.textContent.includes('订单核对'));
    t.mock.timers.tick(4000);t.mock.timers.tick(200);assert.equal(node.hidden,true);
    api.update({...data,status:{...data.status,captured_at:new Date(now+1000).toISOString()},operations:{failed:['backup']}});
    assert.equal(node.hidden,true,'Updated timestamps must not replay a dismissed condition');
    api.update(data);api.error();assert.equal(node.hidden,false);assert.match(node.textContent,/更新失败/);
    api.notify('analysis',{title:'样本不足',text:'所选 2000 个样本，当前仅有 216 个'});
    assert.match(node.textContent,/更新失败/,'Analysis waits for the current notice');
    t.mock.timers.tick(4000);t.mock.timers.tick(200);assert.match(node.textContent,/样本不足/);
    api.clear('analysis');api.notify('analysis',{title:'样本不足',text:'所选 500 个样本'});
    t.mock.timers.tick(200);assert.match(node.textContent,/500/);
    api.notify('service',{title:'网络已断开',text:'等待恢复'});api.clear('service');
    t.mock.timers.tick(4000);t.mock.timers.tick(200);assert.equal(node.hidden,true);
    api.reset();api.notify('analysis',{title:'提示',text:'safe <img src=x onerror=bad()>'});
    assert.match(node.textContent,/<img/);assert.equal(node.firstElementChild.children[2].children.length,0);
    api.reset();t.mock.timers.tick(5000);assert.equal(node.hidden,true);assert.equal(node.textContent,'');
  }finally{api.reset();Object.assign(globalThis,saved);}
});
