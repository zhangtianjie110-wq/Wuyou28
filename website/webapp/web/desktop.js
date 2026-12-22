'use strict';
/* ========== 数据：真实开奖历史，统计口径和 App 一致（见 core.js） ========== */
const MOB=false;
const pad=n=>String(n).padStart(2,'0');const R=n=>Array.from({length:n},(_,i)=>i);
const tierP=p=>p>=300?3:p>=200?2:p>=100?1:0;
const tierM=m=>tierP(Math.round(m*100));
const lsGet=(k,d)=>{try{const v=localStorage.getItem(k);return v==null?d:v}catch(e){return d}};
const lsSet=(k,v)=>{try{localStorage.setItem(k,v)}catch(e){}};
const maxGap=list=>{let m=0;for(const o of list)if(o.gap>m)m=o.gap;return m};
let MISS=[],TAILMISS=[],COND={1:[],2:[],3:[]},TAILS=[];
function refreshData(){if(!W28.n)return;MISS=W28.misses();TAILMISS=W28.tailMisses();COND=W28.conditions();TAILS=W28.tails()}
/* 筛选：当前倍数、上次倍数、实际赔率、出现占比，四项同时生效（App：CondFilter / Model.passes） */
const F0=()=>({curLo:0,curHi:null,lastLo:0,lastHi:null,oddLo:100,oddHi:null,shareK:2.5,shareP:null});
const fOn=W28.filterOn;
const fSet=(f,i)=>[f.curLo!=0||f.curHi!=null,f.lastLo!=0||f.lastHi!=null,f.oddLo!=100||f.oddHi!=null,f.shareP!=null][i];
const passes=W28.passes;
const findCond=nums=>W28.condition(nums.join('-'));
const filtered=()=>S.condKind==2||S.condKind==3;   // 和 App 一样：筛选只管二串、三串，尾数和收藏不筛
/* 分析页看的组合记在浏览器里，刷新后还是它 */
function anaSaved(){try{const a=JSON.parse(lsGet('wy28ana','')),ok=(x,m)=>Number.isInteger(x)&&x>=0&&x<=m;
 if(a.tail!=null&&ok(a.tail,99))return {nums:[],tail:a.tail};if(Array.isArray(a.nums)&&a.nums.length>=1&&a.nums.length<=3&&a.nums.every(x=>ok(x,27)))return {nums:a.nums,tail:null}}catch(e){}return {nums:[5,22],tail:null}}
/* ========== 状态 ========== */
const S={page:'home',missKind:'sum',condKind:2,condFirst:-1,condQ:'',condDir:-1,filter:F0(),condShow:60,
  ana:{...anaSaved(),count:+lsGet('wy28count',100),recs:+lsGet('wy28recs',50)},user:null,load:'loading',phase:'count',maint:0,late:false,offline:false,missTail:null,landed:null,get fav(){return W28.fav},secs:0,issue:0,until:null,dark:false};
document.documentElement.classList.toggle('dark',S.dark);
/* ========== 小部件 ========== */
const SV=(p,s=18,w=2)=>`<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
const IC={sun:SV('<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',19,1.9),
 bell:SV('<path d="M6 9a6 6 0 1 1 12 0c0 6 2.5 7.5 2.5 7.5h-17S6 15 6 9M10 20a2 2 0 0 0 4 0"/>',19,1.9),
 search:SV('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',17),filter:SV('<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',17),
 sort:SV('<path d="M7 4v16M3 16l4 4 4-4M17 20V4M13 8l4-4 4 4"/>',17),down:SV('<path d="m6 9 6 6 6-6"/>',14,2.2),
 moon:SV('<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',19,1.9),
 star:f=>SV('<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/>',18).replace('fill="none"',`fill="${f?'#f5b400':'none'}"`).replace('stroke="currentColor"',`stroke="${f?'#f5b400':'currentColor'}"`)};
const legend=()=>'';
const TABS=[['home','首页'],['miss','遗漏'],['cond','条件'],['ana','分析']];
const topbar=()=>`<header class="top"><div class="brand"><span class="av" data-act="me" style="width:44px;height:44px;cursor:pointer;box-shadow:inset 0 0 0 2px #fff,0 6px 16px -6px rgba(20,30,60,.35)"></span></div>
 <nav class="seg glass">${TABS.map(t=>`<a href="#${t[0]}" class="${S.page==t[0]?'on':''}">${t[1]}</a>`).join('')}</nav>
 <div class="tools" style="padding:0"><button class="ib glass bellb" data-act="bell" style="position:relative;width:44px;height:44px">${IC.bell}${hasNews()?'<span class="dot"></span>':''}</button></header>`;
function toast(t){document.querySelectorAll('.toast').forEach(x=>x.remove());const d=document.createElement('div');d.className='toast';d.textContent=t;document.body.appendChild(d);setTimeout(()=>d.remove(),1600)}
/* ========== 首页 ========== */
/* 首页开奖历史：/api/public/draws 取今天（北京时间）的开奖，一页 30 期，翻页。
   最新一期在上面的开奖卡里，列表从上一期开始。 */
const HPG=30;
const H={day:0,date:'',items:[],total:null,page:0,done:false,busy:false,err:false,pg:1};
function curDigits(){const d=W28.recent.find(x=>x.issue==S.issue)||W28.recent[0];return d?d.digits:[0,0,0]}
const HDAYS=['今天','昨天','前天'];
function homeList(){if(H.day)return H.items;const cut=S.phase=='roll'?S.issue-1:S.issue;return H.items.filter(r=>r.issue<cut)}
function homeCount(){if(H.total==null)return 0;if(H.day)return H.total;const top=H.items[0];return Math.max(0,H.total-(top&&top.issue>=(S.phase=='roll'?S.issue-1:S.issue)?1:0))}
function homeMerge(items){const m=new Map(H.items.map(x=>[x.issue,x]));items.forEach(x=>m.set(x.issue,x));H.items=[...m.values()].sort((a,b)=>b.issue-a.issue)}
/* 取到能显示第 H.pg 页为止（服务器一次最多 100 条） */
async function homeLoad(reset){if(reset){Object.assign(H,{items:[],total:null,page:0,done:false,err:false,pg:1,date:W28.beijingDay(H.day)})}
 if(H.busy===H.date)return;const date=H.busy=H.date,day=H.day;H.err=false;
 try{while(!H.done&&homeList().length<H.pg*HPG){const r=await W28.draws(day,H.page+1,100);if(date!=H.date)return;H.page++;H.total=r.total;homeMerge(r.items);H.done=H.items.length>=r.total||!r.items.length}}
 catch(e){if(date==H.date)H.err=true}finally{if(H.busy===date)H.busy=false}rh()}
async function homeTop(){if(H.date&&H.date!=W28.beijingDay(H.day))return homeLoad(true);if(H.day)return;const date=H.date;
 try{const r=await W28.draws(0,1,100);if(date!=H.date)return;H.total=r.total;homeMerge(r.items)}catch(e){}rh()}
const combo=s=>`<span class="tg ${s>=14?'da':'xi'}">${s>=14?'大':'小'}${s%2?'单':'双'}</span>`;
function pager(n,p,key){let L=[];if(n<=7)L=R(n).map(i=>i+1);else{L=[1];const a=Math.max(2,Math.min(p-1,n-4)),b=Math.min(n-1,Math.max(p+1,5));if(a>2)L.push('…');for(let i=a;i<=b;i++)L.push(i);if(b<n-1)L.push('…');L.push(n)}
 const k=(x,v,on,off)=>`<button class="key s pg${on?' t1':''}" ${off?'disabled':key?`data-pgk="${key}:${v}"`:`data-hpg="${v}"`}>${x}</button>`;
 return `<div class="pager">${k('‹',p-1,0,p<=1)}${L.map(x=>x=='…'?'<span class="pgdot">…</span>':k(x,x,x==p)).join('')}${k('›',p+1,0,p>=n)}</div>`}
function homeBody(){const cols='1fr 1fr 1.6fr 1fr 1fr',n=Math.max(1,Math.ceil(homeCount()/HPG));if(H.pg>n)H.pg=n;
 const rows=homeList().slice((H.pg-1)*HPG,H.pg*HPG);
 const msg=t=>`<div class="cap" style="text-align:center;padding:40px 0 30px">${t}</div>`;
 const body=rows.length?rows.map((r,k)=>{const x=r.digits,sm=r.sum,land=!H.day&&H.pg==1&&k==0&&S.landed==S.issue;return `<div class="${land?'land':''}" style="display:grid;grid-template-columns:${cols};align-items:center;justify-items:center;text-align:center;height:66px;margin:0 34px;${k?'border-top:1px solid var(--line)':''}">
  <span class="num" style="font-size:15px">${r.issue}</span><span class="num" style="font-size:14px;color:var(--muted);font-weight:500">${r.time.slice(0,5)}</span>
  <span style="display:flex;gap:8px;align-items:center">${x.map(v=>`<span class="key s" style="width:44px;height:42px;font:700 19px Inter;color:var(--ink2);cursor:default">${v}</span>`).join('<span class="op" style="font-size:16px;width:12px">+</span>')}</span>
  <span><span class="key s" style="width:56px;height:42px;font:800 19px Inter;color:var(--ink);cursor:default">${pad(sm)}</span></span><span>${combo(sm)}</span></div>`}).join('')
  :H.err?msg('没取到开奖记录，<button class="lnk" data-act="homeRetry">点这里重试</button>'):H.busy||H.total==null?msg('加载中…'):!homeCount()?msg(H.day?HDAYS[H.day]+'没有开奖记录':'今天还没有更早的开奖，<button class="lnk" data-hday="1">看昨天</button>'):msg('加载中…');
 return `<section class="glass" id="hist" style="padding:0 0 10px;margin-top:28px"><div class="hhead"><span class="h2" style="font-size:20px">开奖历史</span><span style="flex:1"></span><div class="pills" style="background:var(--kbd)">${HDAYS.map((x,i)=>`<button data-hday="${i}" class="${H.day==i?'on':''}">${x}</button>`).join('')}</div></div>
 <div style="display:grid;grid-template-columns:${cols};margin:8px 34px 4px;justify-items:center;text-align:center" class="th"><span>期号</span><span>时间</span><span>号码</span><span>和值</span><span>组合</span></div>
 ${body}</section>${n>1?pager(n,H.pg):''}`}
function pageHome(){return `<div class="wrap">${ST('home')??`${drawCard()}${homeBody()}`}</div>`}
/* ========== 遗漏页（#5 键帽） ========== */
function pageMiss(){const tail=S.missKind=='tail';const list=tail?TAILMISS:MISS;
 return `<div class="wrap"><div class="toolbar glass bar1"><div class="pills glass"><button data-miss="sum" class="${tail?'':'on'}">和值</button><button data-miss="tail" class="${tail?'on':''}">尾数</button></div>
 </div>${ST('miss')??`
 <div class="grid" style="grid-template-columns:repeat(${tail?5:7},1fr)">${list.map(x=>{const t=tierP(x.p);return `<div class="key t${t} ${tail&&x.n==missTail()?'pick':''}" style="height:96px" ${tail?`data-tailmiss="${x.n}"`:`data-ana="${x.n}"`}><div class="k1" style="font-size:32px">${tail?'尾'+x.n:pad(x.n)}</div><div class="k2" style="font-size:16px;margin-top:5px">${x.p}%</div></div>`}).join('')}</div>${tail?tailNext():''}`}</div>`}
/* 尾数下面：上一期是这个尾数时，下一期各尾数的遗漏；默认看最新一期的尾数，点上面的尾数切换 */
const missTail=()=>S.missTail??(W28.sumAt(W28.n)??0)%10;
function tailNext(){const a=missTail();return `<div class="h2" style="font-size:16px;margin:34px 4px 16px">上一期尾${a}，下一期开出<span class="cap" style="margin-left:10px">${S.missTail==null?'最新一期就是尾'+a+'，':''}点上面的尾数可以切换</span></div>
 <div class="grid" style="grid-template-columns:repeat(5,1fr)">${TAILS.slice(a*10,a*10+10).map(c=>`<div class="key t${tierM(c.m)}" style="height:96px" data-cond="${c.key}"><div class="k1" style="font-size:26px">尾${a} 尾${c.tail%10}</div><div class="k2" style="font-size:16px;margin-top:5px">${Math.round(c.m*100)}%</div></div>`).join('')}</div>`}
function condList(){let L;
 if(S.condKind=='fav')L=S.fav.map(k=>W28.condition(k)).filter(Boolean);
 else if(S.condKind=='tail')L=TAILS.slice();
 else{L=COND[S.condKind];if(S.condFirst>=0&&!S.condQ)L=L.filter(c=>c.nums[0]==S.condFirst)}
 const q=S.condQ.replace(/\D/g,'');if(q)L=(S.condKind=='tail'?TAILS:[...COND[2],...COND[3]]).filter(c=>c.id.includes(q)||c.nums.map(pad).join('').includes(q));
 if(fOn(S.filter)&&filtered())L=L.filter(c=>passes(c,S.filter));
 return L.slice().sort((a,b)=>(b.m-a.m)*-S.condDir||(a.id<b.id?-1:1))}
/* ========== 条件页（定稿：标签居中、首号 28 键、排序只切高低、8 列小卡片每页 48 个） ========== */
const nm=c=>c.tail!=null?'尾'+c.id:c.id;
const AR=d=>`<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">${d<0?'<path d="M12 5v14M6 13l6 6 6-6"/>':'<path d="M12 19V5M6 11l6-6 6 6"/>'}</svg>`;
function pageCond(){const L=condList(),k=S.condKind,per=48,n=Math.max(1,Math.ceil(L.length/per)),p=Math.min(S.cpg||1,n);
 const tabs=`<div class="pills glass">${[[2,'二串'],[3,'三串'],['tail','尾数'],['fav','收藏']].map(t=>`<button data-ck="${t[0]}" class="${k==t[0]?'on':''}">${t[1]}</button>`).join('')}</div>`;
 const first=(k==2||k==3)?`<div class="glass rfirst">${R(28).map(i=>`<span class="key s ${S.condFirst==i?'t1':''}" data-first="${i}" style="height:36px;font:700 14px Inter;border-radius:10px;${S.condFirst==i?'':'color:var(--ink2)'}">${pad(i)}</span>`).join('')}</div>`:'<div style="height:14px"></div>';
 const top=`<div class="toolbar glass bar1" style="display:grid;grid-template-columns:1fr auto 1fr;position:relative;z-index:50"><span></span>${tabs}<span style="display:flex;gap:10px;justify-content:flex-end">${filtered()?`<button class="btn glass ${fOn(S.filter)?'on':''}" data-act="filter">${IC.filter}筛选</button>`:''}<button class="btn glass" data-act="sort">${IC.sort}排序<span style="display:flex;color:var(--blue)">${AR(S.condDir)}</span></button></span></div>${first}`;
 const K=c=>{const t=tierM(c.m);return `<div class="key ${t?'t'+t:''} kc h2" data-cond="${c.key}"><div class="k1" style="font-size:20px">${nm(c)}</div><div class="k2" style="font-size:14px;margin-top:4px">${Math.round(c.m*100)}%</div></div>`};
 return `<div class="wrap">${top}${ST('cond')??(L.length?`<div class="kg" style="grid-template-columns:repeat(8,1fr);gap:16px 14px">${L.slice((p-1)*per,p*per).map(K).join('')}</div>${n>1?pager(n,p,'c'):''}`
  :`<section class="glass" style="padding:60px;text-align:center"><div class="h2">${k=='fav'?'还没有收藏':'没有符合的条件'}</div><div class="cap" style="margin-top:8px">${k=='fav'?'在分析页点「收藏」，这里就会出现':'换个首号或者放宽筛选试试'}</div></section>`)}</div>`}
