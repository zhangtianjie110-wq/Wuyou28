'use strict';
window.CombinationFavorites=(()=>{
  let favorites=new Set(),storageKey=null,csrf=null,revision=0,busy=false,loading=false,reading=false;
  const visible=()=>window.CombinationActivity?CombinationActivity.visible():!document.hidden;
  const esc=value=>String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const noticeHost=window.parent?.ServiceNotice||window.ServiceNotice;
  const noticeSource='favorites:'+window.location.pathname;
  const status=document.createElement('span');status.setAttribute('role','status');status.hidden=true;status.style.cssText='position:fixed;right:16px;bottom:16px;z-index:100;padding:8px 12px;background:#fff;border:1px solid #dfe5ef;border-radius:6px;max-width:calc(100% - 32px)';
  document.body.append(status);
  const message=text=>{
    if(noticeHost){if(!text||visible())noticeHost.notify(noticeSource,{title:'收藏提示',text});return;}
    if(status.textContent!==text)status.textContent=text;if(status.hidden!==!text)status.hidden=!text;
  };
  function read(){
    const raw=localStorage.getItem(storageKey);
    let saved;try{saved=JSON.parse(raw||'[]');}catch{saved=[];}
    return new Set(Array.isArray(saved)?saved.filter(key=>typeof key==='string'):[]);
  }
  function replaceFavorites(keys){
    const next=new Set(keys),changed=next.size!==favorites.size||[...next].some(key=>!favorites.has(key));
    favorites=next;
    if(changed)window.dispatchEvent(new Event('combination-favorites-change'));
  }
  function paint(){
    document.querySelectorAll('[data-favorite]').forEach(button=>{
      const saved=favorites.has(button.dataset.favorite);
      const pressed=String(saved),label=(saved?'取消收藏':'收藏')+button.dataset.name,disabled=!storageKey||busy;
      if(button.getAttribute('aria-pressed')!==pressed)button.setAttribute('aria-pressed',pressed);
      if(button.getAttribute('aria-label')!==label)button.setAttribute('aria-label',label);
      if(button.disabled!==disabled)button.disabled=disabled;
      const icon=button.querySelector('[aria-hidden="true"]'),text=saved?'★':'☆';if(icon&&icon.textContent!==text)icon.textContent=text;
      const caption=button.querySelector('[data-favorite-text]'),captionText=saved?'取消收藏':'收藏条件';if(caption&&caption.textContent!==captionText)caption.textContent=captionText;
    });
  }
  function button(key,name){
    const saved=favorites.has(key);
    return `<button type="button" class="star combination-star" data-favorite="${esc(key)}" data-name="${esc(name)}" aria-label="${saved?'取消收藏':'收藏'}${esc(name)}" aria-pressed="${saved}"${storageKey&&!busy?'':' disabled'}><span aria-hidden="true">${saved?'★':'☆'}</span></button>`;
  }
  function cache(){try{localStorage.setItem(storageKey,JSON.stringify([...favorites]));}catch{/* Account storage remains authoritative. */}}
  async function request(method='GET',body){
    const response=await fetch('/api/combination-favorites',{method,credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(15000),headers:body?{'Content-Type':'application/json','X-CSRF-Token':csrf}:{},...(body?{body:JSON.stringify(body)}:{})});
    if(!response.ok)throw Error('收藏同步失败，请重试');return response.json();
  }
  async function refresh(){
    if(!storageKey||busy||reading||!visible())return;const version=revision;reading=true;
    try{
      let value=await request();
      if(!value.initialized){let local=[];try{local=[...read()].filter(key=>window.CombinationIds.get(key)!=='未编号');}catch{}if(local.length)value=await request('POST',{keys:local});}
      if(version!==revision)return;replaceFavorites(value.keys);cache();paint();message('');
    }finally{reading=false;}
  }
  async function toggle(button){
    if(!storageKey||busy)return;busy=true;revision++;paint();
    try{const value=await request('PATCH',{key:button.dataset.favorite,saved:!favorites.has(button.dataset.favorite)});replaceFavorites(value.keys);cache();message('');}
    catch(error){message(error.message);}finally{busy=false;revision++;paint();}
  }
  async function load(){
    if(loading||!visible())return;loading=true;
    try{
      const response=await fetch('/api/session',{cache:'no-store',signal:AbortSignal.timeout(15000)});
      if(!response.ok)throw Error();
      const session=await response.json();if(!Number.isSafeInteger(session.user?.id))throw Error();
      storageKey='wuyou28:combination-favorites:'+session.user.id;
      csrf=session.csrf;await refresh();paint();
    }catch{storageKey=null;paint();message('收藏暂不可用，请刷新重试。');}
    finally{loading=false;}
  }
  window.addEventListener('storage',event=>{
    if(storageKey&&(event.key===storageKey||event.key===null)){
      revision++;
      try{replaceFavorites(read());paint();}catch{message('收藏读取失败，请刷新重试。');}
    }
  });
  const resume=()=>{if(!visible())return;(storageKey?refresh():load()).catch(()=>message('收藏暂未同步，请稍后重试。'));};
  document.addEventListener('visibilitychange',resume);window.addEventListener('combination-resume',resume);
  window.addEventListener('combination-suspend',()=>message(''));
  const timer=setInterval(resume,20000);
  window.addEventListener('pagehide',()=>{clearInterval(timer);message('');},{once:true});
  resume();
  return {button,paint,toggle};
})();
