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
/* ========== 状态 ========== */
const S={page:'home',missKind:'sum',condKind:2,condFirst:-1,condQ:'',condDir:-1,filter:F0(),condShow:60,
  ana:{nums:[5,22],tail:null,count:+lsGet('wy28count',100),recs:+lsGet('wy28recs',20)},user:null,load:'loading',phase:'count',maint:0,late:false,landed:null,get fav(){return W28.fav},secs:0,issue:0,until:null,dark:(()=>{try{return !!localStorage.getItem('wy28dark')}catch(e){return false}})()};
document.documentElement.classList.toggle('dark',S.dark);
/* ========== 小部件 ========== */
const SV=(p,s=18,w=2)=>`<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
const IC={sun:SV('<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',19,1.9),
 bell:SV('<path d="M6 9a6 6 0 1 1 12 0c0 6 2.5 7.5 2.5 7.5h-17S6 15 6 9M10 20a2 2 0 0 0 4 0"/>',19,1.9),
 search:SV('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',17),filter:SV('<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',17),
 sort:SV('<path d="M7 4v16M3 16l4 4 4-4M17 20V4M13 8l4-4 4 4"/>',17),down:SV('<path d="m6 9 6 6 6-6"/>',14,2.2),
 moon:SV('<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',19,1.9),
 star:f=>SV('<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/>',18).replace('fill="none"',`fill="${f?'#f5b400':'none'}"`).replace('stroke="currentColor"',`stroke="${f?'#f5b400':'currentColor'}"`)};
const legend=(u='%')=>`<div class="legend">${[1,2,3].map(t=>`<span><i style="background:var(--t${t})"></i>≥${u=='%'?t+'00%':t+'倍'}</span>`).join('')}</div>`;
const TABS=[['home','首页'],['miss','遗漏'],['cond','条件'],['ana','分析']];
const topbar=()=>`<header class="top"><div class="brand"><span class="av" data-act="me" title="${esc(S.user||'')}" style="width:44px;height:44px;cursor:pointer;box-shadow:inset 0 0 0 2px #fff,0 6px 16px -6px rgba(20,30,60,.35)"></span></div>
 <nav class="seg glass">${TABS.map(t=>`<a href="#${t[0]}" class="${S.page==t[0]?'on':''}">${t[1]}</a>`).join('')}</nav>
 <div class="tools" style="padding:0"><button class="ib glass bellb" data-act="bell" style="position:relative;width:44px;height:44px">${IC.bell}${hasNews()?'<span class="dot"></span>':''}</button></div></header>`;
function toast(t){const d=document.createElement('div');d.className='toast';d.textContent=t;document.body.appendChild(d);setTimeout(()=>d.remove(),1600)}
/* ========== 首页 ========== */
/* 首页开奖历史：/api/public/draws 取今天（北京时间）的开奖，一页 30 期，翻页。
   最新一期在上面的开奖卡里，列表从上一期开始。 */
const HPG=30;
const H={day:0,date:'',items:[],total:null,page:0,done:false,busy:false,err:false,pg:1};
function curDigits(){const d=W28.recent.find(x=>x.issue==S.issue)||W28.recent[0];return d?d.digits:[0,0,0]}
function homeList(){const cut=S.phase=='roll'?S.issue-1:S.issue;return H.items.filter(r=>r.issue<cut)}
function homeCount(){if(H.total==null)return 0;const top=H.items[0];return Math.max(0,H.total-(top&&top.issue>=(S.phase=='roll'?S.issue-1:S.issue)?1:0))}
function homeMerge(items){const m=new Map(H.items.map(x=>[x.issue,x]));items.forEach(x=>m.set(x.issue,x));H.items=[...m.values()].sort((a,b)=>b.issue-a.issue)}
/* 取到能显示第 H.pg 页为止（服务器一次最多 100 条） */
async function homeLoad(reset){if(reset){Object.assign(H,{items:[],total:null,page:0,done:false,err:false,pg:1,date:W28.beijingDay(0)})}
 if(H.busy)return;H.busy=true;H.err=false;const date=H.date;
 try{while(!H.done&&homeList().length<H.pg*HPG){const r=await W28.draws(0,H.page+1,100);if(date!=H.date)return;H.page++;H.total=r.total;homeMerge(r.items);H.done=H.items.length>=r.total||!r.items.length}}
 catch(e){H.err=true}finally{H.busy=false}rh()}
async function homeTop(){if(H.date&&H.date!=W28.beijingDay(0))return homeLoad(true);
 try{const r=await W28.draws(0,1,100);H.total=r.total;homeMerge(r.items)}catch(e){}rh()}
const combo=s=>`<span class="tg ${s>=14?'da':'xi'}">${s>=14?'大':'小'}${s%2?'单':'双'}</span>`;
function pager(n,p){let L=[];if(n<=7)L=R(n).map(i=>i+1);else{L=[1];const a=Math.max(2,Math.min(p-1,n-4)),b=Math.min(n-1,Math.max(p+1,5));if(a>2)L.push('…');for(let i=a;i<=b;i++)L.push(i);if(b<n-1)L.push('…');L.push(n)}
 const k=(x,v,on,off)=>`<button class="key s pg${on?' t1':''}" ${off?'disabled':`data-hpg="${v}"`}>${x}</button>`;
 return `<div class="pager">${k('‹',p-1,0,p<=1)}${L.map(x=>x=='…'?'<span class="pgdot">…</span>':k(x,x,x==p)).join('')}${k('›',p+1,0,p>=n)}<span class="cap pgall">共 ${n} 页</span></div>`}
function homeBody(){const cols='1fr 1fr 1.6fr 1fr 1fr',n=Math.max(1,Math.ceil(homeCount()/HPG));if(H.pg>n)H.pg=n;
 const rows=homeList().slice((H.pg-1)*HPG,H.pg*HPG);
 const msg=t=>`<div class="cap" style="text-align:center;padding:40px 0 30px">${t}</div>`;
 const body=rows.length?rows.map((r,k)=>{const x=r.digits,sm=r.sum,land=H.pg==1&&k==0&&S.landed==S.issue;return `<div class="${land?'land':''}" style="display:grid;grid-template-columns:${cols};align-items:center;justify-items:center;text-align:center;height:66px;margin:0 34px;${k?'border-top:1px solid var(--line)':''}">
  <span class="num" style="font-size:15px">${r.issue}</span><span class="num" style="font-size:14px;color:var(--muted);font-weight:500">${r.time.slice(0,5)}</span>
  <span style="display:flex;gap:8px;align-items:center">${x.map(v=>`<span class="key s" style="width:44px;height:42px;font:700 19px Inter;color:var(--ink2);cursor:default">${v}</span>`).join('<span class="op" style="font-size:16px;width:12px">+</span>')}</span>
  <span><span class="key s" style="width:56px;height:42px;font:800 19px Inter;color:var(--ink)" data-ana="${sm}">${pad(sm)}</span></span><span>${combo(sm)}</span></div>`}).join('')
  :H.err?msg('没取到开奖记录，<button class="lnk" data-act="homeRetry">点这里重试</button>'):H.busy||H.total==null?msg('加载中…'):H.total==0||!homeCount()?msg('今天还没有开奖记录'):msg('加载中…');
 return `<section class="glass" id="hist" style="padding:0 0 10px;margin-top:28px"><div class="hhead"><span class="h2" style="font-size:20px">开奖历史</span></div>
 <div style="display:grid;grid-template-columns:${cols};margin:8px 34px 4px;justify-items:center;text-align:center" class="th"><span>期号</span><span>时间</span><span>号码</span><span>和值</span><span>组合</span></div>
 ${body}</section>${n>1?pager(n,H.pg):''}`}
function pageHome(){return `<div class="wrap">${ST('home')??`${drawCard()}${homeBody()}`}</div>`}
/* ========== 遗漏页（#5 键帽） ========== */
function pageMiss(){const tail=S.missKind=='tail';const list=tail?TAILMISS:MISS;
 return `<div class="wrap"><div class="toolbar glass bar1"><div class="pills glass"><button data-miss="sum" class="${tail?'':'on'}">和值</button><button data-miss="tail" class="${tail?'on':''}">尾数</button></div>
 <span style="flex:1"></span>${legend()}<span style="width:12px"></span></div>${ST('miss')??`
 <div class="grid" style="grid-template-columns:repeat(${tail?5:7},1fr)">${list.map(x=>{const t=tierP(x.p);return `<div class="key t${t}" style="height:96px" ${tail?`data-tailmiss="${x.n}"`:`data-ana="${x.n}"`}><div class="k1" style="font-size:30px">${tail?'尾'+x.n:pad(x.n)}</div><div class="k2" style="font-size:16px;margin-top:4px">${x.p}%</div></div>`}).join('')}</div>`}</div>`}
/* ========== 条件页（#1 键帽网格） ========== */
function condList(){let L;
 if(S.condKind=='fav')L=S.fav.map(k=>k[0]=='t'?TAILS[+k.slice(1)]:findCond(k.split('-').map(Number))).filter(Boolean);
 else if(S.condKind=='tail')L=TAILS.slice();
 else{L=COND[S.condKind];if(S.condFirst>=0&&!S.condQ)L=L.filter(c=>c.nums[0]==S.condFirst)}
 const q=S.condQ.replace(/\D/g,'');if(q)L=(S.condKind=='tail'?TAILS:[...COND[2],...COND[3]]).filter(c=>c.id.includes(q)||c.nums.map(pad).join('').includes(q));
 if(fOn(S.filter)&&filtered())L=L.filter(c=>passes(c,S.filter));
 return L.slice().sort((a,b)=>(b.m-a.m)*-S.condDir||(a.id<b.id?-1:1))}
function pageCond(){const L=condList(),k=S.condKind,showFirst=(k==2||k==3)&&!S.condQ;
 const tabs=[[2,'二串',COND[2].length],[3,'三串',COND[3].length],['tail','尾数',100],['fav','收藏',S.fav.length]];
 return `<div class="wrap"><div class="toolbar glass bar1"><div class="pills glass">${tabs.map(t=>`<button data-ck="${t[0]}" class="${k==t[0]?'on':''}">${t[1]}<i>${t[2]}</i></button>`).join('')}</div><span style="flex:1"></span>
 <label class="search glass">${IC.search}<input id="q" placeholder="搜索条件编号，如 0315" value="${S.condQ}" maxlength="6"></label>
 <button class="btn glass ${fOn(S.filter)?'on':''}" data-act="filter">${IC.filter}筛选${fOn(S.filter)?` · ${[0,1,2,3].filter(i=>fSet(S.filter,i)).length} 项`:''}</button><button class="btn glass" data-act="sort">${IC.sort}${S.condDir<0?'倍数从高到低':'倍数从低到高'}</button></div>
 ${showFirst?`<div class="glass firstbar" style="display:flex;align-items:center;justify-content:space-between;gap:5px;margin:0 0 24px"><span class="cap" style="white-space:nowrap;margin-right:4px">首号</span><span class="key s ${S.condFirst<0?'t1':''}" data-first="-1" style="width:52px;height:36px;font:700 13px NotoSC;border-radius:11px">全部</span>${R(28).map(i=>`<span class="key s ${S.condFirst==i?'t1':''}" data-first="${i}" style="width:35px;height:36px;font:700 13px Inter;border-radius:11px;color:${S.condFirst==i?'#fff':'var(--ink2)'}">${pad(i)}</span>`).join('')}</div>`:''}${ST('cond')??`
 ${L.length?`<div class="grid" style="grid-template-columns:repeat(10,1fr);gap:20px 16px">${L.slice(0,S.condShow).map(c=>{const t=tierM(c.m),tail=c.tail!=null;return `<div class="key t${t}" style="height:100px" data-cond="${c.key}"><div class="k1" style="font-size:${c.id.length>4?20:24}px">${tail?'尾'+c.id:c.id}</div><div class="k2" style="font-size:13.5px">${c.m.toFixed(1)}倍</div><div class="k3" style="font-size:11px">${tail?'赔率 100':c.nums.map(pad).join('·')}</div></div>`}).join('')}</div>
 <div style="text-align:center;margin-top:26px" class="cap">共 ${L.length} 个条件${L.length>S.condShow?` · 显示前 ${S.condShow} 个`:''}</div>${L.length>S.condShow?`<div class="more" style="margin-top:14px"><button class="glass" data-act="condMore">加载更多</button></div>`:''}`
 :`<section class="glass" style="padding:60px;text-align:center"><div class="h2">${k=='fav'?'还没有收藏':'没有符合的条件'}</div><div class="cap" style="margin-top:8px">${k=='fav'?'在分析页点「收藏」，这里就会出现':'换个首号或者放宽筛选试试'}</div></section>`}`}</div>`}
/* ========== 分析页（#7 四块大数据键帽） ========== */
function anaData(a=S.ana){const D=W28.analysis(a.nums,a.tail),c=a.tail!=null||a.nums.length<2?null:findCond(a.nums);
 D.id=a.tail!=null?'尾'+pad(a.tail):(c?c.id:null);return D}
/* 出现时间：北京时间「月-日 时:分」，没取到时先显示省略号，取到后自动补上（/api/public/draw-times） */
const fmt=o=>{const s=W28.timeOf(o.issue);return s?s.slice(5,16):'…'};
let ANA=null;
function pageAna(){const D=ANA=anaData(),a=S.ana,p=Math.round(D.cur/D.odds*100),t=tierP(p),fav=S.fav.includes(D.key);
 const n=a.count==0?D.occ.length:Math.min(a.count,D.occ.length),show=D.occ.slice(-n),pk=maxGap(show),H=190;
 const numsCaps=D.tail?[Math.floor(a.tail/10),a.tail%10].map(x=>`<span class="key t1" style="width:58px;height:58px;font:800 22px NotoSC;border-radius:16px" data-act="toTail">尾${x}</span>`).join('<span class="op" style="font-size:22px">+</span>')
  :a.nums.map((x,i)=>`<span class="key t1" style="width:58px;height:58px;font:800 24px Inter;border-radius:16px" data-pad="${i}">${pad(x)}</span>`).join('<span class="op" style="font-size:22px">+</span>');
 const big=[['当前遗漏',D.cur,'期',t],['出现次数',D.count,'次',0],['赔率',D.odds,'',0],['最大间隔',D.max,'期',0]];
 const segs=['一串','二串','三串'].concat(D.tail?['尾数']:[]);const segOn=D.tail?3:a.nums.length-1;
 const rec=D.occ.slice().reverse().slice(0,a.recs);
 return `<div class="wrap"><div class="toolbar glass bar1"><div class="pills glass">${segs.map((x,i)=>`<button data-seg="${i}" class="${i==segOn?'on':''}">${x}</button>`).join('')}</div>
  <div class="anacaps" style="display:flex;align-items:center;gap:12px;margin-left:14px">${numsCaps}</div><span style="flex:1"></span>
  <button class="btn glass" data-act="star">${IC.star(fav)}${fav?'已收藏':'收藏'}</button></div>${ST('ana')??`
 <div class="grid" style="grid-template-columns:repeat(4,1fr);gap:var(--gap);margin:6px 0 26px">${big.map(x=>`<div class="key l t${x[3]}" style="height:132px;align-items:stretch;padding:20px 24px;justify-content:flex-start"><div style="font:500 13px NotoSC;opacity:.75">${x[0]}</div><div style="display:flex;align-items:baseline;gap:6px;margin-top:8px"><b style="font:800 50px Inter;letter-spacing:-.03em;line-height:1">${x[1]}</b><span style="font:700 16px NotoSC;opacity:.75">${x[2]}</span>${x[0]=='当前遗漏'?`<span style="flex:1"></span><span style="font:800 20px Inter;${t?'':'color:var(--muted)'}">${p}%</span>`:''}</div></div>`).join('')}</div>
 <section class="glass" style="padding:16px 26px 8px;margin-bottom:var(--gap)"><div style="display:flex;align-items:center;gap:10px;margin-bottom:6px"><span class="h2" style="font-size:16px">遗漏走势</span><span style="flex:1"></span><button class="btn glass" data-act="cnt-count" style="">${cntLabel(a.count)}${IC.down}</button></div>
  ${chartHTML(196)}</section>
 <section class="glass" style="padding:16px 24px 26px"><div style="display:flex;align-items:center;gap:10px;margin-bottom:16px"><span class="h2" style="font-size:16px">出现记录</span><span style="flex:1"></span>${legend()}<button class="btn glass" data-act="cnt-recs" style="">${cntLabel(S.ana.recs)}${IC.down}</button></div>
  <div class="grid" style="grid-template-columns:repeat(15,1fr);gap:16px 10px">${rec.map((o,i)=>{const tt=tierP(o.p);return `<div class="key s t${tt}" style="height:58px" data-rec="${D.occ.length-1-i}"><b style="font:800 16px Inter;line-height:1">${o.p}%</b><span style="font:500 10px Inter;opacity:.65;margin-top:3px">间隔 ${o.gap}</span>${o.seq==null?'<i class="badge" style="font-style:normal">当前</i>':''}</div>`}).join('')}</div></section>`}</div>`}

/* ========== 走势图：App 同款 ==========
   快划左右滚动（带惯性）；按住或慢慢拖，白卡跟着手指（时间、次数、间隔、倍数），拖到边上自动往那边翻；
   轻点选中/取消；松手 1.5 秒后白卡淡出。电脑上鼠标悬停也能看。 */
let G=null;
const cntLabel=n=>n?`最近 ${n} 次`:'全部';
function chartHTML(h){return `<div class="gc" id="gc"><div class="gc-view" id="gcv" style="height:${h}px"><div class="gc-track" id="gct"></div><i class="gc-avg" id="gca"></i><span class="cap gc-avgl" id="gcal"></span><div class="gc-guide" id="gcg"></div><i class="gc-dot" id="gcd"></i><div class="gc-card" id="gcc"></div></div><div class="cap gc-foot"><span id="gcl"></span><span style="flex:1"></span><span id="gcm"></span><span style="flex:1"></span><span id="gcr"></span></div></div>`}
function initChart(){const v=document.getElementById('gcv');if(!v)return;const D=ANA,n=S.ana.count==0?D.occ.length:Math.min(S.ana.count,D.occ.length);
 const data=D.occ.slice(-n),W=v.clientWidth,H=v.clientHeight,minStep=innerWidth<700?4:6,step=Math.max(minStep,W/n),bw=Math.max(1.5,Math.min(16,step*.7)),avg=D.avg;
 const peak=maxGap(data),k=Math.min(6,Math.max(2,Math.ceil(peak/avg))),top=50,yh=v=>Math.min(v/(k*avg),1)*(H-top);
 const max=Math.max(0,n*step-W);G={D,data,n,W,H,step,bw,avg,k,top,yh,max,off:max,sel:null,el:v};
 const tr=document.getElementById('gct');tr.style.width=n*step+'px';
 G.bar=(o,i)=>{const t=tierP(o.p),cur=o.seq==null,h=Math.max(3,yh(o.gap));return `<i data-i="${i}" style="left:${i*step+(step-bw)/2}px;width:${bw}px;height:${h}px;background:${cur?'repeating-linear-gradient(135deg,#0a5fe0 0 4px,#3d86f2 4px 8px)':t?`var(--t${t})`:'var(--bar0)'}"${o.gap>k*avg?' class="cut"':''}></i>`};G.ra=null;
 W28.loadTimes(data.slice(-200).map(o=>o.issue).concat(D.occ.slice(-S.ana.recs).map(o=>o.issue)));
 const ay=H-yh(avg);document.getElementById('gca').style.top=ay+'px';const al=document.getElementById('gcal');al.textContent='平均 '+avg;al.style.top=(ay-9)+'px';
 document.getElementById('gcm').textContent=`1 倍 = ${Math.round(avg)} 期`;
 gcPlace();bindChart(v)}
const gcName=o=>o.seq==null?'当前':'第 '+o.seq+' 次';
const gcIdx=x=>Math.max(0,Math.min(G.n-1,Math.floor((x+G.off)/G.step)));
function gcBars(){const a=Math.max(0,Math.floor((G.off-G.W)/G.step)),b=Math.min(G.n,Math.ceil((G.off+2*G.W)/G.step));if(G.ra!=null&&a>=G.ra&&b<=G.rb)return;
 const A=Math.max(0,a-300),B=Math.min(G.n,b+300);G.ra=A;G.rb=B;let h='';for(let i=A;i<B;i++)h+=G.bar(G.data[i],i);document.getElementById('gct').innerHTML=h}
function gcPlace(){if(!G)return;G.off=Math.max(0,Math.min(G.max,G.off));gcBars();document.getElementById('gct').style.transform=`translateX(${-G.off}px)`;
 const a=Math.min(G.n-1,Math.ceil(G.off/G.step-.3)),b=Math.max(0,Math.floor((G.off+G.W)/G.step-.7));
 document.getElementById('gcl').textContent=gcName(G.data[a]);const r=document.getElementById('gcr'),last=b>=G.n-1;r.innerHTML=last?'<b>当前</b>':gcName(G.data[b]);gcCard()}
function gcCard(){const c=document.getElementById('gcc'),g=document.getElementById('gcg'),dt=document.getElementById('gcd'),wrap=document.getElementById('gc');if(!c)return;
 const i=G.sel;wrap.classList.toggle('sel',i!=null);document.querySelectorAll('#gct i.on').forEach(x=>x.classList.remove('on'));
 if(i==null){c.style.display=g.style.display=dt.style.display='none';return}
 document.querySelector(`#gct i[data-i="${i}"]`)?.classList.add('on');
 const o=G.data[i],x=i*G.step+G.step/2-G.off;if(x<-G.step||x>G.W+G.step){c.style.display=g.style.display=dt.style.display='none';return}
 const ratio=o.gap/G.avg,tint=ratio>=3?'var(--c3)':ratio>=2?'var(--c2)':ratio>=1?'var(--c1)':'var(--muted)',r=String(Math.round(ratio*100)/100);
 const w=Math.min(G.W-4,214);c.style.width=w+'px';c.style.left=Math.max(2,Math.min(G.W-w-2,x-w/2))+'px';
 if(o.seq!=null&&!W28.timeOf(o.issue)){const want=i;W28.loadTimes(G.data.slice(Math.max(0,i-250),i+250).map(x=>x.issue)).then(()=>{if(G&&G.sel===want)gcCard()})}
 c.innerHTML=`<div class="t">${o.seq==null?'当前 · 还没开出':fmt(o)}</div><div class="c"><div><span>次数</span><b>${o.seq??'当前'}</b></div><div><span>间隔</span><b>${o.gap} 期</b></div><div><span>倍数</span><b style="color:${tint}">${r} 倍</b></div></div>`;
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
function cntSheet(kind){const opts=kind=='count'?[100,200,500,1000,0]:[10,20,30,50,100],cur=kind=='count'?S.ana.count:S.ana.recs;
 openSheet(`<div class="h2" style="margin-bottom:18px">${kind=='count'?'显示次数':'出现记录条数'}</div><div class="grid" style="grid-template-columns:repeat(3,minmax(0,1fr));gap:16px 12px">${opts.map(o=>`<span class="key ${o==cur?'t1':''}" style="height:72px;border-radius:20px;flex-direction:row;align-items:${o?'baseline':'center'};gap:4px;padding-top:${o?6:0}px" data-cnt="${kind}:${o}"><b style="font:800 ${o?26:20}px Inter,NotoSC">${o||'全部'}</b>${o?'<span style="font:600 12px NotoSC;opacity:.7">次</span>':''}</span>`).join('')}</div>`)}
