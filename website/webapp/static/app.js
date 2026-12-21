'use strict';

const $ = (q, root=document) => root.querySelector(q);
const $$ = (q, root=document) => [...root.querySelectorAll(q)];
const esc = v => String(v ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = v => Number(v||0).toLocaleString('zh-CN',{useGrouping:false,maximumFractionDigits:0,roundingMode:'trunc'});
const paths = {
  eye:'<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  copy:'<rect x="8" y="8" width="12" height="13" rx="1"/><path d="M16 5V3H3v14h2"/>',
  download:'<path d="M12 3v12m-4-4 4 4 4-4M4 17v4h16v-4"/>',
  delete:'<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/>',
  settings:'<path d="m9 3-1 3-3 1-2 3 2 2-1 3 2 3 3-1 2 3h3l1-3 3-1 2-3-2-2 1-3-2-3-3 1-2-3Z"/><circle cx="11.5" cy="11.5" r="3"/>',
  analysis:'<path d="M4 20V10m8 10V4m8 16v-7M2 21h20"/>',
  trends:'<path d="M3 3v18h18M6 15l5-6 4 3 6-7"/>',
  omissions:'<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2M4 4l2 2"/>',
  'combination-backtest':'<path d="M3 11a9 9 0 1 1 2.6 7M3 4v7h7m2-4v5l3 2"/>',
  profile:'<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',
  logout:'<path d="M9 4H4v16h5m5-13 5 5-5 5M8 12h12"/>',
  empty:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h5m-5 4h3"/>'
};
paths['combination-analysis']='<path d="M17.5 10.5a7 7 0 1 1-14 0a7 7 0 1 1 14 0m-2 5 5 5M7.5 12v-2M10.5 12V7M13.5 12V9"/>';
const icon = name => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]||paths.empty}</svg>`;
const pages={trends:'走势图',omissions:'遗漏','combination-analysis':'条件中心','combination-backtest':'条件分析','combination-simulation':'条件中心',profile:'个人中心',vip:'开通VIP'};
const isCombinationPage=route=>['combination-analysis','combination-backtest','combination-simulation'].includes(route);
const state={csrf:'',user:null,overview:null,route:'trends',epoch:0,trends:{limit:100}};
let accountRead=null;
let routeReadController=null,routeReadApi=null;
const sessionChangeKey='wuyou28:session-change:v1';
let sessionSyncVersion=0;
function announceSessionChange(){
  try{localStorage.setItem(sessionChangeKey,crypto.randomUUID());}catch(_){}
}
async function synchronizeSession(){
  const version=++sessionSyncVersion;
  clearAccountView();
  $('#page').replaceChildren();
  $('#app').hidden=true;$('#login-screen').hidden=true;
  const epoch=state.epoch;
  try{
    const session=await api('/api/session');
    if(version!==sessionSyncVersion||epoch!==state.epoch)return;
    state.csrf=session.csrf;state.user=session.user;
    if(authMode())history.replaceState(null,'',location.pathname+location.search+authReturnHash);
    showApp();
    void loadOverview().catch(()=>{});
    await renderRoute();
  }catch(error){
    if(version===sessionSyncVersion&&epoch===state.epoch)showGuest();
  }
}
window.addEventListener('storage',event=>{if(event.key===sessionChangeKey)void synchronizeSession();});
window.addEventListener('pageshow',event=>{if(event.persisted)void synchronizeSession();});
function cancelRouteReads(){routeReadController?.abort();routeReadController=null;routeReadApi=null;}
function beginRouteReads(){
  cancelRouteReads();
  const controller=new AbortController();routeReadController=controller;
  // Capture the owning route now. A late continuation must never borrow the
  // next route's signal. Writes and shared account reads stay separate.
  const read=(url,options={})=>{
    if((options.method||'GET').toUpperCase()!=='GET')return api(url,options);
    const signal=options.signal?AbortSignal.any([controller.signal,options.signal]):controller.signal;
    return api(url,{...options,signal});
  };
  routeReadApi=read;return read;
}
function readAccount(){
  const scope=state.csrf,identity=state.user?.id;
  if(accountRead?.scope===scope&&accountRead.identity===identity)return accountRead.promise;
  const request={scope,identity};
  request.promise=api('/api/account').finally(()=>{if(accountRead===request)accountRead=null;});
  accountRead=request;return request.promise;
}
async function api(url, options={}) {
  const scope=state.csrf,identity=state.user?.id;
  options.signal?.throwIfAborted();
  if(url.split('?')[0]==='/api/trends')url='/api/public/trends'+url.slice('/api/trends'.length);
  const method=options.method||'GET';
  if(method==='GET'&&!state.csrf){
    const path=url.split('?')[0],publicPath={'/api/overview':'/api/public/overview','/api/draws':'/api/public/draws','/api/trends':'/api/public/trends'}[path];
    if(publicPath)url=publicPath+url.slice(path.length);
  }
  const headers={'Accept':'application/json',...options.headers};
  if(window.WuyouMiniApp?.entry)headers['X-Wuyou-Miniapp']='1';
  if(method!=='GET'){headers['Content-Type']='application/json';headers['X-CSRF-Token']=state.csrf;}
  const {response,result}=await WebsiteNetwork.requestJSON(url,{credentials:'same-origin',cache:'no-store',...options,headers});
  options.signal?.throwIfAborted();
  if(scope!==state.csrf||identity!==state.user?.id)throw new DOMException('账号状态已变更','AbortError');
  if(scope&&result.user&&result.user.id!==identity){
    void synchronizeSession();
    throw new DOMException('账号状态已变更','AbortError');
  }
  if(!response.ok){
    if(response.status===401&&!['/api/login','/api/session'].includes(url)) showLogin();
    const detail=Array.isArray(result.detail)?'请检查填写的字段和数值范围':result.detail;
    if(response.status===403&&detail==='登录校验已失效，请刷新页面')void synchronizeSession();
    if(response.headers.get('X-VIP-Required')==='1'){
      if(state.user)state.user={...state.user,is_vip:false};
      showVipRequired();
      const error=new Error(detail);error.code='VIP_REQUIRED';throw error;
    }
    throw new Error(detail||`请求失败（${response.status}）`);
  }
  return result;
}
const post = (url,body={},method='POST') => api(url,{method,body:JSON.stringify(body)});
const query = (path,params) => path+'?'+new URLSearchParams(Object.entries(params).filter(([,v])=>v!==''&&v!==null));
function toast(message){$('#toast').textContent=message;$('#toast').hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('#toast').hidden=true,4500);}
let authReturnHash='#trends';
function hideAuthPasswords(){
  $$('[data-password-toggle]').forEach(button=>{
    document.getElementById(button.dataset.passwordToggle).type='password';
    button.setAttribute('aria-pressed','false');
    button.setAttribute('aria-label','显示'+button.dataset.passwordLabel);
  });
}
const authCaptchas={login:{version:0,id:''},register:{version:0,id:''}};
async function refreshAuthCaptcha(mode){
  const state=authCaptchas[mode],version=++state.version;
  const button=$(`[data-captcha-refresh="${mode}"]`),image=$('img',button),label=$('span',button),status=$(`[data-captcha-status="${mode}"]`);
  state.id='';$(`#${mode}-captcha`).value='';button.disabled=true;image.hidden=true;label.hidden=false;label.textContent='加载中…';
  try{
    const result=await api('/api/auth/captcha?purpose='+mode);
    if(version!==state.version)return;
    state.id=result.id;image.src=result.image;image.hidden=false;label.hidden=true;
    status.textContent='请输入加法计算结果，点击图片可换一题。';
  }catch(error){if(version===state.version){label.textContent='点击重试';status.textContent=error.message;}}
  finally{if(version===state.version)button.disabled=false;}
}
const authMode=()=>['login','register'].includes(location.hash.slice(1))?location.hash.slice(1):null;
function setAuthMode(mode='login'){
  mode=mode==='register'?'register':'login';
  hideAuthPasswords();
  const register=mode==='register';
  $('#login-form').hidden=register;$('#register-form').hidden=!register;
  $('#login-error').textContent='';$('#register-error').textContent='';
  document.title=(register?'注册账号':'账号登录')+' · 无忧28';
  const hash=register?'#register':'#login';
  if(location.hash!==hash)history.replaceState(null,'',location.pathname+location.search+hash);
  (register?$('#register-username'):$('#login-username')).focus();
  void refreshAuthCaptcha(mode);
}
function clearAccountView(){
  cancelRouteReads();
  accountRead=null;
  CombinationPages.reset();ServiceNotice.reset();window.AccountCenter?.unmount();window.VipPage?.unmount();
  overviewRequest++;state.csrf='';state.user=null;state.overview=null;state.epoch++;
  accountProfileVersion++;
}
function showLogin(mode='login'){
  if(!authMode())authReturnHash=location.hash||'#trends';
  clearAccountView();
  $('#app').hidden=true;$('#login-screen').hidden=false;$('#register-form').reset();$('#login-password').value='';
  setAuthMode(mode);
}
function showGuest(){
  clearAccountView();
  hideAuthPasswords();
  $('#login-screen').hidden=true;$('#app').hidden=false;
  $('#chrome-login').hidden=false;$('.chrome-user').hidden=true;
  $('#page').dataset.route='';state.route='';
  void renderRoute();
  void loadOverview().catch(()=>DrawHeader.tick(null));
}
let accountProfileVersion=0;
function applyAccountProfile(profile){
  const name=profile?.nickname||state.user?.username||'个人空间';
  const link=$('.chrome-user'),avatar=$('.chrome-avatar');
  $('.chrome-user-name').textContent=name;link.setAttribute('aria-label',name+'，打开账号设置');
  avatar.replaceChildren();
  if(/^data:image\/(jpeg|png|webp);base64,/.test(profile?.avatar_image||'')){
    const image=document.createElement('img');image.src=profile.avatar_image;image.alt='';avatar.append(image);
  }else avatar.textContent=Array.from(name)[0].toUpperCase();
}
function showApp(){
  hideAuthPasswords();
  $('#login-screen').hidden=true;$('#app').hidden=false;applyAccountProfile(null);
  $('#chrome-login').hidden=true;$('.chrome-user').hidden=false;
  VipIdentity.apply($('.chrome-user'),state.user);
  if(hasPremium())CombinationPages.preload();
  const identity=state.user?.id,version=++accountProfileVersion;
  void readAccount().then(data=>{if(state.user?.id===identity&&version===accountProfileVersion){applyAccountProfile(data.profile);VipIdentity.apply($('.chrome-user'),data.user);}}).catch(()=>{});
}
window.addEventListener('account-profile-updated',event=>{if(state.user){accountProfileVersion++;applyAccountProfile(event.detail);}});
window.addEventListener('vip-membership-updated',event=>{if(state.user?.id===event.detail?.id){accountRead=null;state.user=event.detail;VipIdentity.apply($('.chrome-user'),state.user);}});
let membershipFocusCheck=0;
window.addEventListener('focus',()=>{
  if(!state.csrf||Date.now()-membershipFocusCheck<10000)return;
  membershipFocusCheck=Date.now();const identity=state.user?.id;
  void readAccount().then(({user})=>{if(state.user?.id!==identity)return;state.user=user;VipIdentity.apply($('.chrome-user'),user);const profile=$('.account-unified');if(profile)VipIdentity.apply(profile,user);}).catch(()=>{});
});
function heading(title,subtitle,actions=''){return `<div class="page-heading"><div><h1>${esc(title)}</h1><p>${esc(subtitle)}</p></div>${actions?`<div class="heading-actions">${actions}</div>`:''}</div>`;}
function badge(text,kind='neutral'){return `<span class="badge ${esc(kind)}">${esc(text)}</span>`;}
function empty(title,description,action=''){return `<div class="empty">${icon('empty')}<h3>${esc(title)}</h3><p>${esc(description)}</p>${action}</div>`;}
function panel(title,content,extra=''){return `<section class="panel"><div class="panel-head"><h2>${esc(title)}</h2>${extra}</div>${content}</section>`;}
function loading(){return '<div class="loading" role="status"><div class="spinner"></div>正在读取数据…</div>';}
function table(headers,rows,id=''){if(!rows.length)return empty('暂无数据','更新完成后，数据会显示在这里。');const plainHeader=id==='algorithm-history';return `<div class="table-wrap" tabindex="0" role="region" aria-label="${esc(id||'数据表格')}"><table${id?` id="${esc(id)}"`:''}><thead><tr>${headers.map((h,i)=>`<th scope="col"${Array.isArray(h)?` class="${h[1]}"`:''}>${plainHeader?esc(Array.isArray(h)?h[0]:h):`<button class="sorter" data-column="${i}" type="button">${esc(Array.isArray(h)?h[0]:h)}</button>`}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map((v,i)=>`<td${Array.isArray(headers[i])?` class="${headers[i][1]}"`:''}>${v}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;}
function updateChrome(){
  if(!state.overview)return;
  DrawHeader.update(state.overview);
  tick();
}
let overviewRequest=0;
const premiumRoutes=new Set(['combination-analysis','combination-backtest','combination-simulation']);
const hasPremium=()=>!!state.user&&(state.user.role==='admin'||state.user.is_vip);
function showVipRequired(){
  if(!premiumRoutes.has(state.route))return;
  cancelRouteReads();
  CombinationPages.reset();ServiceNotice.reset();
  ++state.epoch;
  const page=$('#page');
  page.removeAttribute('aria-busy');page.style.minHeight='';
  page.innerHTML=`<section class="panel" data-vip-required>${empty('此功能需要 VIP','开通后可使用条件中心、条件分析。走势图和个人中心可继续使用。','<a class="button primary" href="#vip">开通或续费 VIP</a> <a class="button" href="#profile">个人中心</a>')}</section>`;
}
async function loadOverview(){
  const request=++overviewRequest;
  let data;
  try{data=await api('/api/overview?compact=true');}catch(error){if(request===overviewRequest)ServiceNotice.error();throw error;}
  if(request!==overviewRequest)return state.overview||data;
  state.overview=data;ServiceNotice.update(data);
  if(data.user){const previous=hasPremium();state.user=data.user;VipIdentity.apply($('.chrome-user'),state.user);if(previous&&!hasPremium())showVipRequired();}
  updateChrome();return data;
}
let drawAnalysisSnapshot=null,drawAnalysisRefresh=null;
async function readTrends(scope,read){
  if(state.csrf){
    try{
      const data=await read(query('/api/trend-orders',scope));
      return {...data.draws,betting:data.items};
    }catch(error){
      if(error.name==='AbortError')throw error;
      const result=await read(query('/api/public/trends',scope));result.betting=null;return result;
    }
  }
  return read(query('/api/public/trends',scope));
}
function rememberDrawAnalysis(result,route){drawAnalysisSnapshot={route,epoch:state.epoch,issue:String(result.items[0]?.nbr??''),total:state.overview?.draws?.total};}
function reportDrawAnalysisError(error){
  const host=$('.trends-page');if(!host)return;
  let notice=host.querySelector('[data-analysis-sync-error]');
  if(!notice){notice=document.createElement('p');notice.className='notice warning';notice.dataset.analysisSyncError='';notice.setAttribute('role','status');host.insertBefore(notice,host.querySelector('.tr-scroll'));}
  notice.textContent='数据更新失败，当前保留上次数据，将自动重试。'+(error.message||'');
}
function applyAnalysisResult(host,result){
  StableUI.commit(host,()=>{DrawTrends.update(host,result,state.trends.limit);host.querySelector('[data-analysis-sync-error]')?.remove();});
}
async function updateAnalysisSelection(){
  const host=$('.trends-page');if(state.route!=='trends'||!host)return;
  const epoch=++state.epoch,scope={...state.trends},read=beginRouteReads();
  const current=()=>state.route==='trends'&&state.epoch===epoch&&host.isConnected;
  host.setAttribute('aria-busy','true');
  try{const result=await readTrends(scope,read);if(current()){applyAnalysisResult(host,result);rememberDrawAnalysis(result,'trends');}}
  catch(error){if(current()){reportDrawAnalysisError(error);drawAnalysisSnapshot={route:'trends',epoch,issue:null,total:null};}}
  finally{if(current())host.removeAttribute('aria-busy');}
}
async function refreshDrawAnalysis(){
  const epoch=state.epoch,snapshot=drawAnalysisSnapshot;
  if(state.route!=='trends'||!snapshot||snapshot.epoch!==epoch||drawAnalysisRefresh?.epoch===epoch)return;
  const issue=String(state.overview?.draws?.items[0]?.nbr??'');
  if(snapshot.issue===issue&&snapshot.total===state.overview?.draws?.total&&!state.csrf)return;
  const request={epoch},read=routeReadApi;if(!read)return;drawAnalysisRefresh=request;
  try{const result=await readTrends(state.trends,read);const host=$('.trends-page');if(state.route==='trends'&&state.epoch===epoch&&host){applyAnalysisResult(host,result);rememberDrawAnalysis(result,'trends');}}
  catch(error){if(state.route==='trends'&&state.epoch===epoch)reportDrawAnalysisError(error);}
  finally{if(drawAnalysisRefresh===request)drawAnalysisRefresh=null;}
}
function tick(){
  if(document.hidden||$('#app').hidden)return;
  const el=$('#draw-countdown');if(!state.overview)return;
  const {countdown,countdown_at,status}=state.overview;
  const phase=DrawHeader.waiting();
  if(phase){
    DrawHeader.tick(0);if(el)el.textContent=phase==='维护中'?'维护中':'开奖中';return;
  }
  const parts=typeof countdown==='string'&&/^\d{1,2}:[0-5]\d(?::[0-5]\d)?$/.test(countdown)?countdown.split(':').map(Number):null;
  const age=(Date.now()-new Date(countdown_at).getTime())/1000;
  if(!parts||!countdown_at||!Number.isFinite(age)||age>300||!['online','waiting'].includes(status.state)){
    if(el)el.textContent='--:--';DrawHeader.tick(null);return;
  }
  const sec=Math.max(0,Math.ceil(parts.reduce((a,b)=>a*60+b,0)-Math.max(0,age)));
  DrawHeader.tick(sec);if(el)el.textContent=sec===0?'开奖中':`${String(Math.floor(sec/60)).padStart(2,'0')}:${String(sec%60).padStart(2,'0')}`;
}

async function renderRoute(){
  let route=location.hash.slice(1).split('?')[0]||'trends';
  if(route==='combination-backtest'&&new URLSearchParams(location.hash.split('?')[1]||'').get('view')==='filter'){route='combination-analysis';history.replaceState(null,'',location.pathname+location.search+'#combination-analysis');}
  if(route==='combination-simulation'){route='combination-analysis';history.replaceState(null,'',location.pathname+location.search+location.hash.replace(/^#combination-simulation(?=\?|$)/,'#combination-analysis'));}
  if(!Object.hasOwn(pages,route)){route='trends';history.replaceState(null,'',location.pathname+location.search+'#trends');}
  const page=$('#page'),same=page.dataset.route===route&&state.route===route;
  if(same&&route==='trends'&&$('.trends-page'))return updateAnalysisSelection();
  const read=beginRouteReads();
  const finishPerformance=globalThis.WebsitePerformance?.start('route',route);
  let performanceOutcome='ok';
  const restore=same?StableUI.capture(page):()=>{};
  if(!same||!isCombinationPage(route))CombinationPages.hide();
  if(!same){
    window.AccountCenter?.unmount();window.VipPage?.unmount();
  }
  state.route=route;
  const main=$('#main');
  for(const name of ['trends','combination'])main.classList.toggle(name+'-main',name==='trends'?route==='trends':isCombinationPage(route));
  const epoch=++state.epoch;
  document.title=pages[route]+' · 无忧28';
  $$('#nav a,.vp-sidebar-entry a').forEach(a=>{const active=a.hash==='#'+(route==='combination-simulation'?'combination-analysis':route);a.classList.toggle('active',active);if(active)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});
  // Same-page requests retain content, scrollbar height, focus and scroll until commit.
  page.style.minHeight=same?page.getBoundingClientRect().height+'px':'calc(100dvh - 180px)';
  page.dataset.route=route;page.setAttribute('aria-busy','true');
  // Loading and fallback states follow the same title-free layout as the page.
  if(!same){page.innerHTML=loading();window.scrollTo(0,0);main.focus({preventScroll:true});}
  if(!state.csrf&&!['trends','omissions','vip'].includes(route)){
    const description=premiumRoutes.has(route)?'此功能需要登录并开通 VIP。你仍可免费浏览首页走势图。':'登录后管理个人资料、账号和会员信息。首页走势图可直接浏览。';
    page.innerHTML=`<section class="panel" data-guest-page data-login-required>${empty('请先登录',description,'<a class="button primary" href="#login">登录</a> <a class="button" href="#trends">返回首页</a>')}</section>`;
    page.removeAttribute('aria-busy');page.style.minHeight='';finishPerformance?.('login-required');return;
  }
  const current=()=>state.epoch===epoch&&(!!state.csrf||['trends','omissions','vip'].includes(route));
  // Retained combination pages can stay visible during the account recheck.
  // Their requests still enforce permissions on the server; revoked access resets them.
  if(isCombinationPage(route)&&hasPremium())CombinationPages.mount(page,route);
  try{
    if(premiumRoutes.has(route)){
      const {user}=await readAccount();if(!current())return;state.user=user;
      if(!hasPremium()){performanceOutcome='vip-required';showVipRequired();return;}
    }
    const renderers={'combination-analysis':renderCombination,'combination-backtest':renderCombination,'combination-simulation':renderCombination,trends:renderTrends,omissions:renderOmissions,profile:renderProfile,vip:renderVip};
    await renderers[route](current,null,read);
    // Route focus is established before asynchronous work. A retained frame
    // may already be in use when the account recheck finishes.
    if(current()){page.style.minHeight='';if(same)restore();}
  }catch(error){
    performanceOutcome='error';
    if(current()){
      if(error.code==='VIP_REQUIRED'){showVipRequired();return;}
      if(same)toast('更新失败，已保留当前页面：'+error.message);
      else {CombinationPages.hide();page.innerHTML=`<div class="panel">${empty('暂时无法读取',error.message,'<button class="button" data-action="retry">重新加载</button>')}</div>`;}
    }
  }finally{finishPerformance?.(current()?performanceOutcome:'superseded');if(current()){page.removeAttribute('aria-busy');page.style.minHeight='';}}
}
async function renderCombination(current){if(current())CombinationPages.mount($('#page'),state.route);}
let omissionRefresh=null;
async function renderOmissions(current,_preparation,read){const [,initialData]=await Promise.all([PageModules.load(['omissions']),read('/api/public/omissions')]);if(current())omissionRefresh=await OmissionsPage.mount($('#page'),{current,read,initialData});}
async function refreshOmissions(){if(state.route==='omissions')await omissionRefresh?.();}
async function renderProfile(current,_preparation,read){const [,initialAccount]=await Promise.all([PageModules.load(['account']),readAccount()]);if(!current())return;await AccountCenter.mount($('#page'),{api:read,post,heading,panel,current,toast,onChange:loadOverview,initialAccount});}
async function renderVip(current){const [,account]=await Promise.all([PageModules.load(['vip-payment-client','vip-page']),state.csrf?readAccount():null]);if(current())VipPage.mount($('#page'),{user:account?.user??null,api,onLogin:()=>{authReturnHash='#vip';location.hash='#login';}});}
async function renderTrends(current,_preparation,read){const limit=state.trends.limit;const result=await readTrends({limit},read);if(current()){$('#page').innerHTML=DrawTrends.render(result,limit);rememberDrawAnalysis(result,'trends');}}
async function runBusy(button,fn){
  if(button?.disabled)return;
  const original=button?[...button.childNodes]:[],width=button?.style.width;
  if(button){button.style.width=button.getBoundingClientRect().width+'px';button.disabled=true;button.textContent='处理中…';}
  try{await fn();}catch(error){toast(error.message);}
  finally{if(button){button.disabled=false;button.replaceChildren(...original);button.style.width=width;}}
}
async function logout(){await post('/api/logout');announceSessionChange();window.WuyouMiniApp?.signedOut();history.replaceState(null,'',location.pathname+location.search+'#trends');showGuest();}
document.addEventListener('click',event=>{const button=event.target.closest('button');
  if(event.target.closest('a[href="#login"]')&&!authMode())authReturnHash=location.hash||'#trends';
  if(button?.dataset.passwordToggle){
    const input=document.getElementById(button.dataset.passwordToggle),visible=input.type==='password';
    input.type=visible?'text':'password';button.setAttribute('aria-pressed',String(visible));
    button.setAttribute('aria-label',(visible?'隐藏':'显示')+button.dataset.passwordLabel);return;
  }
  if(button?.dataset.captchaRefresh){void refreshAuthCaptcha(button.dataset.captchaRefresh);return;}
  if(!button)return;
  if(button.dataset.authSwitch){location.hash=button.dataset.authSwitch;return;}
  if(button.dataset.action==='retry'){renderRoute();return;}
  if(button.dataset.action==='logout'){runBusy(button,logout);return;}
});
document.addEventListener('submit',event=>{const form=event.target;if(!(form instanceof HTMLFormElement))return;event.preventDefault();const button=$('button[type=submit]',form)||$('button.primary,button.button',form);runBusy(button,async()=>{
  if(form.id==='login-form'||form.id==='register-form'){
    const register=form.id==='register-form',error=$(register?'#register-error':'#login-error');error.textContent='';
    try{
      const body=register?{username:$('#register-username').value.trim(),password:$('#register-password').value,confirm_password:$('#register-confirm').value,referrer:$('#register-referrer').value.trim()}:{username:$('#login-username').value.trim(),password:$('#login-password').value,remember:$('#login-remember').checked};
      if(register&&body.password!==body.confirm_password)throw Error('两次密码不一致');
      const mode=register?'register':'login';
      if(!authCaptchas[mode].id)throw Error('请先加载验证码');
      body.captcha_id=authCaptchas[mode].id;body.captcha_code=$(`#${mode}-captcha`).value.trim();
      const r=await post(register?'/api/register':'/api/login',body);CombinationPages.reset();ServiceNotice.reset();state.csrf=r.csrf;state.user=r.user;announceSessionChange();$('#login-password').value='';$('#register-form').reset();
      if(authMode())history.replaceState(null,'',location.pathname+location.search+(register?'#trends':authReturnHash));
    }catch(e){error.textContent=e.message;error.focus();void refreshAuthCaptcha(register?'register':'login');return;}
    showApp();
    void loadOverview().catch(()=>{if(state.csrf)toast('数据暂时无法读取，请稍后刷新。');});
    if(state.csrf)await renderRoute();return;
  }

});});