/* ========== 分析页（#7 四块大数据键帽） ========== */
function anaData(a=S.ana){const D=W28.analysis(a.nums,a.tail),c=a.tail!=null||a.nums.length<2||!W28.inCatalog(a.nums.join('-'))?null:findCond(a.nums);
 D.id=a.tail!=null?'尾'+pad(a.tail):(c?c.id:null);return D}
/* 出现时间：北京时间「月-日 时:分」，没取到时先显示省略号，取到后自动补上（/api/public/draw-times） */
const fmt=o=>{const s=W28.timeOf(o.issue);return s?s.slice(5,16):'…'};
/* 取开奖时间：取到了重画；没取到就 10 秒后再试一次，不会连着请求 */
const NT={};
function needTimes(id,issues,missing,draw){W28.loadTimes(issues).then(got=>{if(got)draw();else if(missing()){clearTimeout(NT[id]);NT[id]=setTimeout(()=>{if(missing())needTimes(id,issues,missing,draw)},10000)}})}
let ANA=null;
/* 四个数字块一样宽，数字长了就缩小字号 */
const bigSize=v=>{const s=String(v),w=[...s].reduce((t,c)=>t+(c=='.'?.3:.64),0);return Math.min(50,Math.floor(150/w))};
function pageAna(){const D=ANA=anaData(),a=S.ana;lsSet('wy28ana',JSON.stringify({nums:a.nums,tail:a.tail}));const p=Math.round(D.cur/D.odds*100),t=tierP(p),fav=S.fav.includes(D.key);
 const n=a.count==0?D.occ.length:Math.min(a.count,D.occ.length),show=D.occ.slice(-n),pk=maxGap(show),H=190;
 const numsCaps=D.tail?[Math.floor(a.tail/10),a.tail%10].map(x=>`<span class="key t1" style="width:58px;height:58px;font:800 22px NotoSC;border-radius:16px" data-act="toTail">尾${x}</span>`).join('')
  :a.nums.map((x,i)=>`<span class="key t1" style="width:58px;height:58px;font:800 24px Inter;border-radius:16px" data-pad="${i}">${pad(x)}</span>`).join('');
 const big=[['当前遗漏',D.cur,'期',t],['出现次数',D.count,'次',0],['赔率',D.odds,'',0],['最大间隔',D.max,'期',0]];
 const segs=['一串','二串','三串'].concat(D.tail?['尾数']:[]);const segOn=D.tail?3:a.nums.length-1;
 const recAll=D.occ.slice().reverse().slice(0,a.recs),rN=Math.ceil(recAll.length/60),rP=Math.min(S.rpg||1,rN),rOff=(rP-1)*60,rec=recAll.slice(rOff,rOff+60);
 return `<div class="wrap"><div class="toolbar glass bar1" style="display:grid;grid-template-columns:1fr auto 1fr"><span></span><div class="pills glass">${segs.map((x,i)=>`<button data-seg="${i}" class="${i==segOn?'on':''}">${x}</button>`).join('')}</div>
  <button class="btn glass" data-act="star" style="justify-self:end">${IC.star(fav)}${fav?'已收藏':'收藏'}</button></div>
  <div class="anacaps" style="display:flex;align-items:center;justify-content:center;gap:16px;margin:4px 0 26px">${numsCaps}</div>${ST('ana')??`
 <div class="grid" style="grid-template-columns:repeat(4,minmax(0,1fr));gap:var(--gap);margin:6px 0 26px">${big.map(x=>`<div class="key l t${x[3]}" style="height:132px;align-items:stretch;padding:20px 24px;justify-content:flex-start"><div style="display:flex;align-items:center;height:20px;font:500 13px NotoSC"><span style="opacity:.75">${x[0]}</span>${x[0]=='当前遗漏'?`<span style="flex:1"></span><span style="font:800 20px Inter;${t?'':'color:var(--muted)'}">${p}%</span>`:''}</div><div style="display:flex;align-items:baseline;gap:6px;height:50px;margin-top:8px;white-space:nowrap"><b style="font:800 ${bigSize(x[1])}px/50px Inter;letter-spacing:-.03em">${x[1]}</b><span style="font:700 16px NotoSC;opacity:.75">${x[2]}</span></div></div>`).join('')}</div>
 <section class="glass" style="padding:16px 26px 8px;margin-bottom:var(--gap)"><div style="display:flex;align-items:center;gap:10px;margin-bottom:6px"><span class="h2" style="font-size:16px">遗漏走势</span><span style="flex:1"></span><button class="btn glass" data-act="cnt-count" style="">${cntLabel(a.count)}${IC.down}</button></div>
  ${chartHTML(196)}</section>
 <section class="glass" style="padding:16px 24px 26px"><div style="display:flex;align-items:center;gap:10px;margin-bottom:16px"><span class="h2" style="font-size:16px">出现记录</span><span style="flex:1"></span>${legend()}<button class="btn glass" data-act="cnt-recs" style="">${cntLabel(S.ana.recs)}${IC.down}</button></div>
  <div class="grid" style="grid-template-columns:repeat(15,1fr);gap:16px 10px">${rec.map((o,i)=>{const tt=tierP(o.p);return `<div class="key s t${tt}" style="height:50px" data-rec="${D.occ.length-1-i-rOff}"><b style="font:800 15px Inter;line-height:1">${o.p}%</b>${o.seq==null?'<i class="badge" style="font-style:normal">当前</i>':''}</div>`}).join('')}</div>${rN>1?pager(rN,rP,'r'):''}</section>`}</div>`}

/* ========== 走势图：App 同款 ==========
   快划左右滚动（带惯性）；按住或慢慢拖，白卡跟着手指（时间、次数、间隔、倍数），拖到边上自动往那边翻；
   轻点选中/取消；松手 1.5 秒后白卡淡出。电脑上鼠标悬停也能看。 */
let G=null;
const cntLabel=n=>n?`最近 ${n} 次`:'全部';
function chartHTML(h){return `<div class="gc" id="gc"><div class="gc-view" id="gcv" style="height:${h}px"><div class="gc-track" id="gct"></div><i class="gc-avg" id="gca"></i><span class="cap gc-avgl" id="gcal"></span><div class="gc-guide" id="gcg"></div><i class="gc-dot" id="gcd"></i><div class="gc-card" id="gcc"></div></div><div class="cap gc-foot"><span id="gcl"></span><span style="flex:1"></span><span id="gcm"></span><span style="flex:1"></span><span id="gcr"></span></div></div>`}
function initChart(){const v=document.getElementById('gcv');if(!v)return;const D=ANA,n=S.ana.count==0?D.occ.length:Math.min(S.ana.count,D.occ.length);
 const data=D.occ.slice(-n),W=v.clientWidth,H=v.clientHeight,minStep=innerWidth<700?4:6,step=Math.max(minStep,W/n),bw=Math.max(1.5,Math.min(16,step*.7)),avg=D.odds;
 const peak=maxGap(data),k=Math.min(6,Math.max(2,Math.ceil(peak/avg))),top=50,yh=v=>Math.min(v/(k*avg),1)*(H-top);
 const max=Math.max(0,n*step-W);G={D,data,n,W,H,step,bw,avg,k,top,yh,max,off:max,sel:null,el:v};
 const tr=document.getElementById('gct');tr.style.width=n*step+'px';
 G.bar=(o,i)=>{const t=tierP(o.p),cur=o.seq==null,h=Math.max(3,yh(o.gap));return `<i data-i="${i}" style="left:${i*step+(step-bw)/2}px;width:${bw}px;height:${h}px;background:${cur?'repeating-linear-gradient(135deg,#0a5fe0 0 4px,#3d86f2 4px 8px)':t?`var(--t${t})`:'var(--bar0)'}"${o.gap>k*avg?' class="cut"':''}></i>`};G.ra=null;
 W28.loadTimes(data.slice(-200).map(o=>o.issue).concat(D.occ.slice(-S.ana.recs).map(o=>o.issue)));
 const ay=H-yh(avg);document.getElementById('gca').style.top=ay+'px';const al=document.getElementById('gcal');al.textContent='1 倍';al.style.top=(ay-9)+'px';
 document.getElementById('gcm').textContent=`1 倍 = 赔率 ${avg} 期`;
 gcPlace();bindChart(v)}
const gcName=o=>o.seq==null?'当前':'第 '+o.seq+' 次';
const gcIdx=x=>Math.max(0,Math.min(G.n-1,Math.floor((x+G.off)/G.step)));
function gcBars(){const a=Math.max(0,Math.floor((G.off-G.W)/G.step)),b=Math.min(G.n,Math.ceil((G.off+2*G.W)/G.step));if(G.ra!=null&&a>=G.ra&&b<=G.rb)return;
 const A=Math.max(0,a-300),B=Math.min(G.n,b+300);G.ra=A;G.rb=B;let h='';for(let i=A;i<B;i++)h+=G.bar(G.data[i],i);document.getElementById('gct').innerHTML=h}