/* ========== 加载 / 空 / 失败（原型里从头像菜单「预览状态」切换） ========== */
const SIC={empty:SV('<path d="M4 13h4l2 3h4l2-3h4"/><path d="M5.5 6.5 4 13v5a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5l-1.5-6.5A2 2 0 0 0 16.6 5H7.4a2 2 0 0 0-1.9 1.5z"/>',28,1.8),
 err:SV('<path d="M2 8.5a15 15 0 0 1 20 0M5.5 12a10 10 0 0 1 13 0M9 15.5a5 5 0 0 1 6 0"/><path d="m4 4 16 16"/>',28,2)};
const EMPTY={home:'暂无开奖记录',miss:'暂无遗漏数据',cond:'暂无条件',ana:'这个组合还没出现过'};
function stBox(kind,pad){const e=kind=='error';return `<section class="glass stbox" style="padding:${pad}"><div class="stic ${e?'err':''}">${e?SIC.err:SIC.empty}</div><div class="h2" style="font-size:17px">${e?'加载失败':EMPTY[S.page]}</div>${e?`<button class="btn glass" data-act="retry" style="color:var(--blue);margin-top:4px">重试</button>`:''}</section>`}
const skLine=(w,h=10,r=5)=>`<i class="sk" style="display:block;width:${w};height:${h}px;border-radius:${r}px"></i>`;
const skKeys=(n,cols,h,gap,r=16)=>`<div class="grid" style="grid-template-columns:repeat(${cols},minmax(0,1fr));gap:${gap}">${R(n).map(()=>`<div class="skkey" style="height:${h}px;border-radius:${r}px">${skLine('46%',h>90?22:16,6)}${skLine('30%',8,4)}</div>`).join('')}</div>`;
function ST(kind){const s=kind=='ana'&&S.load=='ok'&&ANA&&!ANA.count?'empty':S.load;if(s=='ok')return null;const M=MOB;
 if(s!='loading')return stBox(s,M?'56px 20px':'84px 40px');
 if(kind=='miss')return skKeys(S.missKind=='tail'?10:28,M?4:(S.missKind=='tail'?5:7),M?72:96,M?'16px 10px':'22px 18px',M?14:16);
 if(kind=='cond')return skKeys(M?16:30,M?4:10,M?80:100,M?'16px 10px':'20px 16px',M?14:16);
 if(kind=='home'){const b=M?58:104;return `<section class="glass" style="padding:${M?'18px 18px 20px':'28px 44px 32px'};${M?'':'border-radius:32px'}"><div style="display:flex;justify-content:space-between">${skLine(M?'90px':'120px',M?14:16)}${skLine(M?'60px':'80px',M?18:24,7)}</div>
  <div style="display:flex;align-items:center;justify-content:space-between;margin:${M?'20px 2px':'28px 20px 30px'}">${R(4).map(()=>`<i class="sk" style="width:${b}px;height:${b}px;border-radius:50%"></i>`).join('<span style="width:14px"></span>')}</div>${skLine('100%',6,3)}</section>
  <div style="display:flex;align-items:center;margin:${M?'22px 4px 10px':'34px 6px 14px'}"><span class="h2" style="${M?'':'font-size:20px'}">开奖历史</span></div>
  <section class="glass" style="padding:${M?'4px 0':'10px 0'}">${R(M?6:8).map(k=>`<div style="display:flex;align-items:center;height:${M?62:74}px;margin:0 ${M?16:34}px;${k?'border-top:1px solid var(--line)':''}"><div style="display:flex;flex-direction:column;gap:6px">${skLine(M?'70px':'90px',11)}${skLine(M?'50px':'60px',8)}</div><span style="flex:1"></span><span style="display:flex;gap:${M?7:10}px">${R(4).map(()=>`<i class="sk" style="width:${M?36:50}px;height:${M?36:46}px;border-radius:${M?10:12}px"></i>`).join('')}</span></div>`).join('')}</section>`}
 if(kind=='ana'){return `<div class="grid" style="grid-template-columns:repeat(${M?2:4},minmax(0,1fr));gap:${M?'16px 12px':'var(--gap)'};margin:${M?'0 0 20px':'6px 0 26px'}">${R(4).map(()=>`<div class="skkey" style="height:${M?96:132}px;border-radius:${M?20:24}px;align-items:flex-start;padding:0 ${M?16:24}px">${skLine('40%',10)}${skLine('60%',M?28:40,8)}</div>`).join('')}</div>
  <section class="glass" style="padding:${M?'14px 16px 14px':'16px 26px 16px'};margin-bottom:${M?'16px':'var(--gap)'}"><span class="h2" style="font-size:16px">遗漏走势</span><div style="display:flex;align-items:flex-end;gap:${M?3:5}px;height:${M?170:196}px;margin-top:12px">${R(M?36:60).map(i=>`<i class="sk" style="flex:1;height:${18+Math.abs(Math.sin(i*1.7))*60}%;border-radius:4px 4px 2px 2px"></i>`).join('')}</div></section>
  <section class="glass" style="padding:${M?'14px 14px 20px':'16px 24px 26px'}"><span class="h2" style="font-size:16px">出现记录</span><div style="margin-top:16px">${skKeys(M?10:15,M?5:15,M?52:58,M?'14px 8px':'16px 10px',12)}</div></section>`}
 return ''}
