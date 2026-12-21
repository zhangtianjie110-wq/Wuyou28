"""电脑版定稿（/mnt/project-files/redesign/电脑版定稿/index.html）拆成正式前端 desktop.js / desktop.css。
原型里第二段 <script> 是条件页排序的几种方案，只留定稿那一种（vR / r6 / LV=2），整理成 pageCond 放回第一段。
接着套用 build.py 原来那套「示意数据换真实数据」的替换，再做定稿新加的部分（左侧图标栏、消息页、我的页、翻页）。"""
import re, sys
from pathlib import Path
from build import rep, PRELUDE, TAIL, BELL

SRC = '/mnt/project-files/redesign/电脑版定稿/index.html'
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else 'webapp/web')

def build(js, css):
    kind = 'desktop'
    mob = kind == 'mobile'

    # --- CSS：字体先用系统字体顶上，验证码图片 ---
    css = re.sub(r'(@font-face\{[^}]*)\}', r'\1;font-display:swap}', css)
    css += '\n/* 正式版补充 */\n.capt{padding:0;overflow:hidden}.capt img{height:40px;width:auto;display:block}\n'

    # --- 数据 ---
    start = js.index('/* ========== 数据（示意） ========== */')
    end = js.index('const findCond=')
    end = js.index('\n', end) + 1
    js = js[:start] + PRELUDE.replace('__MOB__', 'true' if mob else 'false') + js[end:]
    js = rep(js, "ana:{nums:[5,22],tail:null,count:100,recs:50},user:'无忧',demo:'ok',phase:'count',maint:0,late:false,landed:null,fav:JSON.parse(localStorage.getItem('wy28fav')||'[\"0-9\",\"3-17\",\"11-12\",\"t37\"]'),secs:103,issue:3520803,",
             "ana:{nums:[5,22],tail:null,count:+lsGet('wy28count',100),recs:+lsGet('wy28recs',50)},user:null,load:'loading',phase:'count',maint:0,late:false,landed:null,get fav(){return W28.fav},secs:0,issue:0,until:null,")
    js = rep(js, "const saveFav=()=>localStorage.setItem('wy28fav',JSON.stringify(S.fav));\n", '')

    # --- 顶栏：用户名、消息红点 ---
    js = rep(js, '<span class="dot"></span>', "${hasNews()?'<span class=\"dot\"></span>':''}")


    # --- 首页：开奖历史接 /api/public/draws，今天一页 30 期翻页 ---
    a = js.index('const DRAWS='); b = js.index('/* ========== 遗漏页')
    p0 = js.index('function pager(', a); p1 = js.index('\nfunction pageHome(', p0)
    js = js[:a] + HOME_PAGED + js[p0:p1 + 1] + HOME_BODY + js[b:]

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
    js = rep(js, "c.className='gc-card tv'+TV;c.innerHTML=", "if(o.seq!=null&&!W28.timeOf(o.issue)){const want=i;W28.loadTimes(G.data.slice(Math.max(0,i-250),i+250).map(x=>x.issue)).then(()=>{if(G&&G.sel===want)gcCard()})}\n c.className='gc-card tv'+TV;c.innerHTML=")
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
    js = rep(js, "[data-close],[data-hday],[data-hpg]');if(!el)return;", "[data-close],[data-hpg]');if(!el)return;")
    js = rep(js, "\n if(d.hday!=null){H.day=+d.hday;H.pg=1;return render(true)}", "")
    js = rep(js, "if(d.hpg){H.pg=+d.hpg;render(true);", "if(d.hpg){H.pg=+d.hpg;homeLoad();render(true);")
    js = rep(js, "case 'condMore':S.condShow+=60;return render(true);", "case 'homeRetry':homeLoad();return render(true);")
    js = rep(js, "if(d.cond){if(d.cond[0]=='t')return analyse", "if(d.cond){closeSheet();if(d.cond[0]=='t')return analyse")
    js = rep(js, "/* ========== 渲染与路由 ========== */", BELL + "/* ========== 渲染与路由 ========== */")

    # --- 倒计时和启动 ---
    start = js.index('// 倒计时（示意）')
    js = js[:start] + TAIL

    return js, css


HOME_PAGED = r"""/* 首页开奖历史：/api/public/draws 取今天（北京时间）的开奖，一页 30 期，翻页。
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
"""

