"""把两份网页原型（电脑版、手机版）拆成正式前端：CSS / JS 分文件，示意数据换成 core.js 的真实数据。
每一处替换都核对命中次数，原型改过对不上会直接报错。"""
import re, sys
from pathlib import Path

SRC = {'desktop': '/mnt/project-files/redesign/web-proto/无忧28网页版原型.html',
       'mobile': '/mnt/project-files/redesign/web-mobile/index.html'}
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else 'webapp/web')


def rep(s, old, new, count=1, regex=False):
    hits = len(re.findall(old, s, flags=re.S)) if regex else s.count(old)
    if hits != count:
        raise SystemExit(f'expected {count} hit(s), got {hits}: {old[:120]!r}')
    return re.sub(old, lambda m: new, s, flags=re.S) if regex else s.replace(old, new)


PRELUDE = r'''/* ========== 数据：真实开奖历史，统计口径和 App 一致（见 core.js） ========== */
const MOB=__MOB__;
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
'''

HOME = r'''let homeN=__HOMEN__;
/* 首页开奖历史：/api/public/draws 按北京时间的日期分页取（今天 / 昨天 / 前天） */
const H={day:0,date:'',items:[],total:null,page:0,done:false,busy:false,err:false};
function curDigits(){const d=W28.recent.find(x=>x.issue==S.issue)||W28.recent[0];return d?d.digits:[0,0,0]}
function homeRows(){const cut=S.phase=='roll'?S.issue-1:S.issue;return H.items.filter(r=>H.day||r.issue<cut).slice(0,homeN)}
function homeCap(){return H.total==null?(H.err?'没取到，点「加载更多」重试':'加载中…'):(H.day?['','昨天','前天'][H.day]+'共开 ':'今天已开 ')+H.total+' 期'}
const homeMoreOK=()=>homeN<H.items.length-(H.day?0:1)||(!H.done&&H.items.length>0)||H.err;
function homeMerge(items){const m=new Map(H.items.map(x=>[x.issue,x]));items.forEach(x=>m.set(x.issue,x));H.items=[...m.values()].sort((a,b)=>b.issue-a.issue)}
async function homeLoad(reset){if(reset){Object.assign(H,{items:[],total:null,page:0,done:false,err:false,date:W28.beijingDay(0)})}
 if(H.busy||H.done||H.items.length>=homeN+1){rh();return}
 H.busy=true;H.err=false;const day=H.day,date=H.date;
 try{const r=await W28.draws(day,H.page+1);if(day!=H.day||date!=H.date)return;H.page++;H.total=r.total;homeMerge(r.items);H.done=H.items.length>=r.total||!r.items.length}
 catch(e){H.err=true}finally{H.busy=false}rh()}
async function homeTop(){if(H.date&&H.date!=W28.beijingDay(0)){H.day=0;return homeLoad(true)}if(H.day)return;
 try{const r=await W28.draws(0,1);if(H.day)return;H.total=r.total;homeMerge(r.items)}catch(e){}rh()}
'''

TAIL = r'''/* ========== 数据和倒计时（照 App：Model.updateTime / pollIfNeeded / animateDraw） ========== */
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
'''

BELL = r'''/* 消息：收藏的组合开出（App 在手机上本地算，这里一样用开奖历史本地算，看最近 480 期） */
function bellItems(){return W28.n&&S.fav.length?W28.hitsSince(S.fav,Math.max(0,W28.n-480)).slice(0,60):[]}
function hasNews(){const h=bellItems()[0];return !!h&&h.issue>+lsGet('wy28seen',0)}
function favName(k){if(k[0]=='t')return '尾'+pad(+k.slice(1));const c=W28.condition(k);return k.includes('-')&&c?c.id:pad(+k)}
function favText(k){return k[0]=='t'?'尾'+Math.floor(+k.slice(1)/10)+' 接 尾'+(+k.slice(1)%10):k.includes('-')?k.split('-').map(x=>pad(+x)).join(' - '):'和值'}
function bellSheet(){const L=bellItems();lsSet('wy28seen',W28.n);document.querySelectorAll('[data-act=bell] .dot').forEach(x=>x.remove());
 openSheet(`<div class="h2" style="margin-bottom:16px">收藏开奖</div>${L.length?`<div style="border-radius:18px;background:var(--panel);max-height:60vh;overflow:auto">${L.map(h=>`<div class="row" data-cond="${h.key}" style="cursor:pointer"><b style="font:700 14.5px Inter,NotoSC">${favName(h.key)}</b><span class="cap" style="margin-left:10px">${favText(h.key)}</span><span style="flex:1"></span><span class="cap" style="font-family:Inter">第 ${h.issue} 期</span></div>`).join('')}</div>`:`<div class="cap">${S.fav.length?'最近 480 期里收藏的组合还没开出':'还没有收藏。在分析页点「收藏」，开出时这里会提醒'}</div>`}`)}
'''