function gcPlace(){if(!G)return;G.off=Math.max(0,Math.min(G.max,G.off));gcBars();document.getElementById('gct').style.transform=`translateX(${-G.off}px)`;
 const a=Math.min(G.n-1,Math.ceil(G.off/G.step-.3)),b=Math.max(0,Math.floor((G.off+G.W)/G.step-.7));
 document.getElementById('gcl').textContent=gcName(G.data[a]);const r=document.getElementById('gcr'),last=b>=G.n-1;r.innerHTML=last?'<b>当前</b>':gcName(G.data[b]);gcCard()}

let TV=1;
function tipHTML(o,tint,r,ratio){const tm=o.seq==null?'当前 还没开出':fmt(o),sq=o.seq??'当前',tn=ratio>=3?3:ratio>=2?2:ratio>=1?1:0,bg=tn?`var(--t${tn})`:'#8a93a6';
 if(TV==1)return `<div class="t1b" style="color:${tint}">${r}<small>倍</small></div><div class="t1s">第 ${sq} 次　间隔 ${o.gap} 期</div><div class="t1s" style="opacity:.7">${tm}</div>`;
 if(TV==2)return `<div class="t2h" style="background:${bg}">${tm}</div><div class="c"><div><span>次数</span><b>${sq}</b></div><div><span>间隔</span><b>${o.gap} 期</b></div><div><span>倍数</span><b style="color:${tint}">${r} 倍</b></div></div>`;
 if(TV==3)return `<div style="display:flex;align-items:center;gap:12px"><span class="t3k" style="background:${bg};box-shadow:0 3px 0 ${tn?`var(--s${tn})`:'#6b7385'}">${r}<small>倍</small></span><div><div style="font:800 15px Inter">间隔 ${o.gap} 期</div><div style="font:500 11.5px Inter,NotoSC;color:var(--muted);margin-top:3px">第 ${sq} 次　${tm}</div></div></div>`;
 if(TV==4)return `<span>${tm}</span><i></i><span>间隔 ${o.gap} 期</span><i></i><b style="color:${tn?['','#7fb2ff','#ffb547','#ff7a70'][tn]:'#fff'}">${r} 倍</b>`;
 return [['时间',tm],['次数',sq],['间隔',o.gap+' 期'],['倍数',`<b style="color:${tint}">${r} 倍</b>`]].map(x=>`<div class="t5r"><span>${x[0]}</span><b>${x[1]}</b></div>`).join('')}
function gcCard(){const c=document.getElementById('gcc'),g=document.getElementById('gcg'),dt=document.getElementById('gcd'),wrap=document.getElementById('gc');if(!c)return;
 const i=G.sel;wrap.classList.toggle('sel',i!=null);document.querySelectorAll('#gct i.on').forEach(x=>x.classList.remove('on'));
 if(i==null){c.style.display=g.style.display=dt.style.display='none';return}
 document.querySelector(`#gct i[data-i="${i}"]`)?.classList.add('on');
 const o=G.data[i],x=i*G.step+G.step/2-G.off;if(x<-G.step||x>G.W+G.step){c.style.display=g.style.display=dt.style.display='none';return}
 const ratio=o.gap/G.avg,tint=ratio>=3?'var(--c3)':ratio>=2?'var(--c2)':ratio>=1?'var(--c1)':'var(--muted)',r=String(Math.round(ratio*100)/100);
 const w=Math.min(G.W-4,[0,214,214,270,300,170][TV]);c.style.width=w+'px';c.style.left=Math.max(2,Math.min(G.W-w-2,x-w/2))+'px';
 if(o.seq!=null&&!W28.timeOf(o.issue)){const want=i,g=G;needTimes('chart',G.data.slice(Math.max(0,i-250),i+250).map(x=>x.issue),()=>G===g&&G.sel===want&&!W28.timeOf(o.issue),()=>{if(G===g&&G.sel===want)gcCard()})}
 c.className='gc-card tv'+TV;c.innerHTML=tipHTML(o,tint,r,ratio);
 g.style.left=x+'px';dt.style.left=x+'px';dt.style.top=Math.max(G.top,G.H-G.yh(o.gap))+'px';dt.style.borderColor=tint;
 c.style.display=g.style.display=dt.style.display='block'}
function gcFade(){clearTimeout(G.hide);const c=document.getElementById('gcc');c.classList.remove('fade');if(G.sel==null)return;
 G.hide=setTimeout(()=>{c.classList.add('fade');G.hide=setTimeout(()=>{G.sel=null;c.classList.remove('fade');gcCard()},300)},1500)}
function gcStop(){cancelAnimationFrame(G.raf);G.raf=null}
function bindChart(v){let T=null;
 const px=e=>e.clientX-v.getBoundingClientRect().left;
 const loop=()=>{const now=performance.now(),dt=Math.min(40,now-G.last);G.last=now;
  if(T&&T.kind=='scrub'){const way=T.x<28?-1:T.x>G.W-28?1:0;if(way){G.off+=way*Math.max(4,G.step*1.2)/16*dt;G.sel=gcIdx(T.x);gcPlace()}G.raf=requestAnimationFrame(loop);return}
  if(G.vel){G.off-=G.vel*dt;G.vel*=Math.pow(.994,dt);if(Math.abs(G.vel)<.02||G.off<=0||G.off>=G.max)G.vel=0;gcPlace();if(G.vel){G.raf=requestAnimationFrame(loop);return}}
  G.raf=null};
 const run=()=>{if(!G.raf){G.last=performance.now();G.raf=requestAnimationFrame(loop)}};
 v.addEventListener('wheel',e=>{const x=e.shiftKey&&!e.deltaX?e.deltaY:e.deltaX;if(Math.abs(x)<=Math.abs(e.shiftKey?0:e.deltaY))return;e.preventDefault();gcStop();G.vel=0;G.off+=x;G.sel=null;gcPlace()},{passive:false});
 v.addEventListener('pointerdown',e=>{if(e.button)return;gcStop();G.vel=0;clearTimeout(G.hide);document.getElementById('gcc').classList.remove('fade');
  T={x0:px(e),x:px(e),t0:performance.now(),off0:G.off,kind:null,hist:[[performance.now(),px(e)]]};v.setPointerCapture(e.pointerId);
  T.hold=setTimeout(()=>{if(T&&!T.kind){T.kind='scrub';G.sel=gcIdx(T.x);gcCard();run()}},280)});
 v.addEventListener('pointermove',e=>{const x=px(e);
  if(!T){if(e.pointerType=='mouse'){clearTimeout(G.hide);document.getElementById('gcc').classList.remove('fade');G.sel=gcIdx(x);gcCard()}return}
  T.x=x;T.hist.push([performance.now(),x]);if(T.hist.length>6)T.hist.shift();const dx=x-T.x0;
  if(!T.kind){if(Math.abs(dx)<6)return;clearTimeout(T.hold);const ms=performance.now()-T.t0;T.kind=ms<160&&Math.abs(dx)/Math.max(1,ms)>.25?'pan':'scrub';if(T.kind=='scrub')run();v.classList.toggle('drag',T.kind=='pan')}
  if(T.kind=='pan'){G.off=T.off0-dx;gcPlace()}else{G.sel=gcIdx(x);gcCard()}});
 const up=e=>{if(!T)return;clearTimeout(T.hold);v.classList.remove('drag');const t=T;T=null;
  if(!t.kind){const i=gcIdx(t.x);G.sel=G.sel===i&&e.pointerType!='mouse'?null:i;gcCard()}
  else if(t.kind=='pan'){const h=t.hist,a=h[0],b=h[h.length-1],dt=b[0]-a[0];G.vel=dt>0?(b[1]-a[1])/dt:0;run()}
  if(e.pointerType!='mouse'||!v.matches(':hover'))gcFade()};
 v.addEventListener('pointerup',up);v.addEventListener('pointercancel',up);
 v.addEventListener('pointerleave',e=>{if(!T&&e.pointerType=='mouse')gcFade()})}
function cntSheet(kind){const opts=kind=='count'?[100,200,500,1000,0]:[50,100,500,1000],cur=kind=='count'?S.ana.count:S.ana.recs;
 openSheet(`<div class="h2" style="margin-bottom:18px">${kind=='count'?'显示次数':'出现记录条数'}</div><div class="grid" style="grid-template-columns:repeat(${opts.length==4?2:3},minmax(0,1fr));gap:16px 12px">${opts.map(o=>`<span class="key ${o==cur?'t1':''}" style="height:72px;border-radius:20px;flex-direction:row;align-items:center;justify-content:center" data-cnt="${kind}:${o}"><span style="display:inline-flex;align-items:baseline;gap:4px;line-height:1"><b style="font:800 ${o?26:20}px Inter,NotoSC;line-height:1">${o||'全部'}</b>${o?'<span style="font:600 12px NotoSC;opacity:.7;line-height:1">次</span>':''}</span></span>`).join('')}</div>`)}
/* ========== 加载 / 空 / 失败 ========== */
const SIC={empty:SV('<path d="M4 13h4l2 3h4l2-3h4"/><path d="M5.5 6.5 4 13v5a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5l-1.5-6.5A2 2 0 0 0 16.6 5H7.4a2 2 0 0 0-1.9 1.5z"/>',28,1.8),
 err:SV('<path d="M2 8.5a15 15 0 0 1 20 0M5.5 12a10 10 0 0 1 13 0M9 15.5a5 5 0 0 1 6 0"/><path d="m4 4 16 16"/>',28,2)};
const EMPTY={home:'暂无开奖记录',miss:'暂无遗漏数据',cond:'暂无条件',ana:'这个组合还没出现过'};
function stBox(kind,pad){const e=kind=='error';return `<section class="glass stbox" style="padding:${pad}"><div class="stic ${e?'err':''}">${e?SIC.err:SIC.empty}</div><div class="h2" style="font-size:17px">${e?'加载失败':EMPTY[S.page]}</div>${e?`<button class="btn glass" data-act="retry" style="color:var(--blue);margin-top:4px">重试</button>`:''}</section>`}
const skLine=(w,h=10,r=5)=>`<i class="sk" style="display:block;width:${w};height:${h}px;border-radius:${r}px"></i>`;
const skKeys=(n,cols,h,gap,r=16)=>`<div class="grid" style="grid-template-columns:repeat(${cols},minmax(0,1fr));gap:${gap}">${R(n).map(()=>`<div class="skkey" style="height:${h}px;border-radius:${r}px">${skLine('46%',h>90?22:16,6)}${skLine('30%',8,4)}</div>`).join('')}</div>`;
function ST(kind){const s=kind=='ana'&&S.load=='ok'&&ANA&&!ANA.count?'empty':S.load;if(s=='ok')return null;const M=MOB;
 if(s!='loading')return stBox(s,M?'56px 20px':'84px 40px');
 if(kind=='miss')return skKeys(S.missKind=='tail'?10:28,M?4:(S.missKind=='tail'?5:7),M?86:112,M?'16px 10px':'22px 18px',M?14:16);
 if(kind=='cond')return skKeys(M?16:30,M?4:10,M?80:100,M?'16px 10px':'20px 16px',M?14:16);
 if(kind=='home'){const b=M?58:72;return `<section class="glass" style="padding:${M?'16px 18px 18px':'20px 36px 22px'};${M?'':'border-radius:32px'}"><div style="display:flex;justify-content:space-between">${skLine(M?'90px':'120px',M?14:16)}${skLine(M?'80px':'100px',M?14:16)}</div>
  <div style="display:flex;align-items:center;justify-content:space-between;margin:${M?'16px 2px':'14px 120px 18px'}">${R(4).map(()=>`<i class="sk" style="width:${b}px;height:${b}px;border-radius:50%"></i>`).join('<span style="width:14px"></span>')}</div>${skLine('100%',6,3)}</section>
  <section class="glass" style="padding:0 0 ${M?4:10}px;margin-top:${M?20:28}px"><div class="hhead"><span class="h2"${M?'':' style="font-size:20px"'}>开奖历史</span></div>${R(M?6:8).map(k=>`<div style="display:flex;align-items:center;height:${M?60:66}px;margin:0 ${M?14:34}px;${k?'border-top:1px solid var(--line)':''}"><div style="display:flex;flex-direction:column;gap:6px">${skLine(M?'70px':'90px',11)}${skLine(M?'50px':'60px',8)}</div><span style="flex:1"></span><span style="display:flex;gap:${M?5:8}px">${R(4).map(()=>`<i class="sk" style="width:${M?32:44}px;height:${M?32:42}px;border-radius:${M?9:12}px"></i>`).join('')}</span><span style="width:${M?14:60}px"></span><i class="sk" style="width:${M?44:52}px;height:${M?28:30}px;border-radius:9px"></i></div>`).join('')}</section>`}
 if(kind=='ana'){return `<div class="grid" style="grid-template-columns:repeat(${M?2:4},minmax(0,1fr));gap:${M?'16px 12px':'var(--gap)'};margin:${M?'0 0 20px':'6px 0 26px'}">${R(4).map(()=>`<div class="skkey" style="height:${M?96:132}px;border-radius:${M?20:24}px;align-items:flex-start;padding:0 ${M?16:24}px">${skLine('40%',10)}${skLine('60%',M?28:40,8)}</div>`).join('')}</div>
  <section class="glass" style="padding:${M?'14px 16px 14px':'16px 26px 16px'};margin-bottom:${M?'16px':'var(--gap)'}"><span class="h2" style="font-size:16px">遗漏走势</span><div style="display:flex;align-items:flex-end;gap:${M?3:5}px;height:${M?170:196}px;margin-top:12px">${R(M?36:60).map(i=>`<i class="sk" style="flex:1;height:${18+Math.abs(Math.sin(i*1.7))*60}%;border-radius:4px 4px 2px 2px"></i>`).join('')}</div></section>
  <section class="glass" style="padding:${M?'14px 14px 20px':'16px 24px 26px'}"><span class="h2" style="font-size:16px">出现记录</span><div style="margin-top:16px">${skKeys(M?10:15,M?5:15,M?52:58,M?'14px 8px':'16px 10px',12)}</div></section>`}
 return ''}