HOME_BODY = r"""function homeBody(){const cols='1fr 1fr 1.6fr 1fr 1fr',n=Math.max(1,Math.ceil(homeCount()/HPG));if(H.pg>n)H.pg=n;
 const rows=homeList().slice((H.pg-1)*HPG,H.pg*HPG);
 const msg=t=>`<div class="cap" style="text-align:center;padding:40px 0 30px">${t}</div>`;
 const body=rows.length?rows.map((r,k)=>{const x=r.digits,sm=r.sum,land=H.pg==1&&k==0&&S.landed==S.issue;return `<div class="${land?'land':''}" style="display:grid;grid-template-columns:${cols};align-items:center;justify-items:center;text-align:center;height:66px;margin:0 34px;${k?'border-top:1px solid var(--line)':''}">
  <span class="num" style="font-size:15px">${r.issue}</span><span class="num" style="font-size:14px;color:var(--muted);font-weight:500">${r.time.slice(0,5)}</span>
  <span style="display:flex;gap:8px;align-items:center">${x.map(v=>`<span class="key s" style="width:44px;height:42px;font:700 19px Inter;color:var(--ink2);cursor:default">${v}</span>`).join('<span class="op" style="font-size:16px;width:12px">+</span>')}</span>
  <span><span class="key s" style="width:56px;height:42px;font:800 19px Inter;color:var(--ink);cursor:default">${pad(sm)}</span></span><span>${combo(sm)}</span></div>`}).join('')
  :H.err?msg('没取到开奖记录，<button class="lnk" data-act="homeRetry">点这里重试</button>'):H.busy||H.total==null?msg('加载中…'):!homeCount()?msg('今天还没有开奖记录'):msg('加载中…');
 return `<section class="glass" id="hist" style="padding:0 0 10px;margin-top:28px"><div class="hhead"><span class="h2" style="font-size:20px">开奖历史</span></div>
 <div style="display:grid;grid-template-columns:${cols};margin:8px 34px 4px;justify-items:center;text-align:center" class="th"><span>期号</span><span>时间</span><span>号码</span><span>和值</span><span>组合</span></div>
 ${body}</section>${n>1?pager(n,H.pg):''}`}
function pageHome(){return `<div class="wrap">${ST('home')??`${drawCard()}${homeBody()}`}</div>`}
"""

COND_PAGE = r"""/* ========== 条件页（定稿：标签居中、首号 28 键、排序只切高低、8 列小卡片每页 48 个） ========== */
const nm=c=>c.tail!=null?'尾'+c.id:c.id;
const AR=d=>`<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">${d<0?'<path d="M12 5v14M6 13l6 6 6-6"/>':'<path d="M12 19V5M6 11l6-6 6 6"/>'}</svg>`;
function pageCond(){const L=condList(),k=S.condKind,per=48,n=Math.max(1,Math.ceil(L.length/per)),p=Math.min(S.cpg||1,n);
 const tabs=`<div class="pills glass">${[[2,'二串'],[3,'三串'],['tail','尾数'],['fav','收藏']].map(t=>`<button data-ck="${t[0]}" class="${k==t[0]?'on':''}">${t[1]}</button>`).join('')}</div>`;
 const first=(k==2||k==3)?`<div class="glass rfirst">${R(28).map(i=>`<span class="key s ${S.condFirst==i?'t1':''}" data-first="${i}" style="height:36px;font:700 14px Inter;border-radius:10px;${S.condFirst==i?'':'color:var(--ink2)'}">${pad(i)}</span>`).join('')}</div>`:'<div style="height:14px"></div>';
 const top=`<div class="toolbar glass bar1" style="display:grid;grid-template-columns:1fr auto 1fr;position:relative;z-index:50"><span></span>${tabs}<span style="display:flex;gap:10px;justify-content:flex-end"><button class="btn glass ${fOn(S.filter)&&filtered()?'on':''}" data-act="filter">${IC.filter}筛选</button><button class="btn glass" data-act="sort">${IC.sort}排序<span style="display:flex;color:var(--blue)">${AR(S.condDir)}</span></button></span></div>${first}`;
 const K=c=>{const t=tierM(c.m);return `<div class="key ${t?'t'+t:''} kc h2" data-cond="${c.key}"><div class="k1" style="font-size:20px">${nm(c)}</div><div class="k2" style="font-size:14px;margin-top:4px">${Math.round(c.m*100)}%</div></div>`};
 return `<div class="wrap">${top}${ST('cond')??(L.length?`<div class="kg" style="grid-template-columns:repeat(8,1fr);gap:16px 14px">${L.slice((p-1)*per,p*per).map(K).join('')}</div>${n>1?pager(n,p,'c'):''}`
  :`<section class="glass" style="padding:60px;text-align:center"><div class="h2">${k=='fav'?'还没有收藏':'没有符合的条件'}</div><div class="cap" style="margin-top:8px">${k=='fav'?'在分析页点「收藏」，这里就会出现':'换个首号或者放宽筛选试试'}</div></section>`)}</div>`}
"""


