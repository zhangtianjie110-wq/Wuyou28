'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const nodes=new Map(),node=selector=>{if(!nodes.has(selector))nodes.set(selector,{textContent:'',innerHTML:'',querySelector:node,getAttribute(){},setAttribute(){},classList:{toggle(){}}});return nodes.get(selector);};
const window={},now=Date.parse('2026-11-15T19:15:00+08:00');
const navigator={onLine:true};
vm.runInNewContext(fs.readFileSync('webapp/static/draw-header.js','utf8'),{window,navigator,document:{querySelector:node,addEventListener(){}},Date:class extends Date{static now(){return now;}}});
const ui=window.DrawHeader;
const update=(issue,number='9+0+2=11',status=null)=>ui.update({draws:{items:[{nbr:issue,number,time:'2026-11-15 18:56:30'}]},status});
update('3506368');ui.tick(105);
assert.equal(node('#dh-issue').textContent,'3506368');
assert.match(node('#dh-result').innerHTML,/<span>9<\/span>/);
assert.match(node('#dh-result').innerHTML,/<b>11<\/b>/);
assert.equal(node('.dh-countdown').textContent,'01:45');
const completed=node('#dh-result').innerHTML;
ui.tick(0);assert.equal(node('#dh-result').innerHTML,completed,'pending draw retains completed result');
assert.equal(node('.dh-waiting').hidden,true,'unknown source must not animate');
update('3506367','0+0+0=0');assert.equal(node('#dh-issue').textContent,'3506368','late stale poll cannot replace latest draw');
ui.tick(null);assert.equal(node('.dh-countdown').textContent,'--:--');
update('3506369','bad');assert.match(node('#dh-result').innerHTML,/暂无开奖结果/);
const status={state:'waiting',captured_at:new Date(now).toISOString(),draw_status:{expected:true,
 lastAt:'2026-11-15T18:56:30+08:00',startsAt:'2026-11-15T19:00:00+08:00',
 opensAt:'2026-11-15T19:30:00+08:00',until:'2026-11-15T19:40:00+08:00'}};
update('3506369','9+0+2=11',status);assert.equal(ui.waiting(),'维护中');
ui.tick(0);assert.equal(node('.dh-waiting').hidden,true);assert.equal(node('.dh-countdown').textContent,'维护中');
update('3506369','9+0+2=11',{...status,error:'source failed'});assert.equal(ui.waiting(),'','maintenance must not hide source faults');
const normal={...status,draw_status:{expected:false}};
update('3506369','9+0+2=11',normal);ui.tick(0);
assert.equal(node('.dh-waiting').hidden,false);assert.equal(node('#dh-issue').textContent,'3506370');
assert.equal(node('.dh-countdown').textContent,'开奖中');
for(let i=0;i<100;i++)ui.tick(0);
assert.equal(node('#dh-result').innerHTML,completed,'waiting ticks keep completed result cached');
update('3506368','0+0+0=0',normal);assert.equal(node('#dh-issue').textContent,'3506370');
update('3506370','2+6+9=17',normal);
assert.equal(node('.dh-waiting').hidden,true,'real result exits waiting immediately');
assert.match(node('#dh-result').innerHTML,/<b>17<\/b>/);
for(const bad of [{...normal,error:'failed'},{...normal,state:'paused'},{...normal,captured_at:new Date(now-61000).toISOString()}]){
 update('3506370','2+6+9=17',bad);ui.tick(0);assert.equal(node('.dh-waiting').hidden,true);
}
update('3506370','2+6+9=17',normal);ui.tick(0);navigator.onLine=false;ui.tick(0);
assert.equal(node('.dh-waiting').hidden,true,'offline does not pretend to wait');
assert.ok(!/canvas|dialog|progress/.test(node('#draw-header').innerHTML),'retired scratch and progress UI must stay absent');
console.log('PASS: waiting ball lifecycle, fresh result, offline/stale/error/maintenance guards, cached equation and stale poll');
