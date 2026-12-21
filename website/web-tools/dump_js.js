// 用 core.js 算一遍，输出 JSON，和 Python 照 Swift 写的版本对比
const fs=require('fs');const vm=require('vm');
const ctx={console,Intl,setTimeout,clearTimeout,atob:s=>Buffer.from(s,'base64').toString('binary'),
  document:{addEventListener(){}} ,fetch:null,indexedDB:null};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('/root/web/conditions.js','utf8')+fs.readFileSync('/root/web/core.js','utf8')+';this.W28=W28;',ctx);
const W=ctx.W28;
const h=JSON.parse(fs.readFileSync('/tmp/hist.json'));
// 走 core.js 自己的校验和追加流程：伪造一次 fetch
ctx.fetch=async()=>({ok:true,status:200,json:async()=>h});
(async()=>{await W.poll();
 const out={n:W.n,conds:{},tails:[],share25:{},share13:{},misses:W.misses().map(x=>[x.cur,x.p]),tailMisses:W.tailMisses().map(x=>x.cur),odds:{},ana:{}};
 const C=W.conditions();
 for(const k of [1,2,3])for(const c of C[k])out.conds[c.key]=[c.cur,c.avg,c.mean,c.m,c.last,c.odds];
 for(const t of W.tails())out.tails.push([t.cur,t.avg,t.m]);
 const f=(p,k)=>({curLo:0,curHi:null,lastLo:0,lastHi:null,oddLo:100,oddHi:null,shareK:k,shareP:p});
 // 占比：用筛选的结果反推（≥ p 的个数）
 for(const k of [2.5,1.3])for(const p of [30,50,70,90])out[k==2.5?'share25':'share13'][p]=C[2].concat(C[3]).filter(c=>W.passes(c,f(p,k))).length;
 out.filters={a:C[2].concat(C[3]).filter(c=>W.passes(c,{curLo:1.5,curHi:3,lastLo:0.5,lastHi:null,oddLo:1000,oddHi:5000,shareK:2.5,shareP:60})).map(c=>c.key)};
 for(const nums of [[13],[0],[5,22],[0,9],[27,27,27],[3,13,13]]){const a=W.analysis(nums,null);out.ana[nums.join('-')]=[a.count,a.max,a.avg,a.cur,a.occ.slice(-30).map(o=>[o.seq,o.issue,o.gap,o.p,o.next])]}
 for(const t of [37,0,99]){const a=W.analysis([],t);out.ana['t'+t]=[a.count,a.max,a.avg,a.cur,a.occ.slice(-30).map(o=>[o.seq,o.issue,o.gap,o.p,o.next])]}
 for(const nums of [[13],[2],[15],[3,13],[5,22],[10,5,11],[0,0,0]])out.odds[nums.join('-')]=W.odds(nums);
 fs.writeFileSync('/tmp/js_out.json',JSON.stringify(out));console.log('js done n=',W.n);
})();