def prepare(html):
    """取第一段 <script> 和两段 <style>；条件页换成定稿那一版。"""
    s1 = html.index('<style>'); css = html[s1 + 7:html.index('</style>', s1)]
    s2 = html.index('<style>', html.index('</script>')); css2 = html[s2 + 7:html.index('</style>', s2)]
    j1 = html.index('<script>'); js = html[j1 + 8:html.index('</script>', j1)]
    # 第二段样式里的 .tg 是没用上的开关样式，会盖掉首页「大单」这类组合标签
    css2 = rep(css2, r'\.tg\{width:46px.*?\.tg\.on i\{left:21px\}\n', '', regex=True)
    css += '\n/* ===== 定稿：左侧图标栏、条件卡片、消息页、我的页 ===== */\n' + css2
    a = js.index('/* ========== 条件页'); b = js.index('/* ========== 分析页')
    c = js.index('function pageCond(')
    js = js[:c] + COND_PAGE + js[b:]
    js = js[:a] + js[a:].replace('/* ========== 条件页（#1 键帽网格） ========== */\n', '', 1)
    # 原型里第二段 script 的翻页点击（条件 c / 消息 m / 出现记录 r）搬过来
    js = rep(js, '/* ========== 渲染与路由 ========== */', r"""document.addEventListener('click',e=>{const b=e.target.closest('[data-pgk]');if(b){e.stopPropagation();const [k,v]=b.dataset.pgk.split(':');if(k=='c')S.cpg=+v;else if(k=='m')S.mpg=+v;else S.rpg=+v;render(true);const t=document.querySelector(k=='c'?'.kg':k=='m'?'.mrow':'[data-rec]');if(t&&t.getBoundingClientRect().top<0)t.scrollIntoView({block:'center'});return}
 if(e.target.closest('[data-ck],[data-first],[data-act=sort]'))S.cpg=1;if(e.target.closest('[data-cnt],[data-seg]'))S.rpg=1},true);
/* ========== 渲染与路由 ========== */""")
    return js, css

MSG_PAGE = r"""/* ========== 消息页 ==========
   收藏开奖：收藏的组合开出（和 App 一样用开奖历史在本地算，看最近 480 期）。
   打开消息页时，之前的算已读；「全部删除」记下当时的期号，之前的不再显示（都存在这台电脑的浏览器里）。
   系统通知：服务器还没有通知接口，先显示空状态。 */
__ICONS__
function favTier(k){if(k[0]=='t'){const c=TAILS[+k.slice(1)];return c?tierM(c.m):0}if(!k.includes('-')){const x=MISS[+k];return x?tierP(x.p):0}const c=W28.condition(k);return c?tierM(c.m):0}
function msgItems(){const cut=+lsGet('wy28msgcut',0);return bellItems().filter(h=>h.issue>cut)}
function msgEnter(){S.msgSeen=+lsGet('wy28seen',0);if(W28.n)lsSet('wy28seen',W28.n)}
const mfmt=s=>{if(!s)return '…';const [d,t]=s.split(' '),hm=t.slice(0,5);if(d==W28.beijingDay(0))return hm;const [,m,dd]=d.split('-');return (+m)+'月'+(+dd)+'日 '+hm};
function pageMsg(){const sys=S.msgKind=='sys',all=sys?[]:msgItems();
 const top=`<div class="toolbar glass bar1" style="display:grid;grid-template-columns:1fr auto 1fr"><span></span><div class="pills glass"><button data-mk="fav" class="${sys?'':'on'}">收藏开奖</button><button data-mk="sys" class="${sys?'on':''}">系统通知</button></div><span style="display:flex;justify-content:flex-end"><button class="btn glass" data-mx="delall" ${all.length?'':'style="opacity:.45;pointer-events:none"'}>${MIC.trash}全部删除</button></span></div>`;
 if(sys)return `<div class="wrap">${top}${MEMPTY('没有系统通知')}</div>`;
 if(!all.length)return `<div class="wrap">${top}${MEMPTY(S.fav.length?'没有消息。收藏的号码开出时会在这里提醒':'还没有收藏。在分析页点「收藏」，开出时会在这里提醒')}</div>`;
 const N=Math.ceil(all.length/20),P=Math.min(S.mpg||1,N),L=all.slice((P-1)*20,P*20);
 const want=L.map(m=>m.issue).filter(i=>!W28.timeOf(i));if(want.length)W28.loadTimes(want).then(()=>{if(S.page=='msg')render(true)});
 return `<div class="wrap">${top}<section class="glass" style="padding:6px 0">${L.map(m=>`<div class="mrow" data-mgo="${m.key}" style="cursor:pointer">${m.issue>(S.msgSeen||0)?'<i class="mdot"></i>':''}<span class="key s mcap t${favTier(m.key)}">${favCap(m.key)}</span><div style="flex:1;min-width:0"><div class="mt">收藏的${favKind(m.key)}开出了</div><div class="md">第 ${m.issue} 期</div></div><span class="mtm">${mfmt(W28.timeOf(m.issue))}</span></div>`).join('')}</section>${N>1?pager(N,P,'m'):''}</div>`}
"""