$('#refresh')?.addEventListener('click',()=>runBusy($('#refresh'),async()=>{
  if(!state.csrf&&state.route!=='trends'){await renderRoute();toast('页面已刷新');return;}
  const route=state.route,epoch=state.epoch,data=await loadOverview();
  if(epoch!==state.epoch)return;
  await renderRoute();
  toast('页面数据已更新');
}));
const navigationLink=key=>`<a href="#${key}">${icon(key)}<span>${key==='trends'?'首页':pages[key]}</span></a>`;
$('#nav').innerHTML=['trends','omissions','combination-analysis','combination-backtest'].map(navigationLink).join('');
window.addEventListener('account-password-changed',showLogin);
$('.skip-link').addEventListener('click',event=>{
  // This fragment is a focus target, not an application route.
  event.preventDefault();
  const target=$('#app').hidden?$('#login-screen form:not([hidden]) input'):$('#main');
  target?.focus({preventScroll:true});
  target?.scrollIntoView({block:'nearest'});
});
window.addEventListener('hashchange',()=>{
  const mode=authMode();
  if(mode){if($('#login-screen').hidden)showLogin(mode);else setAuthMode(mode);return;}
  if(state.csrf||$('#login-screen').hidden)void renderRoute();else showGuest();
});
setInterval(tick,1000);
const refreshVisiblePage=WebsiteNetwork.singleFlight(async()=>{
  if(document.hidden||$('#app').hidden||(!state.csrf&&!['trends','omissions'].includes(state.route)))return;
  const route=state.route,epoch=state.epoch;
  try{
    await loadOverview();
    if(!state.csrf){
      if(state.route===route&&state.epoch===epoch&&route==='trends')await refreshDrawAnalysis();
      if(state.route===route&&state.epoch===epoch)await refreshOmissions();
      return;
    }
    if(premiumRoutes.has(state.route)&&!hasPremium()){if(!$('[data-vip-required]'))showVipRequired();return;}
    if(state.route===route&&state.epoch===epoch)await refreshDrawAnalysis();
    if(state.route===route&&state.epoch===epoch)await refreshOmissions();

  }catch(error){
    if(state.route===route&&state.epoch===epoch&&route==='trends')reportDrawAnalysisError(error);
  }
});
setInterval(refreshVisiblePage,10000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden){ServiceNotice.render();void refreshVisiblePage();}});
window.addEventListener('online',()=>{ServiceNotice.render();void refreshVisiblePage();});
window.addEventListener('offline',()=>{ServiceNotice.render();DrawHeader.tick(null);});
setInterval(()=>{if(!document.hidden)ServiceNotice.render();},10000);
async function resumeSession(){
  const mode=authMode();
  if(mode){showLogin(mode);return;}
  const epoch=state.epoch;
  let session;
  try{session=await api('/api/session');}catch(_error){
    if(window.WuyouMiniApp?.entry){
      try{session=await WuyouMiniApp.resume();}catch(error){toast(error.message);}
    }
    if(!session){if(epoch===state.epoch&&!authMode())showGuest();return;}
  }
  if(epoch!==state.epoch||authMode())return;
  state.csrf=session.csrf;state.user=session.user;
  if(session.auto_login&&!location.hash)history.replaceState(null,'',location.pathname+location.search+'#trends');
  showApp();
  void loadOverview().catch(()=>{if(state.csrf)toast('数据暂时无法读取，请稍后刷新。');});
  if(state.csrf)await renderRoute();
}
void resumeSession();