function retry(){S.load='loading';render(true);W28.retry()}
/* ========== 开奖卡（照 App 的节奏） ==========
   倒计时到 0 → 「开奖中」：跳动蓝点、空球、进度条来回流动；
   出结果 → 四个球从卡片左边边滚边转回位置（和值先到，间隔 0.12 秒，每个 0.58 秒）；
   然后上一期从上方落进开奖历史，蓝底 1.5 秒内褪掉。维护和延迟时卡片大小不变，里面换成状态说明。 */
const mmss=s=>pad(Math.floor(s/60))+':'+pad(s%60);
const DIC={wrench:SV('<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',M_(18,20),2),clock:SV('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',M_(40,48),2)};
function M_(m,d){return MOB?m:d}
function drawCard(){const d=curDigits(),sum=d[0]+d[1]+d[2],ph=S.phase||'count',drawing=ph!='count',wait=ph=='wait';
 const bs=M_(58,72),opf=M_(18,26),opw=M_(14,24);
 const vals=[...d,sum];
 const balls=vals.map((x,i)=>`<span class="ball${i==3?' hot':''}${ph=='roll'?' roll':''}" style="--s:${bs}px;${i==3?'cursor:pointer;':''}--dl:${(3-i)*.12}s" ${i==3&&!drawing?`data-ana="${sum}"`:''}>${wait?'':x}</span>`);
 const face=S.maint>0?`<div class="dface"><div style="display:flex;align-items:center;gap:7px;color:#e8850c">${DIC.wrench}<b style="font:700 ${M_(15,17)}px NotoSC;color:var(--ink)">系统维护中</b></div><div class="num" id="mt" style="font:700 ${M_(52,64)}px Inter;color:var(--blue);margin:${M_(8,10)}px 0 2px;letter-spacing:-.02em">${mmss(S.maint)}</div><div class="cap">${S.until||'--:--'} 恢复开奖</div></div>`
  :S.late?`<div class="dface"><span style="color:#e8850c;display:flex">${DIC.clock}</span><b style="font:700 ${M_(19,22)}px NotoSC;margin-top:12px">开奖结果延迟</b><div class="cap" style="margin-top:8px">第 ${S.issue+1} 期 · 出结果后自动更新</div></div>`:'';
 const hide=face?'visibility:hidden':'';
 return `<section class="glass" id="dcard" style="padding:${M_('16px 18px 18px','20px 36px 22px')};${MOB?'':'border-radius:32px;'}overflow:hidden">${face}
  <div style="display:flex;align-items:baseline;${hide}"><span style="font:600 ${M_(14,16)}px NotoSC">第 <span class="num">${wait?S.issue+1:S.issue}</span> 期</span><span style="flex:1"></span>${drawing?`<span style="display:flex;align-items:center;gap:8px;align-self:center"><i class="pdot"></i><b style="font:700 ${M_(15,17)}px NotoSC;color:var(--blue)">开奖中</b></span>`:`<span style="font:600 ${M_(14,16)}px NotoSC">下期 <span class="num" id="cd">${mmss(S.secs)}</span></span>`}</div>
  <div style="display:flex;align-items:center;justify-content:space-between;margin:${M_('16px 2px 16px','14px 120px 18px')};${hide}">${balls.slice(0,3).join(`<span class="op" style="font-size:${opf}px;width:${opw}px">+</span>`)}<span class="op" style="font-size:${opf}px;width:${opw}px">=</span>${balls[3]}</div>
  <div class="bar${drawing?' flow':''}" style="${hide}"><b id="cdbar" style="width:${Math.max(0,210-S.secs)/210*100}%"></b></div></section>`}