function retry(){S.load='loading';render(true);W28.retry()}
/* ========== 开奖卡（照 App 的节奏） ==========
   倒计时到 0 → 「开奖中」：跳动蓝点、空球、进度条来回流动；
   倒计时到 0 起四个球轮流弹跳，出结果 → 依次高高弹起、翻出号码、落稳（全程约 2 秒，见 DA）；
   然后上一期从上方落进开奖历史，蓝底 1.5 秒内褪掉。维护和延迟时卡片大小不变，里面换成状态说明。 */
const mmss=s=>pad(Math.floor(s/60))+':'+pad(s%60);
const DIC={wrench:SV('<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',M_(18,20),2),clock:SV('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',M_(40,48),2)};
function M_(m,d){return MOB?m:d}
function drawCard(){const d=curDigits(),sum=d[0]+d[1]+d[2],ph=S.phase||'count',drawing=ph!='count',wait=ph=='wait';
 const bs=M_(58,72),opf=M_(18,26),opw=M_(14,24);
 const vals=[...d,sum];
 const balls=vals.map((x,i)=>`<span class="ball${i==3?' hot':''}" style="--s:${bs}px"><span class="bd">${wait?'':x}</span></span>`);
 const face=S.maint>0?`<div class="dface"><div style="display:flex;align-items:center;gap:7px;color:#e8850c">${DIC.wrench}<b style="font:700 ${M_(15,17)}px NotoSC;color:var(--ink)">系统维护中</b></div><div class="num" id="mt" style="font:700 ${M_(52,64)}px Inter;color:var(--blue);margin:${M_(8,10)}px 0 2px;letter-spacing:-.02em">${mmss(S.maint)}</div><div class="cap">${S.until||'--:--'} 恢复开奖</div></div>`
  :S.late?`<div class="dface"><span style="color:#e8850c;display:flex">${DIC.clock}</span><b style="font:700 ${M_(19,22)}px NotoSC;margin-top:12px">开奖结果延迟</b><div class="cap" style="margin-top:8px">第 ${S.issue+1} 期　出结果后自动更新</div></div>`
  :S.offline?`<div class="dface"><span style="color:#e5362c;display:flex">${SIC.err.replace(/width="28" height="28"/,'width="44" height="44"')}</span><b style="font:700 22px NotoSC;margin-top:12px">网络连接失败</b><div class="cap" style="margin-top:8px">正在自动重连，连上后自动更新</div></div>`:'';
 const hide=face?'visibility:hidden':'';
 return `<section class="glass" id="dcard" style="padding:${M_('16px 18px 18px','20px 36px 22px')};${MOB?'':'border-radius:32px;'}overflow:hidden">${face}
  <div style="display:flex;align-items:baseline;${hide}"><span style="font:600 ${M_(14,16)}px NotoSC">第 <span class="num">${wait?S.issue+1:S.issue}</span> 期</span><span style="flex:1"></span>${drawing?`<span style="display:flex;align-items:center;gap:8px;align-self:center"><i class="pdot"></i><b style="font:700 ${M_(15,17)}px NotoSC;color:var(--blue)">开奖中</b></span>`:`<span style="font:600 ${M_(14,16)}px NotoSC">下期 <span class="num" id="cd">${mmss(S.secs)}</span></span>`}</div>
  <div class="balls" style="display:flex;align-items:center;justify-content:space-between;margin:${M_('16px 2px 16px','14px 120px 18px')};${hide}">${balls.slice(0,3).join(`<span class="op" style="font-size:${opf}px;width:${opw}px">+</span>`)}<span class="op" style="font-size:${opf}px;width:${opw}px">=</span>${balls[3]}</div>
  <div class="bar${drawing?' flow':''}" style="${hide}"><b id="cdbar" style="width:${Math.max(0,210-S.secs)/210*100}%"></b></div></section>`}
/* 开奖动画「弹跳落定」：画面只由时间算出来（w = 开始等结果后的秒数，r = 结果到了以后的秒数，没到是 -1）。
   首页中途重画，会从同一时刻接着动，不会从头再播；等多久都一直弹，结果到了才落稳。 */
const DA={on:false,w0:0,r0:0,prev:null,raf:0,END:2,T:.5,HOPS:[[.56,48],[.3,15],[.17,4]]};
const noMotion=()=>matchMedia('(prefers-reduced-motion: reduce)').matches;
const full=d=>[...d,d[0]+d[1]+d[2]];
function drawStart(prev){DA.on=true;DA.w0=performance.now();DA.r0=0;DA.prev=full(prev)}
function drawResult(prev){if(!DA.on)drawStart(prev);DA.r0=performance.now()}
function drawStop(){DA.on=false;cancelAnimationFrame(DA.raf);DA.raf=0}
function drawFrame(balls,vals,w,r){const cl=(x,a=0,b=1)=>Math.min(b,Math.max(a,x)),arc=u=>4*u*(1-u),near=(u,k)=>Math.max(0,1-u/k),T=DA.T;
 balls.forEach((b,i)=>{const off=i*.12,t=w-off,d=b.firstElementChild,sh=b._sh;let y=0,sq=0,rot=0,txt=DA.prev[i],op=1;
  if(r<0){op=1-cl(w/.2);if(t>0){const u=t%T/T,g=cl(t/.4+.3);y=30*g*arc(u);sq=(near(u,.12)+near(1-u,.12))*.5*g}}
  else{/* 在结果到了以后的下一次着地时起跳；刚开始等就到了的，直接起跳 */
   const w0=w-r,n=w0<.05?0:Math.max(0,Math.ceil((w0+i*.13-off)/T)),z=w-(n*T+off);
   if(z<0){if(t>0){const u=t%T/T;y=30*arc(u);sq=(near(u,.12)+near(1-u,.12))*.5}op=n?1-cl(w/.2):1}
   else{let a=z,k=0;while(k<3&&a>=DA.HOPS[k][0])a-=DA.HOPS[k++][0];
    if(k<3){const u=a/DA.HOPS[k][0];y=DA.HOPS[k][1]*arc(u);sq=near(u,.14)*(k?1-k*.35:.6)+(k<2?near(1-u,.08)*(k?.4:1):0)}
    const e=cl(z/.6);rot=(1-e*e*(3-2*e))*-360;txt=vals[i];op=cl((z-.1)/.15)}}
  if(d.textContent!=txt)d.textContent=txt;d.style.opacity=op;d.style.transform=`rotate(${rot}deg)`;
  b.style.transform=`translateY(${-y}px) scale(${1+sq*.13},${1-sq*.15})`;
  sh.style.transform=`scale(${1-y/110})`;sh.style.opacity=cl(w/.2)*(r<0?1:1-cl((r-1.6)/.35))*(.9-y/95)})}
/* 每次重画后调用：把动画接到新画出来的球上 */
function drawSetup(){cancelAnimationFrame(DA.raf);DA.raf=0;const ph=S.phase;
 if(ph!='wait'&&ph!='roll'){DA.on=false;return}
 const row=document.querySelector('#dcard .balls');if(!row||noMotion())return;
 if(ph=='wait'&&!DA.on)drawStart(curDigits());if(!DA.on)return;
 const balls=[...row.querySelectorAll('.ball')],vals=full(curDigits());
 balls.forEach(b=>{const h=document.createElement('i');h.className='bsh';h.style.left=b.offsetLeft+b.offsetWidth/2+'px';row.prepend(h);b._sh=h});
 document.getElementById('cdbar').style.animationDelay=(DA.w0-performance.now())/1000+'s';
 const run=()=>{const now=performance.now();drawFrame(balls,vals,(now-DA.w0)/1000,DA.r0?(now-DA.r0)/1000:-1);DA.raf=row.isConnected?requestAnimationFrame(run):0};run()}
const rh=()=>{if(S.page=='home')render(true)};
/* ========== 弹层 ========== */
const layer=document.getElementById('layer');
const openSheet=h=>{layer.innerHTML=`<div class="mask" data-close="1"><div class="sheet">${h}</div></div>`};
const closeSheet=()=>layer.innerHTML='';
/* 在弹窗里按下、拖到外面松手不算点了外面 */
let DOWN=null;addEventListener('pointerdown',e=>{DOWN=e.target},true);
/* 弹窗开着时，滚轮只滚弹窗里能滚的部分，不带动后面的页面 */
addEventListener('wheel',e=>{const box=document.getElementById('acct')||layer.firstElementChild;if(!box||e.ctrlKey)return;
 for(let el=e.target;el&&box.contains(el);el=el.parentElement){if(el.scrollHeight>el.clientHeight+1&&/auto|scroll/.test(getComputedStyle(el).overflowY)&&(e.deltaY<0?el.scrollTop>0:el.scrollTop+el.clientHeight<el.scrollHeight-1))return}
 e.preventDefault()},{passive:false});
function recSheet(i){const o=ANA.occ[i];if(o.seq!=null&&!W28.timeOf(o.issue)){const D=ANA,here=()=>ANA.key===D.key&&layer.querySelector('[data-recsheet="'+i+'"]');needTimes('rec',[o.issue],()=>here()&&!W28.timeOf(o.issue),()=>{if(here())recSheet(i)})}const t=tierP(o.p),nums=S.ana.tail!=null?'尾'+Math.floor(S.ana.tail/10)+' 尾'+S.ana.tail%10:S.ana.nums.map(pad).join(' ');
 openSheet(`<div data-recsheet="${i}" style="display:flex;align-items:center;gap:16px;margin-bottom:18px"><div class="key l t${t}" style="width:84px;height:84px;font:800 22px Inter;border-radius:20px">${o.p}%</div><div><div style="font:800 22px NotoSC">${o.seq?'第 '+o.seq+' 次':'当前'}</div><div class="cap">${o.seq?'出现记录':'还没开出'}</div></div></div>
 <div style="border-radius:18px;background:var(--panel)">${[['序号',o.seq||'当前'],['出现时间',o.seq?fmt(o):'还没开出'],['内容',nums],['间隔',o.gap+' 期'],['间隔 ÷ 赔率',`<span style="color:${t?`var(--c${t})`:'inherit'}">${o.p}%</span>`]].map(r=>`<div class="row"><span class="cap">${r[0]}</span><span style="flex:1"></span><b style="font:700 14.5px Inter,NotoSC">${r[1]}</b></div>`).join('')}
 <div class="row" style="height:62px"><span class="cap">下一期和值</span><span style="flex:1"></span>${o.next!=null?`<span class="key s t1" style="width:44px;height:40px;font:800 17px Inter" data-ana="${o.next}">${pad(o.next)}</span>`:'<b style="font:700 14px NotoSC;color:var(--blue)">还没开奖</b>'}</div></div>`)}