ME_PAGE = r"""/* ========== 我的页 ==========
   账号、会员到期：/api/session；昵称：/api/account、/api/account/profile；
   改密码：/api/settings/password；邀请码、用户管理只有管理员能看（/api/admin/*）。 */
const ME={profile:null,inv:null,newCode:'',busy:false};
const isAdmin=()=>W28.user&&W28.user.role=='admin';
function meLoad(){if(!S.user)return;
 W28.api('/api/account').then(r=>{ME.profile=r.profile;if(S.page=='me')render(true)}).catch(()=>{});
 if(isAdmin())W28.api('/api/admin/invitations').then(r=>{ME.inv=r.items;if(S.page=='me')render(true)}).catch(()=>{})}
const ymd=t=>{const d=new Date(t*1000+8*3600000);return d.getUTCFullYear()+'年'+(d.getUTCMonth()+1)+'月'+d.getUTCDate()+'日'};
const md=t=>{const d=new Date(t*1000+8*3600000);return (d.getUTCMonth()+1)+'月'+d.getUTCDate()+'日'};
function invRows(){const now=Date.now()/1000;return (ME.inv||[]).map(v=>{const used=!!v.used_by,dead=!used&&v.expires<=now;
 return {c:'#'+v.id,s:used?'已使用':dead?'已过期':'未使用',d:used?v.used_by+' 注册':dead?md(v.expires)+' 过期':'还剩 '+Math.max(1,Math.ceil((v.expires-now)/86400))+' 天'}})}
function pageMe(){const u=W28.user||{},nick=ME.profile?.nickname||S.user||'',now=Date.now()/1000,vip=u.vip_expires>now,days=vip?Math.ceil((u.vip_expires-now)/86400):0,admin=isAdmin();
 const row=(a,b,act,extra='')=>`<div class="row mrw" ${act?`data-mx="${act}" style="cursor:pointer"`:''}><span class="mk">${a}</span><span style="flex:1"></span>${b}${act?'<span class="mgo">'+MIC.chev+'</span>':''}${extra}</div>`;
 const inv=invRows(),invited=(ME.inv||[]).filter(v=>v.used_by).length;
 const stats=[['收藏',S.fav.length,'个','fav'],['会员剩余',days,'天','']].concat(admin?[['已邀请',invited,'人','']]:[]);
 return `<div class="wrap">
 <section class="glass mhero"><span class="av" style="width:76px;height:76px;flex:none"></span><div style="flex:1;min-width:0"><div style="display:flex;align-items:center;gap:10px"><b style="font:800 24px Inter,NotoSC">${esc(nick)}</b>${admin?'<span class="vipb">管理员</span>':vip?'<span class="vipb">会员</span>':''}</div><div class="cap" style="margin-top:6px;font-size:14px">账号 ${esc(u.username||S.user||'')}　${admin?'管理员账号':vip?'会员到期 '+ymd(u.vip_expires):'还没有开通会员'}</div></div>${admin?'':`<button class="key t1 mbtn" data-mx="renew">${vip?'续费':'开通'}</button>`}</section>
 <div class="grid" style="grid-template-columns:repeat(${stats.length},1fr);gap:16px;margin:0 0 24px">${stats.map(x=>`<div class="key mstat" ${x[3]?'data-mx="favs" style="cursor:pointer"':''}><div class="k1">${x[1]}<small>${x[2]}</small></div><div class="k2">${x[0]}</div></div>`).join('')}</div>
 <div class="mh">账号安全</div><section class="glass mbox">${row('昵称',`<b class="mv">${esc(nick)}</b>`,'nick')}${row('登录密码','<b class="mv">修改</b>','pwd')}</section>
 ${admin?`<div class="mh" style="display:flex;align-items:center">邀请码<span style="flex:1"></span><button class="btn glass" data-mx="geninv" style="height:34px;font-size:12.5px">生成邀请码</button></div><section class="glass mbox">${ME.newCode?`<div class="row mrw"><b class="mcode" style="width:auto;letter-spacing:.02em;font-size:14px">${esc(ME.newCode)}</b><span class="mst on" style="margin-left:12px">新生成</span><span style="flex:1"></span><span class="cap">只显示这一次，请复制保存</span><button class="btn glass" data-mx="copyinv" style="height:32px;font-size:12.5px;margin-left:12px">复制</button></div>`:''}${inv.length?inv.slice(0,8).map(v=>`<div class="row mrw"><b class="mcode">${v.c}</b><span class="mst ${v.s=='未使用'?'on':''}">${v.s}</span><span style="flex:1"></span><span class="cap">${esc(v.d)}</span></div>`).join(''):ME.newCode?'':`<div class="row mrw"><span class="cap">${ME.inv?'还没有邀请码':'加载中…'}</span></div>`}</section>
 <div class="mh">管理</div><section class="glass mbox">${row('用户管理','<b class="mv">打开</b>','users')}</section>`:''}
 <div style="display:flex;justify-content:center;margin:28px 0 8px"><button class="key mbtn" data-act="logout" style="color:#e5362c;width:200px">退出登录</button></div></div>`}
function pwdSheet(err=''){openSheet(`<div class="h2" style="margin-bottom:18px">修改密码</div><form id="pwdf" style="display:grid;gap:12px">${[['cur','当前密码'],['pw','新密码（10～64 个字符）'],['pw2','再输一次新密码']].map(p=>`<label class="fld"><input id="pf-${p[0]}" type="password" placeholder="${p[1]}" maxlength="256" autocomplete="off"></label>`).join('')}${err?`<div class="err-t">${esc(err)}</div>`:''}</form><div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:20px"><button class="key mbtn" data-close="1" style="width:auto">取消</button><button class="key t1 mbtn" data-mx="pwdok" style="width:auto">确定</button></div>`)}
function nickSheet(err=''){openSheet(`<div class="h2" style="margin-bottom:18px">修改昵称</div><label class="fld"><input id="nick" value="${esc(ME.profile?.nickname||S.user||'')}" maxlength="20"></label>${err?`<div class="err-t">${esc(err)}</div>`:''}<div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:20px"><button class="key mbtn" data-close="1" style="width:auto">取消</button><button class="key t1 mbtn" data-mx="nickok" style="width:auto">确定</button></div>`)}
function pwdSave(){const v=k=>document.getElementById('pf-'+k).value,p=v('pw');
 const err=!v('cur')?'请输入当前密码':p.length<10||p.length>64?'新密码需要 10～64 个字符':p!==p.trim()?'密码不能以空格开头或结尾':p!==v('pw2')?'两次输入的新密码不一致':'';
 if(err)return pwdSheet(err);
 W28.api('/api/settings/password',{method:'POST',body:{current_password:v('cur'),new_password:p}}).then(()=>{closeSheet();toast('密码已修改，请重新登录');setTimeout(()=>W28.logout().then(()=>{S.user=null;location.hash='login'}),1200)}).catch(e=>pwdSheet(e.message))}
function nickSave(){const n=document.getElementById('nick').value.trim();if(!n)return nickSheet('请输入昵称');
 W28.api('/api/account/profile',{method:'POST',body:{nickname:n}}).then(r=>{ME.profile=r.profile;closeSheet();render(true);toast('昵称已修改')}).catch(e=>nickSheet(e.message))}
document.addEventListener('click',e=>{const mk=e.target.closest('[data-mk]');if(mk){S.msgKind=mk.dataset.mk;S.mpg=1;return render()}
 const mg=e.target.closest('[data-mgo]');if(mg){const k=mg.dataset.mgo;if(k[0]=='t')return analyse([],+k.slice(1));return analyse(k.split('-').map(Number))}
 const x=e.target.closest('[data-mx]');if(!x)return;const v=x.dataset.mx;
 if(v=='delall'){if(W28.n)lsSet('wy28msgcut',W28.n);S.mpg=1;render(true);return toast('已全部删除')}
 if(v=='pwd')return pwdSheet();if(v=='nick')return nickSheet();
 if(v=='pwdok')return pwdSave();if(v=='nickok')return nickSave();
 if(v=='geninv'){if(ME.busy)return;ME.busy=true;return W28.api('/api/admin/invitations',{method:'POST'}).then(r=>{ME.newCode=r.code;toast('邀请码已生成');meLoad()}).catch(e=>toast(e.message)).finally(()=>{ME.busy=false;render(true)})}
 if(v=='copyinv'){try{navigator.clipboard.writeText(ME.newCode).then(()=>toast('邀请码已复制'),()=>toast('复制失败，请手动选中复制'))}catch(err){toast('复制失败，请手动选中复制')}return}
 if(v=='renew')return toast('开通或续费会员请联系管理员');
 if(v=='users')return W28Account.open('users');if(v=='favs'){S.condKind='fav';return go('cond')}});
function pageEnter(){if(S.page=='msg')msgEnter();if(S.page=='me')meLoad()}
"""