function rollSetup(){const c=document.getElementById('dcard');if(!c)return;const cr=c.getBoundingClientRect();
 c.querySelectorAll('.ball.roll').forEach(b=>{const r=b.getBoundingClientRect(),dx=r.left-cr.left+r.width+4;b.style.setProperty('--dx',dx+'px');b.style.setProperty('--rot',dx/(r.width/2))})}
const rh=()=>{if(S.page=='home')render(true)};
/* ========== 弹层 ========== */
const layer=document.getElementById('layer');
const openSheet=h=>{layer.innerHTML=`<div class="mask" data-close="1"><div class="sheet">${h}</div></div>`};
const closeSheet=()=>layer.innerHTML='';
function recSheet(i){const o=ANA.occ[i];if(o.seq!=null&&!W28.timeOf(o.issue)){const D=ANA;W28.loadTimes([o.issue]).then(()=>{if(ANA===D&&layer.querySelector('[data-recsheet="'+i+'"]'))recSheet(i)})}const t=tierP(o.p),nums=S.ana.tail!=null?'尾'+Math.floor(S.ana.tail/10)+' 尾'+S.ana.tail%10:S.ana.nums.map(pad).join(' ');
 openSheet(`<div data-recsheet="${i}" style="display:flex;align-items:center;gap:16px;margin-bottom:18px"><div class="key l t${t}" style="width:84px;height:84px;font:800 22px Inter;border-radius:20px">${o.p}%</div><div><div style="font:800 22px NotoSC">${o.seq?'第 '+o.seq+' 次':'当前'}</div><div class="cap">${o.seq?'出现记录':'还没开出'}</div></div></div>
 <div style="border-radius:18px;background:var(--panel)">${[['序号',o.seq||'当前'],['出现时间',o.seq?fmt(o):'还没开出'],['内容',nums],['间隔',o.gap+' 期'],['概率',`<span style="color:${t?`var(--c${t})`:'inherit'}">${o.p}%</span>`]].map(r=>`<div class="row"><span class="cap">${r[0]}</span><span style="flex:1"></span><b style="font:700 14.5px Inter,NotoSC">${r[1]}</b></div>`).join('')}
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
 layer.querySelectorAll('.fw-list').forEach(el=>{const on=el.querySelector('.on');el.scrollTop=on.offsetTop-el.clientHeight/2+on.offsetHeight/2;let tm;
  el.addEventListener('scroll',()=>{clearTimeout(tm);tm=setTimeout(()=>settle(el),120);mark(el)},{passive:true})})}
function mark(el){const mid=el.scrollTop+el.clientHeight/2;let best=null,bd=1e9;el.querySelectorAll('.fw-i').forEach(i=>{const d=Math.abs(i.offsetTop+i.offsetHeight/2-mid);if(d<bd){bd=d;best=i}});el.querySelectorAll('.fw-i.on').forEach(i=>i!==best&&i.classList.remove('on'));best.classList.add('on');return best}
function settle(el){const best=mark(el),side=+el.dataset.side,s=fSpec(side),v=best.dataset.v===''?null:+best.dataset.v;if(s.get()===v)return;s.set(v);keepOrder(side);
 const other=layer.querySelector(`.fw-list[data-side="${1-side}"]`),os=fSpec(1-side),ov=os.get();const want=[...other.children].find(i=>(i.dataset.v===''?null:+i.dataset.v)===ov);
 if(want&&!want.classList.contains('on'))other.scrollTo({top:want.offsetTop-other.clientHeight/2+want.offsetHeight/2,behavior:'smooth'});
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
 W28.captcha().then(r=>{AU.q=r}).catch(e=>{AU.q=null;if(e.status==429)AU.fail=e.message}).finally(()=>{AU.qBusy=0;if(S.page=='login')render(true)})}
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const AIC={user:SV('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),lock:SV('<rect x="4" y="10" width="16" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>'),
 shield:SV('<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z"/><path d="m9 12 2 2 4-4"/>'),eye:SV('<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'),check:SV('<path d="m5 12 5 5 9-10"/>',14,3)};
const pwLevel=p=>!p?0:p.length<8?1:(/[a-zA-Z]/.test(p)&&/\d/.test(p)?(p.length>=12||/[^a-zA-Z\d]/.test(p)?3:2):1);
function authField(id,ic,ph,type,extra=''){const e=AU.err[id];return `<div><label class="fld ${e?'err':''}">${ic}<input id="au-${id}" type="${type}" placeholder="${ph}" value="${esc(AU[id])}" autocomplete="off">${extra}</label>${e?`<div class="${e[0]=='✓'?'ok-t':'err-t'}">${e}</div>`:''}</div>`}
function pageAuth(mode){const L=mode=='login';if(!AU.q&&!AU.qBusy)setTimeout(newCaptcha);const lv=pwLevel(AU.pw);
 const eye=`<button type="button" class="eye" data-act="au-eye" aria-label="显示密码">${AIC.eye}</button>`,cap=`<button type="button" class="capt" data-act="au-q" title="点一下换一张">${AU.q?`<img src="${AU.q.image}" alt="验证码">`:'…'}</button>`;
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
  if(k=='pw'&&S.page=='register'){const lv=pwLevel(i.value);f.querySelectorAll('.pwbar i').forEach((b,j)=>b.style.background=lv>j?['','#e5362c','#f08a00','#18a058'][lv]:'');document.getElementById('pwtip').textContent=`密码强度：${['未填写','弱','中','强'][lv]} · 8 位以上，字母加数字`}}))}
function meMenu(el){const old=document.getElementById('memenu');if(old)return old.remove();const r=el.getBoundingClientRect();const d=document.createElement('div');d.id='memenu';d.className='memenu';d.style.top=(r.bottom+10)+'px';if(r.left<innerWidth/2)d.style.left=r.left+'px';else d.style.right=(innerWidth-r.right)+'px';
 d.innerHTML=`<div style="padding:10px 14px 8px"><div style="font:700 14px Inter,NotoSC">${esc(S.user||'无忧')}</div><div class="cap" style="font-size:12px">收藏 ${S.fav.length} 个</div></div><button data-act="account" style="border-top:1px solid var(--line)">账号设置</button><button data-act="logout" style="border-top:1px solid var(--line);border-radius:0 0 12px 12px">退出登录</button>`;document.body.appendChild(d)}
/* 消息：收藏的组合开出（App 在手机上本地算，这里一样用开奖历史本地算，看最近 480 期） */
function bellItems(){return W28.n&&S.fav.length?W28.hitsSince(S.fav,Math.max(0,W28.n-480)).slice(0,60):[]}
function hasNews(){const h=bellItems()[0];return !!h&&h.issue>+lsGet('wy28seen',0)}
function favName(k){if(k[0]=='t')return '尾'+pad(+k.slice(1));const c=W28.condition(k);return k.includes('-')&&c?c.id:pad(+k)}
function favText(k){return k[0]=='t'?'尾'+Math.floor(+k.slice(1)/10)+' 接 尾'+(+k.slice(1)%10):k.includes('-')?k.split('-').map(x=>pad(+x)).join(' - '):'和值'}
function bellSheet(){const L=bellItems();lsSet('wy28seen',W28.n);document.querySelectorAll('[data-act=bell] .dot').forEach(x=>x.remove());
 openSheet(`<div class="h2" style="margin-bottom:16px">收藏开奖</div>${L.length?`<div style="border-radius:18px;background:var(--panel);max-height:60vh;overflow:auto">${L.map(h=>`<div class="row" data-cond="${h.key}" style="cursor:pointer"><b style="font:700 14.5px Inter,NotoSC">${favName(h.key)}</b><span class="cap" style="margin-left:10px">${favText(h.key)}</span><span style="flex:1"></span><span class="cap" style="font-family:Inter">第 ${h.issue} 期</span></div>`).join('')}</div>`:`<div class="cap">${S.fav.length?'最近 480 期里收藏的组合还没开出':'还没有收藏。在分析页点「收藏」，开出时这里会提醒'}</div>`}`)}
/* ========== 渲染与路由 ========== */
const PAGES={home:pageHome,miss:pageMiss,cond:pageCond,ana:pageAna,login:()=>pageAuth('login')};
function render(keepScroll){if(!S.user&&S.page!='login'){S.page='login';history.replaceState(null,'','#login')}const y=scrollY;const auth=S.page=='login';document.getElementById('app').innerHTML=(auth?'':topbar())+`<main>${PAGES[S.page]()}</main>`;bindAuth();if(S.page=='ana')initChart();rollSetup();if(keepScroll)scrollTo(0,y);
 const q=document.getElementById('q');if(q){q.oninput=e=>{S.condQ=e.target.value.replace(/\D/g,'');S.condShow=60;const pos=e.target.selectionStart;render(true);const nq=document.getElementById('q');nq.focus();nq.setSelectionRange(pos,pos)}}}
function go(p){if(location.hash!='#'+p)location.hash=p;else{S.page=p;render();scrollTo(0,0)}}
addEventListener('resize',()=>{if(S.page=='ana'&&G&&document.getElementById('gcv')&&Math.abs(document.getElementById('gcv').clientWidth-G.W)>2){const s=G.sel;initChart()}});
addEventListener('hashchange',()=>{const p=location.hash.slice(1);if(p=='login'&&p!=S.page){AU.err={};newCaptcha()}S.page=PAGES[p]?p:'home';closeSheet();render();scrollTo(0,0)});
function analyse(nums,tail=null){S.ana.nums=nums;S.ana.tail=tail;go('ana')}
document.addEventListener('click',e=>{hidePeek();if(!e.target.closest('#memenu,[data-act=me]'))document.getElementById('memenu')?.remove();if(e.target.closest('.fw-i')){const it=e.target.closest('.fw-i');if(it.classList.contains('on'))return typeIn(it);const l=it.parentNode;return l.scrollTo({top:it.offsetTop-l.clientHeight/2+it.offsetHeight/2,behavior:'smooth'})}
 const fb=e.target.closest('[data-ftab]');if(fb){FD._tab=+fb.dataset.ftab;S.filterTab=FD._tab;return drawFilter()}
 const el=e.target.closest('[data-go],[data-act],[data-ana],[data-tailmiss],[data-miss],[data-ck],[data-first],[data-cond],[data-seg],[data-pad],[data-setnum],[data-cnt],[data-rec],[data-bar],[data-min],[data-close],[data-hpg]');if(!el)return;const d=el.dataset;
 if(d.close!=null){if(e.target===el)closeSheet();return}
 if(d.go)return go(d.go);
 if(d.hpg){H.pg=+d.hpg;homeLoad();render(true);const h=document.getElementById('hist');if(h&&h.getBoundingClientRect().top<0)h.scrollIntoView({block:'start'});return}
 if(d.ana!=null){closeSheet();return analyse([+d.ana])}
 if(d.tailmiss!=null)return toast('尾数 '+d.tailmiss+'：在条件页「尾数」里看两期组合');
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
 
 switch(d.act){case 'homeRetry':homeLoad();return render(true);
  case 'condMore':S.condShow+=60;return render(true);
  case 'sort':S.condDir=-S.condDir;W28.saveFilter(S.filter,S.condDir);toast(S.condDir<0?'遗漏倍数从高到低':'遗漏倍数从低到高');return render(true);
  case 'filter':return filterSheet();
  case 'retry':return retry();
  case 'cnt-count':return cntSheet('count');case 'cnt-recs':return cntSheet('recs');
  case 'me':return meMenu(el);
  case 'au-reg':return W28Account.register();
  case 'account':document.getElementById('memenu')?.remove();return W28Account.open();
  case 'logout':document.getElementById('memenu')?.remove();W28.logout().then(()=>{S.user=null;AU.fail=false;location.hash='login'});return;
  case 'au-q':newCaptcha();return render(true);
  case 'au-eye':AU.showPw=!AU.showPw;return render(true);
  case 'au-rem':AU.remember=!AU.remember;return render(true);
  case 'au-agree':AU.agree=!AU.agree;delete AU.err.agree;return render(true);
  case 'au-forgot':return toast('忘记密码请联系管理员重置');
  case 'freset':{const tab=FD._tab;FD=F0();FD._tab=tab;return drawFilter()}
  case 'fapply':{const f=JSON.parse(JSON.stringify(FD));delete f._tab;S.filter=f;S.condShow=60;closeSheet();W28.saveFilter(S.filter,S.condDir);return render(true)}
  case 'star':{const saved=W28.toggleFav(ANA.key);toast(saved?'已收藏':'已取消收藏');return render(true)}
  case 'toTail':S.condKind='tail';return go('cond');
  case 'dark':S.dark=!S.dark;try{localStorage.setItem('wy28dark',S.dark?'1':'')}catch(e){}document.documentElement.classList.toggle('dark',S.dark);return render(true);case 'help':return helpSheet();case 'bell':return bellSheet()}});
addEventListener('keydown',e=>{if(e.key=='Escape'){closeSheet();document.getElementById('memenu')?.remove();hidePeek();if(document.activeElement)document.activeElement.blur();return}
 const typing=/INPUT|TEXTAREA/.test(document.activeElement?.tagName||'');if(typing||e.metaKey||e.ctrlKey||e.altKey)return;
 const pages=['home','miss','cond','ana'];
 if(/^[1-4]$/.test(e.key)){e.preventDefault();closeSheet();return go(pages[+e.key-1])}
 if(e.key=='/'){e.preventDefault();closeSheet();if(S.page!='cond'){location.hash='cond';setTimeout(()=>document.getElementById('q')?.focus(),30)}else document.getElementById('q')?.focus();return}
 if(e.key=='?'){e.preventDefault();return helpSheet()}
 if(e.key=='d'||e.key=='D'){S.dark=!S.dark;try{localStorage.setItem('wy28dark',S.dark?'1':'')}catch(e){}document.documentElement.classList.toggle('dark',S.dark);return render(true)}
 if(S.page=='ana'&&(e.key=='s'||e.key=='S'))return document.querySelector('[data-act=star]')?.click();
});
function helpSheet(){openSheet(`<div class="h2" style="margin-bottom:16px">键盘快捷键</div><div style="border-radius:18px;background:var(--panel)">${[['1 2 3 4','切到 首页 / 遗漏 / 条件 / 分析'],['/','搜索条件编号'],['D','深色 / 浅色'],['S','在分析页收藏 / 取消收藏'],['Esc','关闭弹窗、退出搜索'],['?','打开这张表']].map(r=>`<div class="row"><span>${r[0].split(' ').map(k=>`<kbd>${k}</kbd>`).join(' ')}</span><span style="flex:1"></span><span class="cap" style="color:var(--ink2)">${r[1]}</span></div>`).join('')}</div>`)}
/* 悬停预览：遗漏、条件、首页侧栏的键帽 */
const PEEK=document.createElement('div');PEEK.className='peek';document.body.appendChild(PEEK);let peekT=null,peekEl=null;
function hidePeek(){clearTimeout(peekT);peekEl=null;PEEK.classList.remove('show')}
function showPeek(el){const d=el.dataset;let a,title;
 if(d.cond){if(d.cond[0]=='t'){a={nums:[],tail:+d.cond.slice(1)};title='尾'+pad(a.tail)}else{a={nums:d.cond.split('-').map(Number),tail:null};const c=findCond(a.nums);title=(c?c.id+' · ':'')+a.nums.map(pad).join(' + ')}}
 else{a={nums:[+d.ana],tail:null};title='和值 '+pad(+d.ana)}
 const D=anaData(a),p=Math.round(D.cur/D.odds*100),t=tierP(p),g=D.occ.slice(-24),pk=Math.max(...g.map(o=>o.gap));
 PEEK.innerHTML=`<div style="display:flex;align-items:baseline;gap:8px"><b style="font:800 15px Inter,NotoSC">${title}</b><span style="flex:1"></span><b style="font:800 15px Inter;color:${t?`var(--c${t})`:'var(--muted)'}">${p}%</b></div>
 <div class="cap" style="font-size:11.5px;margin-top:2px">当前遗漏 <b style="font-family:Inter;color:var(--ink)">${D.cur}</b> · 赔率 ${D.odds} · 最大 ${D.max}</div>
 <div style="display:flex;align-items:flex-end;gap:2px;height:64px;margin-top:10px;position:relative"><i style="position:absolute;left:0;right:0;bottom:${Math.min(1,D.avg/pk)*64}px;border-top:1px dashed var(--line2)"></i>${g.map(o=>{const tt=tierP(o.p);return `<i style="flex:1;height:${Math.max(2,o.gap/pk*64)}px;border-radius:2px;background:${o.seq==null?'repeating-linear-gradient(135deg,#0a5fe0 0 3px,#3d86f2 3px 6px)':tt?`var(--t${tt})`:'var(--bar0)'}"></i>`}).join('')}</div>
 <div class="cap" style="font-size:11px;margin-top:8px">最近 24 次 · 点击进入分析</div>`;
 const r=el.getBoundingClientRect(),W=260;let x=r.left+r.width/2-W/2;x=Math.max(12,Math.min(innerWidth-W-12,x));let y=r.bottom+12;if(y+170>innerHeight)y=r.top-170-12;
 PEEK.style.left=x+'px';PEEK.style.top=y+'px';PEEK.classList.add('show')}
document.addEventListener('mouseover',e=>{const el=e.target.closest('.key[data-ana],.key[data-cond],.srow[data-cond]');if(el===peekEl)return;
 if(!el||S.page=='ana'||layer.innerHTML){hidePeek();return}
 hidePeek();peekEl=el;peekT=setTimeout(()=>showPeek(el),280)});
addEventListener('scroll',hidePeek,{passive:true});
/* ========== 数据和倒计时（照 App：Model.updateTime / pollIfNeeded / animateDraw） ========== */
let rollT=0;
function tick(){if(!S.user||S.load!='ok')return;const t=W28.timing(),ph=S.phase=='roll'?'roll':t.waiting?'wait':'count';
 const changed=ph!=S.phase||(t.maint>0)!=(S.maint>0)||t.late!=S.late;Object.assign(S,{secs:t.secs,maint:t.maint,late:t.late,until:t.until,phase:ph});
 if(S.page!='home')return;if(changed)return rh();
 const c=document.getElementById('cd');if(c){c.textContent=mmss(S.secs);document.getElementById('cdbar').style.width=Math.max(0,210-S.secs)/210*100+'%'}
 const m=document.getElementById('mt');if(m)m.textContent=mmss(S.maint)}
setInterval(tick,1000);
/* 数据更新后重画当前页；正在搜索框里打字或在登录页时先不动 */
function live(){if(!S.user||S.page=='login'||document.activeElement?.id=='q')return;render(true)}
W28.on('state',st=>{S.load=st;if(st=='ok'){refreshData();S.issue=W28.n;tick()}live()});
W28.on('history',()=>{const before=S.issue;refreshData();S.issue=W28.n;
 if(before&&S.issue==before+1&&S.page=='home'&&!S.maint&&!matchMedia('(prefers-reduced-motion: reduce)').matches){
  S.phase='roll';rh();clearTimeout(rollT);rollT=setTimeout(()=>{S.phase='count';S.landed=S.issue;tick();rh();rollT=setTimeout(()=>{S.landed=null},1600)},940)}
 else{if(S.phase!='roll')S.phase='count';tick();live()}
 homeTop()});
W28.on('fav',()=>live());
W28.on('error',m=>toast(m));
W28.on('signedout',m=>{S.user=null;closeSheet();toast(m||'登录已失效，请重新登录');if(S.page!='login')location.hash='login';else render()});
/* 登录以后：拿收藏和账号上保存的筛选 */
function signedIn(user){S.user=user.username;W28.syncFavorites();
 W28.loadFilter().then(r=>{if(!r)return;S.filter=r.filter?{...F0(),...r.filter}:F0();S.condDir=r.sort;live()});
 if(!H.date)homeLoad(true)}
S.page=PAGES[location.hash.slice(1)]?location.hash.slice(1):'home';
(async()=>{let u=null;try{u=await W28.session()}catch(e){AU.fail='连不上服务器，请检查网络后刷新'}
 if(u)signedIn(u);render();W28.start()})();