function padSheet(slot){openSheet(`<div style="display:flex;align-items:center;margin-bottom:16px"><span class="h2">选第 ${slot+1} 个号码</span><span style="flex:1"></span><span class="cap">当前 ${pad(S.ana.nums[slot])}</span></div>
 <div class="grid" style="grid-template-columns:repeat(7,1fr);gap:14px 10px">${R(28).map(i=>`<span class="key s ${S.ana.nums[slot]==i?'t1':''}" style="height:44px;font:800 16px Inter" data-setnum="${slot}:${i}">${pad(i)}</span>`).join('')}</div>`)}
/* 筛选弹窗：四个标签 + 两个滚轮（App 同款） */
const stepsOf=(a,b,s)=>{const o=[];for(let v=a;v<=b+1e-9;v+=s)o.push(Math.round(v*100)/100);return o};
const MULT=stepsOf(0,10,.5),ODDS=[...stepsOf(100,900,100),...stepsOf(1000,20000,500)];
const trim=v=>String(Math.round(v*100)/100);
const WK={m:{txt:v=>v==null?'不限':trim(v),hint:'倍数，最多两位小数'},o:{txt:v=>v==null?'不限':trim(v),hint:'100～20000 的整数'},k:{txt:v=>trim(v)+' 倍',hint:'大于 0 的倍数'},p:{txt:v=>v==null?'不限':trim(v)+'%',hint:'30～100'}};
let FD=null;
function fSpec(side){const lo=side==0,f=FD,tab=FD._tab;
 if(tab==0)return {title:lo?'最小倍数':'最大倍数',k:'m',vals:lo?MULT:[null,...MULT],get:()=>lo?f.curLo:f.curHi,set:v=>{if(lo)f.curLo=v??0;else f.curHi=v}};
 if(tab==1)return {title:lo?'最小倍数':'最大倍数',k:'m',vals:lo?MULT:[null,...MULT],get:()=>lo?f.lastLo:f.lastHi,set:v=>{if(lo)f.lastLo=v??0;else f.lastHi=v}};
 if(tab==2)return {title:lo?'最小赔率':'最大赔率',k:'o',vals:lo?ODDS:[null,...ODDS],get:()=>lo?f.oddLo:f.oddHi,set:v=>{if(lo)f.oddLo=v??100;else f.oddHi=v}};
 return lo?{title:'统计倍数',k:'k',vals:stepsOf(.1,10,.1),get:()=>f.shareK,set:v=>{f.shareK=v??2.5}}:{title:'最低占比',k:'p',vals:[null,...stepsOf(30,100,1)],get:()=>f.shareP,set:v=>{f.shareP=v}}}
function keepOrder(side){const f=FD;for(const [a,b] of [['curLo','curHi'],['lastLo','lastHi'],['oddLo','oddHi']]){if(f[b]!=null&&f[a]>f[b]){if(side==0)f[b]=f[a];else f[a]=f[b]}}}
function fCount(){if(!filtered()){const keep=S.filter;S.filter=F0();const l=condList();S.filter=keep;return l.length}const L0=(()=>{const keep=S.filter;S.filter=F0();const l=condList();S.filter=keep;return l})();return L0.filter(c=>passes(c,FD)).length}
const TABN=['当前倍数','上次倍数','实际赔率','出现占比'];
const TABHINT=['当前遗漏 ÷ 实际平均间隔','上一次开出时的倍数','赔率 100～20000','统计倍数以内开出的比例'];
function wheelHTML(side){const s=fSpec(side);let vals=s.vals.slice();const cur=s.get();if(!vals.some(v=>v===cur)){vals.push(cur);vals.sort((a,b)=>(a??-1)-(b??-1))}
 return `<div class="fw"><div class="cap" style="font-size:12px;margin-bottom:8px;text-align:center">${s.title}</div><div class="fw-box"><div class="fw-sel"></div><div class="fw-list" data-side="${side}">${vals.map(v=>`<div class="fw-i${v===cur?' on':''}" data-v="${v==null?'':v}">${WK[s.k].txt(v)}</div>`).join('')}</div></div></div>`}
function filterSheet(){FD=JSON.parse(JSON.stringify(S.filter));FD._tab=S.filterTab||0;drawFilter()}
function drawFilter(){const n=fCount();
 openSheet(`<div style="display:flex;align-items:center;margin-bottom:18px"><span class="h2">筛选条件</span></div>
 <div style="display:flex;gap:8px;padding:5px;border-radius:999px;background:var(--kbd)">${TABN.map((x,i)=>`<button class="ftab ${i==FD._tab?'on':''}" data-ftab="${i}">${x}${fSet(FD,i)?'<i></i>':''}</button>`).join('')}</div>
 <div style="display:flex;gap:12px;margin-top:8px;align-items:center">${wheelHTML(0)}<span style="font:600 18px Inter;color:var(--faint);margin-top:24px">${FD._tab==3?'':'~'}</span>${wheelHTML(1)}</div>
 <div style="display:flex;gap:12px;margin-top:20px"><button class="fbtn g" data-act="freset">重置</button><button class="fbtn p" data-act="fapply" id="fcount">查看 ${n} 个条件</button></div>`);
 layer.querySelector('.sheet').style.width='520px';
 layer.querySelectorAll('.fw-list').forEach(el=>{const on=el.querySelector('.on');el.scrollTop=fwTop(el,on);
  el.addEventListener('scroll',()=>{clearTimeout(el._tm);el._tm=setTimeout(()=>settle(el),120);if(!el._goal)mark(el)},{passive:true});
  el.addEventListener('pointerdown',()=>{el._goal=null});
  el.addEventListener('wheel',e=>fwWheel(el,e),{passive:false})})}
/* 滚轮：鼠标滚一格走一个数；触控板连续滑动按距离走，最快每 80 毫秒一个数，不跟着惯性一路冲到底 */
const fwTop=(el,i)=>i.offsetTop-el.clientHeight/2+i.offsetHeight/2;
const fwVal=i=>i.dataset.v===''?null:+i.dataset.v;
function fwMove(el,i){el._goal=i;el.querySelectorAll('.fw-i.on').forEach(x=>x!==i&&x.classList.remove('on'));i.classList.add('on');el.scrollTo({top:fwTop(el,i),behavior:'smooth'})}
function fwWheel(el,e){if(e.ctrlKey)return;e.preventDefault();const d=e.deltaY*(e.deltaMode==1?20:e.deltaMode==2?190:1);if(!d)return;
 const now=performance.now(),dir=d>0?1:-1,fresh=now-(el._wt||0)>150||dir!==el._wd;el._wt=now;el._wd=dir;el._wa=fresh?0:(el._wa||0)+Math.abs(d);
 if(!fresh&&(el._wa<40||now-el._ws<80))return;el._wa=0;el._ws=now;
 const items=[...el.children],cur=el._goal||mark(el),next=items[items.indexOf(cur)+dir];if(next)fwPick(el,next)}
function fwPick(el,item){fwMove(el,item);fwSet(el,fwVal(item))}
/* 还在滚动时就点「查看」或换标签：先把停在中间的数字算进去 */
function fwFlush(){layer.querySelectorAll('.fw-list').forEach(el=>{clearTimeout(el._tm);settle(el)})}
function mark(el){const mid=el.scrollTop+el.clientHeight/2;let best=null,bd=1e9;el.querySelectorAll('.fw-i').forEach(i=>{const d=Math.abs(i.offsetTop+i.offsetHeight/2-mid);if(d<bd){bd=d;best=i}});el.querySelectorAll('.fw-i.on').forEach(i=>i!==best&&i.classList.remove('on'));best.classList.add('on');return best}
function settle(el){if(!el.isConnected)return;const item=el._goal||mark(el);el._goal=null;fwSet(el,fwVal(item))}
function fwSet(el,v){const side=+el.dataset.side,s=fSpec(side);if(s.get()===v)return;s.set(v);keepOrder(side);
 const other=layer.querySelector(`.fw-list[data-side="${1-side}"]`),ov=fSpec(1-side).get(),want=[...other.children].find(i=>fwVal(i)===ov);
 if(!want)return drawFilter();if((other._goal||other.querySelector('.on'))!==want)fwMove(other,want);
 document.getElementById('fcount').textContent=`查看 ${fCount()} 个条件`;layer.querySelectorAll('.ftab').forEach((b,i)=>{b.innerHTML=TABN[i]+(fSet(FD,i)?'<i></i>':'')})}
function typeIn(item){const el=item.parentNode,side=+el.dataset.side,s=fSpec(side);const box=el.parentNode;const inp=document.createElement('input');inp.className='fw-input';inp.value=s.get()==null?'':trim(s.get());inp.placeholder='不限';box.appendChild(inp);inp.focus();inp.select();
 const done=ok=>{if(inp._done||!inp.isConnected)return;inp._done=1;const raw=inp.value.replace(/[%倍,， ]/g,'');inp.remove();if(!ok)return;let v=null;
  if(raw!==''&&raw!=='不限'){if(!/^\d+(\.\d{1,2})?$/.test(raw))return toast('请输入'+WK[s.k].hint);v=+raw;
   if(s.k=='o'&&(v<100||v>20000||v%1))return toast('请输入'+WK.o.hint);if(s.k=='p'&&(v<30||v>100))return toast('请输入'+WK.p.hint);if(s.k=='k'&&v<=0)return toast('请输入'+WK.k.hint)}
  else if(s.k=='k')return;
  s.set(v);keepOrder(side);drawFilter()};
 inp.addEventListener('keydown',e=>{if(e.key=='Enter')done(true);if(e.key=='Escape'){e.stopPropagation();done(false)}});inp.addEventListener('blur',()=>done(true))}

/* ========== 登录（定稿 1a：居中玻璃卡；注册暂不开放，下面注册分支保留备用） ========== */
const AU={user:'',pw:'',pw2:'',cap:'',agree:true,remember:true,showPw:false,err:{},q:null};
function newCaptcha(){AU.q=null;AU.cap='';if(AU.qBusy)return;AU.qBusy=1;
 W28.captcha().then(r=>{AU.q=r}).catch(e=>{AU.q=null;if(e.status==429)AU.fail=e.message}).finally(()=>{AU.qBusy=0;if(S.page!='login')return;const b=document.querySelector('#auform .capt');if(b&&!AU.fail)b.innerHTML=capImg();else render(true)})}