def finish(js):
    """定稿新加的部分接真实数据：消息页、我的页、图标栏红点、登录页的邀请码注册。"""
    a = js.index('/* ========== 消息页 ========== */'); b = js.index('/* ========== 我的页 ========== */')
    icons = '\n'.join(l for l in js[a:b].split('\n') if l.startswith(('const MSV=', 'const MIC=', 'const favCap=', 'const favKind=', 'const MEMPTY=')))
    assert icons.count('\n') == 4, icons[:200]
    c = js.index("if(v=='favs')return go('ana')});\n", b) + len("if(v=='favs')return go('ana')});\n")
    js = js[:a] + MSG_PAGE.replace('__ICONS__', icons) + ME_PAGE + js[c:]
    js = rep(js, "${[...MSGS,...SYSMSG].some(m=>!m.read)?'<i></i>':''}", "${hasNews()?'<i></i>':''}")
    js = rep(js, "S.page=PAGES[p]?p:'home';closeSheet();render();", "S.page=PAGES[p]?p:'home';closeSheet();pageEnter();render();")
    js = rep(js, "function signedIn(user){S.user=user.username;", "function signedIn(user){S.user=user.username;setTimeout(pageEnter);")
    # 登录页：有邀请码的人可以注册（W28Account，见 account.js）
    js = rep(js, '<button class="cta" type="submit" style="margin-top:6px">登录</button>\n',
             '<button class="cta" type="submit" style="margin-top:6px">登录</button>\n  <div style="text-align:center;font:500 13.5px NotoSC;color:var(--ink2)">有邀请码？<button type="button" class="lnk" data-act="au-reg">注册账号</button></div>\n')
    js = rep(js, "case 'me':return meMenu(el);", "case 'me':return meMenu(el);\n  case 'au-reg':return W28Account.register();")
    # 只留定稿的图标栏，不要原型里切换导航样式的开关
    js = rep(js, r" if\(NAV=='side'\)return `<aside class=\"sn glass\">.*?</aside>`;\n", '', regex=True)
    js = rep(js, "let NAV=new URLSearchParams(location.search).get('nav')||'rail';", "const NAV='rail';")
    js = rep(js, r"\ndocument\.addEventListener\('click',e=>\{const b=e\.target\.closest\('\[data-nav\]'\).*?\n", "\n", regex=True)
    js = rep(js, r"\ndocument\.addEventListener\('click',e=>\{const b=e\.target\.closest\('\[data-tv\]'\).*?\n", "\n", regex=True)
    # 首页点和值不进分析页（开奖卡的和值球、开奖历史的和值键都不跳）
    js = rep(js, "${i==3?'cursor:pointer;':''}--dl:${(3-i)*.12}s\" ${i==3&&!drawing?`data-ana=\"${sum}\"`:''}>", "--dl:${(3-i)*.12}s\">")
    # 翻页只留按钮，居中，不写「共 N 页」
    js = rep(js, '${k(\'›\',p+1,0,p>=n)}<span class="cap pgall">共 ${n} 页</span></div>`}', "${k('›',p+1,0,p>=n)}</div>`}")
    js = js.replace('/* ========== 加载 / 空 / 失败（原型里从头像菜单「预览状态」切换） ========== */', '/* ========== 加载 / 空 / 失败 ========== */')
    return js