def build(kind):
    html = Path(SRC[kind]).read_text(encoding='utf-8')
    css = html[html.index('<style>') + 7:html.index('</style>')]
    js = html[html.index('<script>') + 8:html.rindex('</script>')]
    mob = kind == 'mobile'

    # --- CSS：字体先用系统字体顶上，验证码图片 ---
    css = re.sub(r'(@font-face\{[^}]*)\}', r'\1;font-display:swap}', css)
    css += '\n/* 正式版补充 */\n.capt{padding:0;overflow:hidden}.capt img{height:40px;width:auto;display:block}\n'

    # --- 数据 ---
    start = js.index('/* ========== 数据（示意） ========== */')
    end = js.index('const findCond=')
    end = js.index('\n', end) + 1
    js = js[:start] + PRELUDE.replace('__MOB__', 'true' if mob else 'false') + js[end:]
    js = rep(js, "ana:{nums:[5,22],tail:null,count:100,recs:20},user:'无忧',demo:'ok',phase:'count',maint:0,late:false,landed:null,fav:JSON.parse(localStorage.getItem('wy28fav')||'[\"0-9\",\"3-17\",\"11-12\",\"t37\"]'),secs:103,issue:3520803,",
             "ana:{nums:[5,22],tail:null,count:+lsGet('wy28count',100),recs:+lsGet('wy28recs',20)},user:null,load:'loading',phase:'count',maint:0,late:false,landed:null,get fav(){return W28.fav},secs:0,issue:0,until:null,")
    js = rep(js, "const saveFav=()=>localStorage.setItem('wy28fav',JSON.stringify(S.fav));\n", '')

    # --- 顶栏：用户名、消息红点 ---
    js = rep(js, '<span class="dot"></span>', "${hasNews()?'<span class=\"dot\"></span>':''}")
    if not mob:
        js = rep(js, '<span class="av"></span>无忧</div>', "<span class=\"av\"></span>${esc(S.user||'')}</div>")

    # --- 首页 ---
    js = rep(js, r"const DRAWS=\(\(\)=>\{.*?return base\}\)\(\);\n", '', regex=True)
    js = rep(js, r"const tm=i=>\{.*?\};\n", '', regex=True)
    homen = re.search(r'let homeN=(\d+);\n', js)
    js = js.replace(homen[0], HOME.replace('__HOMEN__', homen[1]))
    js = rep(js, 'function pageHome(){const d=DRAWS[0],sum=d[0]+d[1]+d[2];', 'function pageHome(){')
    js = rep(js, '今天已开 205 期', '${homeCap()}')
    js = rep(js, '<button class="on">今天</button><button>昨天</button><button>前天</button>',
             "${['今天','昨天','前天'].map((x,i)=>`<button data-day=\"${i}\" class=\"${H.day==i?'on':''}\">${x}</button>`).join('')}")
    js = rep(js, "${R(homeN).map(k=>{const i=k+1+(S.phase=='roll'?1:0),x=DRAWS[i],s=x[0]+x[1]+x[2];return",
             "${homeRows().map((r,k)=>{const x=r.digits,s=r.sum;return")
    js = rep(js, '${S.issue-i}', '${r.issue}')
    js = rep(js, "${tm(i-(S.phase=='roll'?1:0))}", '${r.time}')
    js = rep(js, "k==0&&S.landed==S.issue?'land':''", "k==0&&!H.day&&S.landed==S.issue?'land':''")
    js = rep(js, '${homeN<59?', '${homeMoreOK()?')
    js = rep(js, "case 'homeMore':homeN=Math.min(59,homeN+12);return render(true);",
             "case 'homeMore':homeN+=12;if(H.err)H.err=false;homeLoad();return render(true);")

    # --- 开奖卡：真实倒计时、维护、延迟 ---
    js = rep(js, "function drawCard(){const d=DRAWS[0],", "function drawCard(){const d=curDigits(),")
    js = rep(js, "${(()=>{const t=new Date(Date.now()+S.maint*1000);return pad(t.getHours())+':'+pad(t.getMinutes())})()} 恢复开奖",
             "${S.until||'--:--'} 恢复开奖")
    js = rep(js, 'style="width:${(210-S.secs)/210*100}%"', 'style="width:${Math.max(0,210-S.secs)/210*100}%"')
    js = rep(js, r"function startDraw\(\)\{.*?else render\(true\)\}\n", '', regex=True)

    # --- 条件页 ---
    js = rep(js, 'if(fOn(S.filter))L=L.filter(c=>passes(c,S.filter));', 'if(fOn(S.filter)&&filtered())L=L.filter(c=>passes(c,S.filter));')
    js = rep(js, 'return L.slice().sort((a,b)=>(b.m-a.m)*-S.condDir)}', 'return L.slice().sort((a,b)=>(b.m-a.m)*-S.condDir||(a.id<b.id?-1:1))}')
    js = rep(js, 'function fCount(){', 'function fCount(){if(!filtered()){const keep=S.filter;S.filter=F0();const l=condList();S.filter=keep;return l.length}')
    js = rep(js, "vals:stepsOf(.5,10,.5)", "vals:stepsOf(.1,10,.1)")
    js = rep(js, "vals:[null,...stepsOf(30,100,5)]", "vals:[null,...stepsOf(30,100,1)]")
    js = rep(js, "const TABHINT=['当前遗漏 ÷ 赔率',", "const TABHINT=['当前遗漏 ÷ 实际平均间隔',")
    js = rep(js, "case 'fapply':{const f=JSON.parse(JSON.stringify(FD));delete f._tab;S.filter=f;S.condShow=60;closeSheet();",
             "case 'fapply':{const f=JSON.parse(JSON.stringify(FD));delete f._tab;S.filter=f;S.condShow=60;closeSheet();W28.saveFilter(S.filter,S.condDir);")
    js = rep(js, "case 'sort':S.condDir=-S.condDir;", "case 'sort':S.condDir=-S.condDir;W28.saveFilter(S.filter,S.condDir);")
    if mob:
        js = rep(js, "${fOn(S.filter)?`<div class=\"cap\" style=\"margin:0 4px 12px\">已筛选", "${fOn(S.filter)&&filtered()?`<div class=\"cap\" style=\"margin:0 4px 12px\">已筛选")
        js = rep(js, "'验证码：算出右边的结果','text',cap)", "'验证码答案','text',cap)", count=2)  # 手机屏窄，验证码图片会挡住长提示
        js = rep(js, "case 'fclear':S.filter=F0();", "case 'fclear':S.filter=F0();W28.saveFilter(S.filter,S.condDir);")

    # --- 分析页 ---
    js = rep(js, r"function anaData\(a=S\.ana\)\{.*?\n const occ=.*?\n.*?tail\}\}\n",
             "function anaData(a=S.ana){const D=W28.analysis(a.nums,a.tail),c=a.tail!=null||a.nums.length<2?null:findCond(a.nums);\n"
             " D.id=a.tail!=null?'尾'+pad(a.tail):(c?c.id:null);return D}\n", regex=True)
    js = rep(js, 'const fmt=d=>`${pad(d.getMonth()+1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;',
             "/* 出现时间：北京时间「月-日 时:分」，没取到时先显示省略号，取到后自动补上（/api/public/draw-times） */\n"
             "const fmt=o=>{const s=W28.timeOf(o.issue);return s?s.slice(5,16):'…'};")
    js = rep(js, "fmt(o.time)", "fmt(o)", count=2)
    js = rep(js, 'pk=Math.max(...show.map(o=>o.gap))', 'pk=maxGap(show)')
    js = rep(js, 'const peak=Math.max(...data.map(o=>o.gap))', 'const peak=maxGap(data)')
    js = rep(js, ',avg=D.odds;', ',avg=D.avg;')
    # 走势图：「全部」可能有几十万根柱子，只画看得见的一段
    js = rep(js, "tr.innerHTML=data.map((o,i)=>{const t=tierP(o.p),cur=o.seq==null,h=Math.max(3,yh(o.gap));return `<i style=\"left:",
             "G.bar=(o,i)=>{const t=tierP(o.p),cur=o.seq==null,h=Math.max(3,yh(o.gap));return `<i data-i=\"${i}\" style=\"left:")
    js = rep(js, "${o.gap>k*avg?' class=\"cut\"':''}></i>`}).join('');", "${o.gap>k*avg?' class=\"cut\"':''}></i>`};G.ra=null;\n W28.loadTimes(data.slice(-200).map(o=>o.issue).concat(D.occ.slice(-S.ana.recs).map(o=>o.issue)));")
    js = rep(js, "function gcPlace(){if(!G)return;G.off=Math.max(0,Math.min(G.max,G.off));",
             "function gcBars(){const a=Math.max(0,Math.floor((G.off-G.W)/G.step)),b=Math.min(G.n,Math.ceil((G.off+2*G.W)/G.step));if(G.ra!=null&&a>=G.ra&&b<=G.rb)return;\n"
             " const A=Math.max(0,a-300),B=Math.min(G.n,b+300);G.ra=A;G.rb=B;let h='';for(let i=A;i<B;i++)h+=G.bar(G.data[i],i);document.getElementById('gct').innerHTML=h}\n"
             "function gcPlace(){if(!G)return;G.off=Math.max(0,Math.min(G.max,G.off));gcBars();")
    js = rep(js, "document.getElementById('gct').children[i].classList.add('on');",
             "document.querySelector(`#gct i[data-i=\"${i}\"]`)?.classList.add('on');")
    js = rep(js, "c.innerHTML=`<div class=\"t\">", "if(o.seq!=null&&!W28.timeOf(o.issue)){const want=i;W28.loadTimes(G.data.slice(Math.max(0,i-250),i+250).map(x=>x.issue)).then(()=>{if(G&&G.sel===want)gcCard()})}\n c.innerHTML=`<div class=\"t\">")
    js = rep(js, "function recSheet(i){const o=ANA.occ[i],", "function recSheet(i){const o=ANA.occ[i];if(o.seq!=null&&!W28.timeOf(o.issue)){const D=ANA;W28.loadTimes([o.issue]).then(()=>{if(ANA===D&&layer.querySelector('[data-recsheet=\"'+i+'\"]'))recSheet(i)})}const ")
    js = rep(js, "openSheet(`<div style=\"display:flex;align-items:center;gap:", "openSheet(`<div data-recsheet=\"${i}\" style=\"display:flex;align-items:center;gap:")
    js = rep(js, '${o.seq?`<span class="key s t1" style="width:44px;height:40px;font:800 17px Inter" data-ana="${o.next}">',
             '${o.next!=null?`<span class="key s t1" style="width:44px;height:40px;font:800 17px Inter" data-ana="${o.next}">')
    js = rep(js, "if(d.cnt){const [k,v]=d.cnt.split(':');S.ana[k]=+v;", "if(d.cnt){const [k,v]=d.cnt.split(':');S.ana[k]=+v;lsSet('wy28'+k,v);")
    js = rep(js, "case 'star':{const k=ANA.key,i=S.fav.indexOf(k);if(i<0){S.fav.push(k);toast('已收藏')}else{S.fav.splice(i,1);toast('已取消收藏')}saveFav();return render(true)}",
             "case 'star':{const saved=W28.toggleFav(ANA.key);toast(saved?'已收藏':'已取消收藏');return render(true)}")
    if not mob:
        js = rep(js, "bottom:${D.odds/pk*64}px", "bottom:${Math.min(1,D.avg/pk)*64}px")

    # --- 加载 / 空 / 失败：由真实数据状态决定 ---
    js = rep(js, "function ST(kind){const s=S.demo||'ok';", "function ST(kind){const s=kind=='ana'&&S.load=='ok'&&ANA&&!ANA.count?'empty':S.load;")
    js = rep(js, "function retry(){S.demo='loading';render(true);clearTimeout(retry.t);retry.t=setTimeout(()=>{S.demo='ok';render(true)},900)}",
             "function retry(){S.load='loading';render(true);W28.retry()}")

    # --- 登录：服务器验证码图片 + /api/login；不开放注册 ---
    js = rep(js, "const newQ=()=>{const a=1+Math.floor(Math.random()*9),b=1+Math.floor(Math.random()*9),plus=Math.random()<.6||a<b;return {t:plus?`${a} + ${b}`:`${a} − ${b}`,v:plus?a+b:a-b}};",
             "function newCaptcha(){AU.q=null;AU.cap='';if(AU.qBusy)return;AU.qBusy=1;\n"
             " W28.captcha().then(r=>{AU.q=r}).catch(e=>{AU.q=null;if(e.status==429)AU.fail=e.message}).finally(()=>{AU.qBusy=0;if(S.page=='login')render(true)})}")
    js = rep(js, "if(!AU.q)AU.q=newQ();", "if(!AU.q&&!AU.qBusy)setTimeout(newCaptcha);")
    js = rep(js, 'title="点一下换一张">${AU.q.t}</button>', 'title="点一下换一张">${AU.q?`<img src="${AU.q.image}" alt="验证码">`:\'…\'}</button>')
    js = rep(js, "登录失败，请检查网络后重试</div>`:''}", "${esc(AU.fail)}</div>`:''}")
    js = rep(js, r"\n :`\$\{authField\('user',AIC\.user,'账号：4～16.*?注册并登录</button>`\}", "\n :''}", regex=True)
    start = js.index('function authSubmit(){')
    end = js.index('function bindAuth(){')
    js = js[:start] + r'''function authSubmit(){const e={},u=AU.user.trim();
 if(!u)e.user='请输入账号';if(!AU.pw)e.pw='请输入密码';
 if(AU.cap.trim()==='')e.cap='请输入验证码';else if(!AU.q)e.cap='验证码还没加载出来，点右边换一张';
 AU.err=e;AU.fail=false;if(Object.keys(e).length)return render(true);
 const btn=document.querySelector('.cta');btn.classList.add('busy');btn.innerHTML='<i class="spin"></i>登录中';
 W28.login(u,AU.pw,AU.remember,AU.q.id,AU.cap.trim()).then(user=>{Object.assign(AU,{pw:'',cap:'',err:{},q:null,fail:false});signedIn(user);location.hash='home';render();setTimeout(()=>toast('登录成功'),50)})
  .catch(err=>{if(err.status==401)AU.err={pw:err.message};else if(err.status==400&&/验证码/.test(err.message))AU.err={cap:err.message+'，已换一张'};
   else AU.fail=err.status==0?'登录失败，请检查网络后重试':err.message;newCaptcha();render(true)})}
''' + js[end:]
    js = rep(js, "AU.q=newQ();AU.cap='';return render(true);", "newCaptcha();return render(true);")
    js = rep(js, "if(p=='login'&&p!=S.page){AU.err={};AU.q=newQ()}", "if(p=='login'&&p!=S.page){AU.err={};newCaptcha()}")
    js = rep(js, "case 'au-forgot':return toast('忘记密码：正式版接短信或联系客服');", "case 'au-forgot':return toast('忘记密码请联系管理员重置');")
    js = rep(js, "case 'logout':document.getElementById('memenu')?.remove();S.user=null;AU.fail=false;location.hash='login';return;",
             "case 'logout':document.getElementById('memenu')?.remove();W28.logout().then(()=>{S.user=null;AU.fail=false;location.hash='login'});return;")

    # --- 去掉原型专用的「预览状态」 ---
    js = rep(js, r'<div class="cap" style="padding:6px 14px 6px;font-size:11.5px;border-top:1px solid var\(--line\)">预览状态（原型用）</div>.*?data-dfx="\$\{x\[0\]\}">\$\{x\[1\]\}</span>`\)\.join\(\'\'\)\}</div>', '', regex=True)
    js = rep(js, r"\n const dx=e\.target\.closest\('\[data-dfx\]'\);.*?\n", "\n", regex=True)
    js = rep(js, r" const dm=e\.target\.closest\('\[data-demo\]'\);.*?\n", "", regex=True)

    # --- 消息、日期切换、点消息进分析 ---
    js = rep(js, "case 'bell':return toast('暂无新消息')", "case 'bell':return bellSheet()")
    js = rep(js, "[data-close]');if(!el)return;", "[data-close],[data-day]');if(!el)return;")
    js = rep(js, "if(d.go)return go(d.go);", "if(d.go)return go(d.go);\n if(d.day!=null){H.day=+d.day;homeN=MOB?10:8;homeLoad(true);return render(true)}")
    js = rep(js, "if(d.cond){if(d.cond[0]=='t')return analyse", "if(d.cond){closeSheet();if(d.cond[0]=='t')return analyse")
    js = rep(js, "/* ========== 渲染与路由 ========== */", BELL + "/* ========== 渲染与路由 ========== */")

    # --- 倒计时和启动 ---
    start = js.index('// 倒计时（示意）')
    js = js[:start] + TAIL

    for leftover in ('DRAWS', 'S.demo', 'newQ', 'mkRnd', 'saveFav', 'startDraw', 'dfx(', 'CUR[', 'oddsOf'):
        if leftover in js:
            raise SystemExit(f'{kind}: leftover {leftover!r}')
    (OUT / f'{kind}.css').write_text(css, encoding='utf-8')
    (OUT / f'{kind}.js').write_text("'use strict';\n" + js.strip() + '\n', encoding='utf-8')
    print(kind, len(css), len(js))


if __name__ == '__main__':
    for k in SRC:
        build(k)