const capImg=()=>AU.q?`<img src="${AU.q.image}" alt="验证码">`:'…';
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const AIC={user:SV('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),lock:SV('<rect x="4" y="10" width="16" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>'),
 shield:SV('<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z"/><path d="m9 12 2 2 4-4"/>'),eye:SV('<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'),check:SV('<path d="m5 12 5 5 9-10"/>',14,3)};
const pwLevel=p=>!p?0:p.length<8?1:(/[a-zA-Z]/.test(p)&&/\d/.test(p)?(p.length>=12||/[^a-zA-Z\d]/.test(p)?3:2):1);
function authField(id,ic,ph,type,extra=''){const e=AU.err[id];return `<div><label class="fld ${e?'err':''}">${ic}<input id="au-${id}" type="${type}" placeholder="${ph}" value="${esc(AU[id])}" autocomplete="off">${extra}</label>${e?`<div class="${e[0]=='✓'?'ok-t':'err-t'}">${e}</div>`:''}</div>`}
function pageAuth(mode){const L=mode=='login';if(!AU.q&&!AU.qBusy)setTimeout(newCaptcha);const lv=pwLevel(AU.pw);
 const eye=`<button type="button" class="eye" data-act="au-eye" aria-label="显示密码">${AIC.eye}</button>`,cap=`<button type="button" class="capt" data-act="au-q" title="点一下换一张">${capImg()}</button>`;
 return `<div class="authwrap"><a class="authlogo" href="#home"><span class="mark">28</span>无忧28</a>
 <section class="glass authcard"><div style="display:flex;flex-direction:column;align-items:center;gap:10px;margin-bottom:24px"><span class="mark" style="width:64px;height:64px;border-radius:18px;font:800 24px/64px Inter">28</span><div style="font:800 26px NotoSC">${L?'欢迎回来':'创建账号'}</div></div>
 ${AU.fail?`<div class="aubanner">${SIC.err.replace(/width="28" height="28"/,'width="18" height="18"')}${esc(AU.fail)}</div>`:''}<form id="auform" style="display:flex;flex-direction:column;gap:14px" novalidate>
 ${L?`${authField('user',AIC.user,'账号','text')}${authField('pw',AIC.lock,'密码',AU.showPw?'text':'password',eye)}${authField('cap',AIC.shield,'验证码：算出右边的结果','text',cap)}
  <div style="display:flex;align-items:center;font:500 13.5px NotoSC;color:var(--ink2);padding:2px 4px"><button type="button" class="chk ${AU.remember?'':'off'}" data-act="au-rem">${AIC.check}</button><span style="margin-left:8px">记住登录状态（7 天）</span><span style="flex:1"></span><button type="button" class="lnk" data-act="au-forgot">忘记密码？</button></div>
  <button class="cta" type="submit" style="margin-top:6px">登录</button>
  <div style="text-align:center;font:500 13.5px NotoSC;color:var(--ink2)">有邀请码？<button type="button" class="lnk" data-act="au-reg">注册账号</button></div>
`
 :''}
 </form></section></div>`}
function authSubmit(){const e={},u=AU.user.trim();
 if(!u)e.user='请输入账号';if(!AU.pw)e.pw='请输入密码';
 if(AU.cap.trim()==='')e.cap='请输入验证码';else if(!AU.q)e.cap='验证码还没加载出来，点右边换一张';
 AU.err=e;AU.fail=false;if(Object.keys(e).length)return render(true);
 const btn=document.querySelector('.cta');btn.classList.add('busy');btn.innerHTML='<i class="spin"></i>登录中';
 W28.login(u,AU.pw,AU.remember,AU.q.id,AU.cap.trim()).then(user=>{Object.assign(AU,{pw:'',cap:'',err:{},q:null,fail:false});signedIn(user);location.hash='home';render();setTimeout(()=>toast('登录成功'),50)})
  .catch(err=>{if(err.status==401)AU.err={pw:err.message};else if(err.status==400&&/验证码/.test(err.message))AU.err={cap:err.message+'，已换一张'};
   else AU.fail=err.status==0?'登录失败，请检查网络后重试':err.message;newCaptcha();render(true)})}
function bindAuth(){const f=document.getElementById('auform');if(!f)return;f.onsubmit=e=>{e.preventDefault();authSubmit()};
 f.querySelectorAll('input').forEach(i=>i.addEventListener('input',()=>{const k=i.id.slice(3);AU[k]=i.value;if(AU.err[k]){delete AU.err[k];i.closest('.fld').classList.remove('err');const n=i.closest('.fld').nextElementSibling;if(n&&/err-t/.test(n.className))n.remove()}
  if(k=='pw'&&S.page=='register'){const lv=pwLevel(i.value);f.querySelectorAll('.pwbar i').forEach((b,j)=>b.style.background=lv>j?['','#e5362c','#f08a00','#18a058'][lv]:'');document.getElementById('pwtip').textContent=`密码强度：${['未填写','弱','中','强'][lv]}　8 位以上，字母加数字`}}))}
function meMenu(el){const old=document.getElementById('memenu');if(old)return old.remove();const r=el.getBoundingClientRect();const d=document.createElement('div');d.id='memenu';d.className='memenu';d.style.top=(r.bottom+10)+'px';if(r.left<innerWidth/2)d.style.left=r.left+'px';else d.style.right=(innerWidth-r.right)+'px';
 d.innerHTML=`<div style="padding:10px 14px 8px"><div style="font:700 14px Inter,NotoSC">${esc(S.user||'无忧')}</div><div class="cap" style="font-size:12px">收藏 ${S.fav.length} 个</div></div><button data-act="logout" style="border-top:1px solid var(--line);border-radius:0 0 12px 12px">退出登录</button>`;document.body.appendChild(d)}

/* ========== 消息页 ==========
   收藏开奖：收藏的组合开出（和 App 一样用开奖历史在本地算，看最近 480 期）。
   打开消息页时，之前的算已读；「全部删除」记下当时的期号，之前的不再显示（都存在这台电脑的浏览器里）。
   系统通知：服务器还没有通知接口，先显示空状态。 */
const MSV=d=>`<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
const MIC={wrench:MSV('<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94z"/>'),clock:MSV('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),star:MSV('<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/>'),shield:MSV('<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z"/><path d="m9 12 2 2 4-4"/>'),bell:MSV('<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>'),trash:MSV('<path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/>'),check:MSV('<path d="M4 12.5 9 17.5 20 6.5"/>'),chev:'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 6 6 6-6 6"/></svg>'};
const favCap=k=>k[0]=='t'?`尾${pad(+k.slice(1))}`:k.split('-').map(x=>pad(+x)).join(' ');
const favKind=k=>k[0]=='t'?'尾数':['','一串','二串','三串'][k.split('-').length];
const MEMPTY=t=>`<section class="glass" style="padding:80px 20px;text-align:center"><div style="display:inline-flex;width:64px;height:64px;border-radius:20px;align-items:center;justify-content:center;background:var(--kbd);color:var(--faint)">${MIC.bell}</div><div class="cap" style="margin-top:16px;font-size:14px">${t}</div></section>`;
function favTier(k){if(k[0]=='t'){const c=TAILS[+k.slice(1)];return c?tierM(c.m):0}if(!k.includes('-')){const x=MISS[+k];return x?tierP(x.p):0}const c=W28.condition(k);return c?tierM(c.m):0}
function msgItems(){const cut=+lsGet('wy28msgcut',0);return bellItems().filter(h=>h.issue>cut)}
function msgEnter(){S.msgSeen=+lsGet('wy28seen',0);if(W28.n)lsSet('wy28seen',W28.n)}
const mfmt=s=>{if(!s)return '…';const [d,t]=s.split(' '),hm=t.slice(0,5);if(d==W28.beijingDay(0))return hm;const [,m,dd]=d.split('-');return (+m)+'月'+(+dd)+'日 '+hm};
function pageMsg(){const sys=S.msgKind=='sys',all=sys?[]:msgItems();
 const top=`<div class="toolbar glass bar1" style="display:grid;grid-template-columns:1fr auto 1fr"><span></span><div class="pills glass"><button data-mk="fav" class="${sys?'':'on'}">收藏开奖</button><button data-mk="sys" class="${sys?'on':''}">系统通知</button></div><span style="display:flex;justify-content:flex-end"><button class="btn glass" data-mx="delall" ${all.length?'':'style="opacity:.45;pointer-events:none"'}>${MIC.trash}全部删除</button></span></div>`;
 if(sys)return `<div class="wrap">${top}${MEMPTY('没有系统通知')}</div>`;
 if(!all.length)return `<div class="wrap">${top}${MEMPTY(S.fav.length?'没有消息。收藏的号码开出时会在这里提醒':'还没有收藏。在分析页点「收藏」，开出时会在这里提醒')}</div>`;
 const N=Math.ceil(all.length/20),P=Math.min(S.mpg||1,N),L=all.slice((P-1)*20,P*20);
 const want=L.map(m=>m.issue).filter(i=>!W28.timeOf(i));if(want.length)needTimes('msg',want,()=>S.page=='msg'&&want.some(i=>!W28.timeOf(i)),()=>{if(S.page=='msg')render(true)});
 return `<div class="wrap">${top}<section class="glass" style="padding:6px 0">${L.map(m=>`<div class="mrow" data-mgo="${m.key}" style="cursor:pointer">${m.issue>(S.msgSeen||0)?'<i class="mdot"></i>':''}<span class="key s mcap t${favTier(m.key)}">${favCap(m.key)}</span><div style="flex:1;min-width:0"><div class="mt">收藏的${favKind(m.key)}开出了</div><div class="md">第 ${m.issue} 期</div></div><span class="mtm">${mfmt(W28.timeOf(m.issue))}</span></div>`).join('')}</section>${N>1?pager(N,P,'m'):''}</div>`}
/* ========== 我的页 ==========
   账号、会员到期：/api/session；昵称：/api/account、/api/account/profile；
   改密码：/api/settings/password；邀请码、用户管理只有管理员能看（/api/admin/*）。 */
const ME={profile:null,inv:null,newCode:'',busy:false};
const isAdmin=()=>W28.user&&W28.user.role=='admin';
function meLoad(){if(!S.user)return;
 W28.session().then(u=>{if(u&&S.page=='me')render(true)}).catch(()=>{});       // 会员刚开通、续费时，进来就能看到
 W28.api('/api/account').then(r=>{ME.profile=r.profile;if(S.page=='me')render(true)}).catch(()=>{});
 if(isAdmin())W28.api('/api/admin/invitations').then(r=>{ME.inv=r.items;if(S.page=='me')render(true)}).catch(()=>{})}
const ymd=t=>{const d=new Date(t*1000+8*3600000);return d.getUTCFullYear()+'年'+(d.getUTCMonth()+1)+'月'+d.getUTCDate()+'日'};
const md=t=>{const d=new Date(t*1000+8*3600000);return (d.getUTCMonth()+1)+'月'+d.getUTCDate()+'日'};
function invRows(){const now=Date.now()/1000;return (ME.inv||[]).map(v=>{const used=!!v.used_by,dead=!used&&v.expires<=now;
 return {c:'#'+v.id,s:used?'已使用':dead?'已过期':'未使用',d:used?v.used_by+' 注册':dead?md(v.expires)+' 过期':'还剩 '+Math.max(1,Math.ceil((v.expires-now)/86400))+' 天'}})}
function pageMe(){const u=W28.user||{},nick=ME.profile?.nickname||S.user||'',now=Date.now()/1000,vip=u.vip_expires>now,days=vip?Math.ceil((u.vip_expires-now)/86400):0,admin=isAdmin();
 const row=(a,b,act,extra='')=>`<div class="row mrw" ${act?`data-mx="${act}" style="cursor:pointer"`:''}><span class="mk">${a}</span><span style="flex:1"></span>${b}${act?'<span class="mgo">'+MIC.chev+'</span>':''}${extra}</div>`;
 const inv=invRows(),invited=(ME.inv||[]).filter(v=>v.used_by).length;
 const joined=u.created?Math.max(1,Math.ceil((now-u.created)/86400)):0;
 const stats=[['收藏',S.fav.length,'个','fav'],vip&&!admin?['会员剩余',days,'天','']:['已注册',joined,'天','']].concat(admin?[['已邀请',invited,'人','']]:[]);
 return `<div class="wrap">
 <section class="glass mhero"><span class="av" style="width:76px;height:76px;flex:none"></span><div style="flex:1;min-width:0"><div style="display:flex;align-items:center;gap:10px"><b style="font:800 24px Inter,NotoSC">${esc(nick)}</b>${admin?'<span class="vipb">管理员</span>':vip?'<span class="vipb">会员</span>':''}</div><div class="cap" style="margin-top:6px;font-size:14px">账号 ${esc(u.username||S.user||'')}　${admin?'管理员账号':vip?'会员到期 '+ymd(u.vip_expires):''}</div></div></section>
 <div class="grid" style="grid-template-columns:repeat(${stats.length},1fr);gap:16px;margin:0 0 24px">${stats.map(x=>`<div class="key mstat" ${x[3]?'data-mx="favs" style="cursor:pointer"':''}><div class="k1">${x[1]}<small>${x[2]}</small></div><div class="k2">${x[0]}</div></div>`).join('')}</div>
 <div class="mh">账号安全</div><section class="glass mbox">${row('昵称',`<b class="mv">${esc(nick)}</b>`,'nick')}${row('登录密码','<b class="mv">修改</b>','pwd')}</section>
 ${admin?`<div class="mh" style="display:flex;align-items:center">邀请码<span style="flex:1"></span><button class="btn glass" data-mx="geninv" style="height:34px;font-size:12.5px">生成邀请码</button></div><section class="glass mbox">${ME.newCode?`<div class="row mrw"><b class="mcode" style="width:auto;letter-spacing:.02em;font-size:14px">${esc(ME.newCode)}</b><span class="mst on" style="margin-left:12px">新生成</span><span style="flex:1"></span><span class="cap">只显示这一次，请复制保存</span><button class="btn glass" data-mx="copyinv" style="height:32px;font-size:12.5px;margin-left:12px">复制</button></div>`:''}${inv.length?inv.slice(0,8).map(v=>`<div class="row mrw"><b class="mcode">${v.c}</b><span class="mst ${v.s=='未使用'?'on':''}">${v.s}</span><span style="flex:1"></span><span class="cap">${esc(v.d)}</span></div>`).join(''):ME.newCode?'':`<div class="row mrw"><span class="cap">${ME.inv?'还没有邀请码':'加载中…'}</span></div>`}</section>
 <div class="mh">管理</div><section class="glass mbox">${row('用户管理','<b class="mv">打开</b>','users')}</section>`:''}
 <div style="display:flex;justify-content:center;margin:28px 0 8px"><button class="key mbtn" data-act="logout" style="color:#e5362c;width:200px">退出登录</button></div></div>`}
function pwdSheet(err=''){const keep=['cur','pw','pw2'].map(k=>document.getElementById('pf-'+k)?.value||'');openSheet(`<div class="h2" style="margin-bottom:18px">修改密码</div><form id="pwdf" style="display:grid;gap:12px">${[['cur','当前密码'],['pw','新密码（10～64 个字符）'],['pw2','再输一次新密码']].map(p=>`<label class="fld"><input id="pf-${p[0]}" type="password" placeholder="${p[1]}" maxlength="256" autocomplete="off"></label>`).join('')}${err?`<div class="err-t">${esc(err)}</div>`:''}</form><div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:20px"><button class="key mbtn" data-close="1" style="width:auto">取消</button><button class="key t1 mbtn" data-mx="pwdok" style="width:auto">确定</button></div>`);
 ['cur','pw','pw2'].forEach((k,i)=>document.getElementById('pf-'+k).value=keep[i]);sheetInput('pf-'+(/当前/.test(err)||!err?'cur':'pw'),pwdSave)}