TOP_NAV = """function sideNav(){const T=[['home','首页'],['miss','遗漏'],['cond','条件'],['ana','分析']];
 return `<header class="tn"><span><a href="#me" class="tn-c glass ${S.page=='me'?'on':''}" title="我的"><span class="av"></span></a></span><nav class="tn-pill glass">${T.map(([k,n])=>`<a href="#${k}" class="${S.page==k?'on':''}">${nic(k,18)}${n}</a>`).join('')}</nav><span style="display:flex;justify-content:flex-end"><a href="#msg" class="tn-c tn-bell glass ${S.page=='msg'?'on':''}" title="消息">${IC.bell||''}${hasNews()?'<i></i>':''}</a></span></header>`}"""

TOP_CSS = """
/* ===== R103：顶部菜单「悬浮胶囊」（左上头像进我的，右上铃铛进消息；顶栏和内容同宽 1000 居中，页面布局不变） ===== */
.av{background:url(avatar.jpg) center/cover no-repeat,#fff}
.lay.top{display:block;padding-top:24px}.lay.top>main{padding-top:0;flex:none}
.tn{width:1000px;max-width:calc(100vw - 160px);margin:0 auto 24px;display:grid;grid-template-columns:1fr auto 1fr;align-items:center;position:relative;z-index:20}
.tn-c{width:58px;height:58px;border-radius:50%!important;display:inline-flex;align-items:center;justify-content:center;position:relative;text-decoration:none;cursor:pointer;color:var(--ink2)}
.tn-c .av{width:44px;height:44px}
.tn-bell svg{width:22px;height:22px}
.tn-bell i{position:absolute;right:11px;top:10px;width:9px;height:9px;border-radius:50%;background:#e5362c;box-shadow:0 0 0 2px #fff}
.tn-c.on{box-shadow:0 0 0 3px #fff,0 0 0 5px var(--blue)}
.tn-pill{border-radius:999px!important;padding:6px;display:flex;gap:6px}
.tn-pill a{width:96px;height:46px;border-radius:999px;display:flex;align-items:center;justify-content:center;gap:7px;font:700 15px NotoSC;color:var(--ink2);text-decoration:none;cursor:pointer}
.tn-pill a:not(.on):hover{color:var(--blue)}
.tn-pill a.on{background:var(--t1);color:#fff;box-shadow:0 3px 0 var(--s1),0 8px 16px -6px rgba(10,95,224,.5)}
"""


def top_nav(js, css):
    """R103：左侧图标栏换成顶部「悬浮胶囊」菜单，页面布局不动。"""
    a = js.index('function sideNav(){'); b = js.index('</aside>`}', a) + len('</aside>`}')
    js = js[:a] + TOP_NAV + js[b:]
    js = rep(js, "const NAV='rail';", "const NAV='top';")
    return js, css + TOP_CSS


html = Path(SRC).read_text(encoding='utf-8')
js, css = prepare(html)
js, css = build(js, css)
js = finish(js)
js, css = top_nav(js, css)
for leftover in ('DRAWS', 'S.demo', 'newQ', 'mkRnd', 'saveFav', 'startDraw', 'dfx(', 'CUR[', 'oddsOf', 'MSGS', 'SYSMSG', 'INV[', 'INV.', 'wuyou888', '原型'):
    if leftover in js:
        raise SystemExit(f'desktop: leftover {leftover!r}: '+js[max(0,js.index(leftover)-150):js.index(leftover)+60])
(OUT / 'desktop.css').write_text(css, encoding='utf-8')
(OUT / 'desktop.js').write_text("'use strict';\n" + js.strip() + '\n', encoding='utf-8')
print('desktop', len(css), len(js))