/* 弹窗里的输入框：打开就能打字，按回车等于点「确定」 */
function sheetInput(id,ok){const i=document.getElementById(id);i.focus();i.select();layer.querySelectorAll('.sheet input').forEach(x=>x.addEventListener('keydown',e=>{if(e.key=='Enter'&&!e.isComposing){e.preventDefault();ok()}}))}
function nickSheet(err=''){const keep=document.getElementById('nick')?.value;openSheet(`<div class="h2" style="margin-bottom:18px">修改昵称<span class="cap" style="margin-left:10px">最多 8 个字</span></div><label class="fld"><input id="nick" value="${esc(keep??(ME.profile?.nickname||S.user||''))}" maxlength="20"></label>${err?`<div class="err-t">${esc(err)}</div>`:''}<div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:20px"><button class="key mbtn" data-close="1" style="width:auto">取消</button><button class="key t1 mbtn" data-mx="nickok" style="width:auto">确定</button></div>`);sheetInput('nick',nickSave)}
function pwdSave(){const v=k=>document.getElementById('pf-'+k).value,p=v('pw');
 const err=!v('cur')?'请输入当前密码':p.length<10||p.length>64?'新密码需要 10～64 个字符':p!==p.trim()?'密码不能以空格开头或结尾':p!==v('pw2')?'两次输入的新密码不一致':'';
 if(err)return pwdSheet(err);
 W28.api('/api/settings/password',{method:'POST',body:{current_password:v('cur'),new_password:p}}).then(()=>{closeSheet();W28.logout().then(()=>{S.user=null;AU.fail=false;location.hash='login';toast('密码已修改，请重新登录')})}).catch(e=>pwdSheet(e.message))}
function nickSave(){const n=document.getElementById('nick').value.trim();if(!n)return nickSheet('请输入昵称');
 const len=window.Intl&&Intl.Segmenter?[...new Intl.Segmenter('zh').segment(n)].length:[...n].length;if(len>8)return nickSheet(`昵称最多 8 个字，现在是 ${len} 个`);
 W28.api('/api/account/profile',{method:'POST',body:{nickname:n}}).then(r=>{ME.profile=r.profile;closeSheet();render(true);toast('昵称已修改')}).catch(e=>nickSheet(e.message))}
document.addEventListener('click',e=>{const mk=e.target.closest('[data-mk]');if(mk){S.msgKind=mk.dataset.mk;S.mpg=1;return render()}
 const mg=e.target.closest('[data-mgo]');if(mg){const k=mg.dataset.mgo;if(k[0]=='t')return analyse([],+k.slice(1));return analyse(k.split('-').map(Number))}
 const x=e.target.closest('[data-mx]');if(!x)return;const v=x.dataset.mx;
 if(v=='delall'){if(W28.n)lsSet('wy28msgcut',W28.n);S.mpg=1;render(true);return toast('已全部删除')}
 if(v=='pwd')return pwdSheet();if(v=='nick')return nickSheet();
 if(v=='pwdok')return pwdSave();if(v=='nickok')return nickSave();
 if(v=='geninv'){if(ME.busy)return;ME.busy=true;return W28.api('/api/admin/invitations',{method:'POST'}).then(r=>{ME.newCode=r.code;toast('邀请码已生成');meLoad()}).catch(e=>toast(e.message)).finally(()=>{ME.busy=false;render(true)})}
 if(v=='copyinv'){try{navigator.clipboard.writeText(ME.newCode).then(()=>toast('邀请码已复制'),()=>toast('复制失败，请手动选中复制'))}catch(err){toast('复制失败，请手动选中复制')}return}
 if(v=='users')return W28Account.open('users');if(v=='favs'){S.condKind='fav';return go('cond')}});
function pageEnter(){if(S.page=='msg')msgEnter();if(S.page=='me')meLoad()}
document.addEventListener('click',e=>{const b=e.target.closest('[data-pgk]');if(b){e.stopPropagation();const [k,v]=b.dataset.pgk.split(':');if(k=='c')S.cpg=+v;else if(k=='m')S.mpg=+v;else S.rpg=+v;render(true);const t=document.querySelector(k=='c'?'.kg':k=='m'?'.mrow':'[data-rec]');if(t&&t.getBoundingClientRect().top<0)t.scrollIntoView({block:'center'});return}
 if(e.target.closest('[data-ck],[data-first],[data-act=sort]'))S.cpg=1;if(e.target.closest('[data-cnt],[data-seg]'))S.rpg=1},true);
/* 消息：收藏的组合开出（App 在手机上本地算，这里一样用开奖历史本地算，看最近 480 期） */
function bellItems(){return W28.n&&S.fav.length?W28.hitsSince(S.fav,Math.max(0,W28.n-480)).slice(0,60):[]}
function hasNews(){const h=bellItems()[0];return !!h&&h.issue>+lsGet('wy28seen',0)}
function favName(k){if(k[0]=='t')return '尾'+pad(+k.slice(1));const c=W28.condition(k);return k.includes('-')&&c?c.id:pad(+k)}
function favText(k){return k[0]=='t'?'尾'+Math.floor(+k.slice(1)/10)+' 接 尾'+(+k.slice(1)%10):k.includes('-')?k.split('-').map(x=>pad(+x)).join(' - '):'和值'}
function bellSheet(){const L=bellItems();lsSet('wy28seen',W28.n);document.querySelectorAll('[data-act=bell] .dot').forEach(x=>x.remove());
 openSheet(`<div class="h2" style="margin-bottom:16px">收藏开奖</div>${L.length?`<div style="border-radius:18px;background:var(--panel);max-height:60vh;overflow:auto">${L.map(h=>`<div class="row" data-cond="${h.key}" style="cursor:pointer"><b style="font:700 14.5px Inter,NotoSC">${favName(h.key)}</b><span class="cap" style="margin-left:10px">${favText(h.key)}</span><span style="flex:1"></span><span class="cap" style="font-family:Inter">第 ${h.issue} 期</span></div>`).join('')}</div>`:`<div class="cap">${S.fav.length?'最近 480 期里收藏的组合还没开出':'还没有收藏。在分析页点「收藏」，开出时这里会提醒'}</div>`}`)}
/* ========== 渲染与路由 ========== */
const PAGES={home:pageHome,miss:pageMiss,cond:pageCond,ana:pageAna,msg:pageMsg,me:pageMe,login:()=>pageAuth('login')};

const NAV='top';
const NI={home:'<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 9.5V20h13V9.5"/><path d="M10 20v-5.5h4V20"/>',miss:'<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>',cond:'<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1"/><circle cx="4" cy="12" r="1"/><circle cx="4" cy="18" r="1"/>',ana:'<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>'};
const nic=(k,w=20)=>`<svg width="${w}" height="${w}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${NI[k]}</svg>`;
function sideNav(){const T=[['home','首页'],['miss','遗漏'],['cond','条件'],['ana','分析']];
 return `<header class="tn"><span><a href="#me" class="tn-c glass ${S.page=='me'?'on':''}" title="我的"><span class="av"></span></a></span><nav class="tn-pill glass">${T.map(([k,n])=>`<a href="#${k}" class="${S.page==k?'on':''}">${nic(k,18)}${n}</a>`).join('')}</nav><span style="display:flex;justify-content:flex-end"><a href="#msg" class="tn-c tn-bell glass ${S.page=='msg'?'on':''}" title="消息">${IC.bell||''}${hasNews()?'<i></i>':''}</a></span></header>`}
function render(keepScroll){if(!S.user&&S.page!='login'){S.page='login';history.replaceState(null,'','#login')}const y=scrollY,fo=document.activeElement,fid=fo&&fo.tagName=='INPUT'&&fo.closest('#app')?fo.id:'',fs=fid?[fo.selectionStart,fo.selectionEnd]:null;const auth=S.page=='login';document.getElementById('app').innerHTML=``+(NAV&&!auth?`<div class="lay ${NAV}">${sideNav()}<main>${PAGES[S.page]()}</main></div>`:(auth?'':topbar())+`<main>${PAGES[S.page]()}</main>`);bindAuth();if(fid){const i=document.getElementById(fid);if(i){i.focus({preventScroll:true});try{i.setSelectionRange(...fs)}catch(e){}}}if(S.page=='ana')initChart();drawSetup();if(keepScroll)scrollTo(0,y);
 const q=document.getElementById('q');if(q){q.oninput=e=>{S.condQ=e.target.value.replace(/\D/g,'');S.condShow=60;const pos=e.target.selectionStart;render(true);const nq=document.getElementById('q');nq.focus();nq.setSelectionRange(pos,pos)}}}
/* 浏览器「返回」时回到离开时的位置；点菜单和按钮进来的从顶部开始 */
const POS={};let navAt=0;history.scrollRestoration='manual';
addEventListener('scroll',()=>{POS[S.page]=scrollY},{passive:true});
document.addEventListener('click',e=>{if(e.target.closest('a[href^="#"]'))navAt=performance.now()},true);
function go(p){navAt=performance.now();if(location.hash!='#'+p)location.hash=p;else{S.page=p;render();scrollTo(0,0)}}
addEventListener('resize',()=>{if(S.page=='ana'&&G&&document.getElementById('gcv')&&Math.abs(document.getElementById('gcv').clientWidth-G.W)>2){const s=G.sel;initChart()}});
addEventListener('hashchange',()=>{const p=location.hash.slice(1);if(p=='login'&&p!=S.page){AU.err={};newCaptcha()}S.page=PAGES[p]?p:'home';const y=performance.now()-navAt<500?0:POS[S.page]||0;navAt=0;closeSheet();pageEnter();render();scrollTo(0,y)});
function analyse(nums,tail=null){S.ana.nums=nums;S.ana.tail=tail;go('ana')}
document.addEventListener('click',e=>{hidePeek();if(!e.target.closest('#memenu,[data-act=me]'))document.getElementById('memenu')?.remove();if(e.target.closest('.fw-i')){const it=e.target.closest('.fw-i');if(it.classList.contains('on'))return typeIn(it);return fwPick(it.parentNode,it)}
 const fb=e.target.closest('[data-ftab]');if(fb){fwFlush();FD._tab=+fb.dataset.ftab;S.filterTab=FD._tab;return drawFilter()}
 const el=e.target.closest('[data-go],[data-act],[data-ana],[data-tailmiss],[data-miss],[data-ck],[data-first],[data-cond],[data-seg],[data-pad],[data-setnum],[data-cnt],[data-rec],[data-bar],[data-min],[data-close],[data-hpg],[data-hday]');if(!el)return;const d=el.dataset;
 if(d.close!=null){if(e.target===el&&(DOWN===el||!el.classList.contains('mask')))closeSheet();return}
 if(d.hday!=null){if(H.day!=+d.hday){H.day=+d.hday;homeLoad(true)}return render(true)}
 if(d.go)return go(d.go);
 if(d.ana!=null){closeSheet();return analyse([+d.ana])}
 if(d.tailmiss!=null){S.missTail=+d.tailmiss;return render(true)}
 if(d.miss){S.missKind=d.miss;return render(true)}
 if(d.ck){S.condKind=isNaN(+d.ck)?d.ck:+d.ck;S.condFirst=-1;S.condShow=60;return render(true)}
 if(d.first!=null){S.condFirst=+d.first==S.condFirst?-1:+d.first;S.condShow=60;return render(true)}
 if(d.cond){closeSheet();if(d.cond[0]=='t')return analyse([],+d.cond.slice(1));return analyse(d.cond.split('-').map(Number))}
 if(d.seg!=null){const k=+d.seg;if(k==3)return;const cur=S.ana.tail!=null?[5,22]:S.ana.nums;let nums=cur.slice(0,k+1);while(nums.length<k+1){let x=(nums[nums.length-1]+7)%28;while(nums.includes(x))x=(x+1)%28;nums.push(x)}
   if(k==2&&!findCond(nums)){const c=COND[3].find(c=>c.nums[0]==nums[0]);if(c)nums=c.nums.slice()} if(k==1&&!findCond(nums)){const c=COND[2].find(c=>c.nums[0]==nums[0]);if(c)nums=c.nums.slice()}
   S.ana.tail=null;S.ana.nums=nums;return render(true)}
 if(d.pad!=null)return padSheet(+d.pad);
 if(d.setnum){const [s,v]=d.setnum.split(':').map(Number);S.ana.nums[s]=v;closeSheet();return render(true)}
 if(d.cnt){const [k,v]=d.cnt.split(':');S.ana[k]=+v;lsSet('wy28'+k,v);closeSheet();return render(true)}
 if(d.rec!=null)return recSheet(+d.rec);
 
 if(d.hpg){H.pg=+d.hpg;homeLoad();render(true);const h=document.getElementById('hist');if(h&&h.getBoundingClientRect().top<0)h.scrollIntoView({block:'start'});return}
 switch(d.act){
  case 'homeRetry':homeLoad();return render(true);
  case 'sort':S.condDir=-S.condDir;W28.saveFilter(S.filter,S.condDir);toast(S.condDir<0?'遗漏倍数从高到低':'遗漏倍数从低到高');return render(true);
  case 'filter':return filterSheet();
  case 'retry':return retry();
  case 'cnt-count':return cntSheet('count');case 'cnt-recs':return cntSheet('recs');
  case 'me':return meMenu(el);
  case 'au-reg':return W28Account.register();
  case 'logout':document.getElementById('memenu')?.remove();W28.logout().then(()=>{S.user=null;AU.fail=false;location.hash='login'});return;
  case 'au-q':newCaptcha();return render(true);
  case 'au-eye':AU.showPw=!AU.showPw;return render(true);
  case 'au-rem':AU.remember=!AU.remember;return render(true);
  case 'au-agree':AU.agree=!AU.agree;delete AU.err.agree;return render(true);
  case 'au-forgot':return toast('忘记密码请联系管理员重置');
  case 'freset':{const tab=FD._tab;FD=F0();FD._tab=tab;return drawFilter()}
  case 'fapply':{fwFlush();const f=JSON.parse(JSON.stringify(FD));delete f._tab;S.filter=f;S.condShow=60;closeSheet();W28.saveFilter(S.filter,S.condDir);return render(true)}
  case 'star':{const saved=W28.toggleFav(ANA.key);toast(saved?'已收藏':'已取消收藏');return render(true)}
  case 'toTail':S.condKind='tail';return go('cond');
  case 'dark':S.dark=!S.dark;try{localStorage.setItem('wy28dark',S.dark?'1':'')}catch(e){}document.documentElement.classList.toggle('dark',S.dark);return render(true);case 'help':return helpSheet();case 'bell':return bellSheet()}});
addEventListener('keydown',e=>{if(e.key=='Escape'){closeSheet();document.getElementById('memenu')?.remove();hidePeek();if(document.activeElement)document.activeElement.blur();return}
 const typing=/INPUT|TEXTAREA/.test(document.activeElement?.tagName||'');if(typing||e.metaKey||e.ctrlKey||e.altKey||!S.user||document.getElementById('acct'))return;
 const pages=['home','miss','cond','ana'];
 if(/^[1-4]$/.test(e.key)){e.preventDefault();closeSheet();return go(pages[+e.key-1])}
 if(e.key=='?'){e.preventDefault();return helpSheet()}
 if(false){S.dark=!S.dark;try{localStorage.setItem('wy28dark',S.dark?'1':'')}catch(e){}document.documentElement.classList.toggle('dark',S.dark);return render(true)}
 if(S.page=='ana'&&(e.key=='s'||e.key=='S'))return document.querySelector('[data-act=star]')?.click();
});
function helpSheet(){openSheet(`<div class="h2" style="margin-bottom:16px">键盘快捷键</div><div style="border-radius:18px;background:var(--panel)">${[['1 2 3 4','切到 首页 / 遗漏 / 条件 / 分析'],['S','在分析页收藏 / 取消收藏'],['Esc','关闭弹窗'],['?','打开这张表']].map(r=>`<div class="row"><span>${r[0].split(' ').map(k=>`<kbd>${k}</kbd>`).join(' ')}</span><span style="flex:1"></span><span class="cap" style="color:var(--ink2)">${r[1]}</span></div>`).join('')}</div>`)}
/* 悬停预览：遗漏、条件、首页侧栏的键帽 */
const PEEK=document.createElement('div');PEEK.className='peek';document.body.appendChild(PEEK);let peekT=null,peekEl=null;
function hidePeek(){clearTimeout(peekT);peekEl=null;PEEK.classList.remove('show')}
function showPeek(el){return;const d=el.dataset;let a,title;
 if(d.cond){if(d.cond[0]=='t'){a={nums:[],tail:+d.cond.slice(1)};title='尾'+pad(a.tail)}else{a={nums:d.cond.split('-').map(Number),tail:null};const c=findCond(a.nums);title=(c?c.id+'　':'')+a.nums.map(pad).join(' + ')}}
 else{a={nums:[+d.ana],tail:null};title='和值 '+pad(+d.ana)}
 const D=anaData(a),p=Math.round(D.cur/D.odds*100),t=tierP(p),g=D.occ.slice(-24),pk=Math.max(...g.map(o=>o.gap));
 PEEK.innerHTML=`<div style="display:flex;align-items:baseline;gap:8px"><b style="font:800 15px Inter,NotoSC">${title}</b><span style="flex:1"></span><b style="font:800 15px Inter;color:${t?`var(--c${t})`:'var(--muted)'}">${p}%</b></div>
 <div class="cap" style="font-size:11.5px;margin-top:2px">当前遗漏 <b style="font-family:Inter;color:var(--ink)">${D.cur}</b>　赔率 ${D.odds}　最大 ${D.max}</div>
 <div style="display:flex;align-items:flex-end;gap:2px;height:64px;margin-top:10px;position:relative"><i style="position:absolute;left:0;right:0;bottom:${Math.min(1,D.avg/pk)*64}px;border-top:1px dashed var(--line2)"></i>${g.map(o=>{const tt=tierP(o.p);return `<i style="flex:1;height:${Math.max(2,o.gap/pk*64)}px;border-radius:2px;background:${o.seq==null?'repeating-linear-gradient(135deg,#0a5fe0 0 3px,#3d86f2 3px 6px)':tt?`var(--t${tt})`:'var(--bar0)'}"></i>`}).join('')}</div>
 <div class="cap" style="font-size:11px;margin-top:8px">最近 24 次　点击进入分析</div>`;
 const r=el.getBoundingClientRect(),W=260;let x=r.left+r.width/2-W/2;x=Math.max(12,Math.min(innerWidth-W-12,x));let y=r.bottom+12;if(y+170>innerHeight)y=r.top-170-12;
 PEEK.style.left=x+'px';PEEK.style.top=y+'px';PEEK.classList.add('show')}
document.addEventListener('mouseover',e=>{const el=e.target.closest('.key[data-ana],.key[data-cond],.srow[data-cond]');if(el===peekEl)return;
 if(!el||S.page=='ana'||layer.innerHTML){hidePeek();return}
 hidePeek();peekEl=el;peekT=setTimeout(()=>showPeek(el),280)});
addEventListener('scroll',hidePeek,{passive:true});
/* ========== 数据和倒计时（照 App：Model.updateTime / pollIfNeeded / animateDraw） ========== */
let rollT=0;
function tick(){if(!S.user||S.load!='ok')return;const t=W28.timing(),ph=S.phase=='roll'?'roll':t.waiting?'wait':'count';
 const changed=ph!=S.phase||(t.maint>0)!=(S.maint>0)||t.late!=S.late||t.offline!=S.offline;Object.assign(S,{secs:t.secs,maint:t.maint,late:t.late,offline:t.offline,until:t.until,phase:ph});
 if(S.page!='home')return;if(changed)return rh();
 const c=document.getElementById('cd');if(c){c.textContent=mmss(S.secs);document.getElementById('cdbar').style.width=Math.max(0,210-S.secs)/210*100+'%'}
 const m=document.getElementById('mt');if(m)m.textContent=mmss(S.maint)}
setInterval(tick,1000);
/* 数据更新后重画当前页；正在搜索框里打字或在登录页时先不动 */
function live(){if(!S.user||S.page=='login'||document.activeElement?.id=='q')return;render(true)}
W28.on('state',st=>{S.load=st;if(st=='ok'){refreshData();S.issue=W28.n;tick()}live()});
W28.on('history',()=>{const before=S.issue,prev=(W28.recent.find(x=>x.issue==before)||W28.recent[0]).digits;refreshData();S.issue=W28.n;
 if(before&&S.issue==before+1&&S.page=='home'&&!S.maint&&!noMotion()){
  S.phase='roll';drawResult(prev);rh();clearTimeout(rollT);rollT=setTimeout(()=>{drawStop();S.phase='count';S.landed=S.issue;tick();rh();rollT=setTimeout(()=>{S.landed=null},1600)},DA.END*1000)}
 else{if(S.phase!='roll')S.phase='count';tick();live()}
 homeTop()});
W28.on('fav',()=>live());
W28.on('error',m=>toast(m));
W28.on('signedout',m=>{S.user=null;closeSheet();toast(m||'登录已失效，请重新登录');if(S.page!='login')location.hash='login';else render()});
/* 登录以后：拿收藏和账号上保存的筛选 */
function signedIn(user){S.user=user.username;Object.assign(ME,{profile:null,inv:null,newCode:'',busy:false});setTimeout(pageEnter);W28.syncFavorites();
 W28.loadFilter().then(r=>{if(!r)return;S.filter=r.filter?{...F0(),...r.filter}:F0();S.condDir=r.sort;live()});
 if(!H.date)homeLoad(true)}
S.page=PAGES[location.hash.slice(1)]?location.hash.slice(1):'home';
(async()=>{let u=null;try{u=await W28.session()}catch(e){AU.fail='连不上服务器，请检查网络后刷新'}
 if(u)signedIn(u);render();W28.start()})();
